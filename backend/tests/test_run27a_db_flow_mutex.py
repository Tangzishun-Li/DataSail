"""Run27-A DB 级多实例运行互斥（roadmap #12：U2 进程内互斥升级为 DB 级认领）。

默认开关（multi_instance_lock=False）保持进程内互斥既有行为；开启后六入口
（试运行/调度/开放端口/Webhook/重跑/用例）的 acquire/release 走 flow_run_locks
表 DB 认领（claimed_by=instance_id + claimed_at），跨进程/跨容器互斥生效。

覆盖：
- 认领原语：DB 认领写 claimed_by/claimed_at；他方实例持有拒绝；释放后可用；
  release 只释放本实例认领（他方超时强占后不误删他人锁）
- 超时回收：claimed_at 超过阈值（默认 600s）的锁可被原子强占；reclaim_orphan_locks
  （init_db 启动挂接）清理本实例遗留锁 + 全部超时锁，他方新鲜锁不受影响
- 开关回退：multi_instance_lock=False 纯进程内互斥（不写锁表、不看锁表）
- 并发认领：多线程同时认领同一流程，恰好一个成功（并发触发被拒）
- 六入口仍全通（DB 模式下占用拒绝 + 释放后正常执行）
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app import config, runner
from app.models import FlowRunLock
from app.runner import acquire_flow_run, reclaim_orphan_locks, release_flow_run
from app.scheduler import tick_due_schedules

UTC = timezone.utc
INST_A = "inst-A-test"
INST_B = "inst-B-test"


@pytest.fixture(autouse=True)
def _meta_db(tmp_path, monkeypatch):
    """每个测试隔离元数据库（避免未用 client 的原语/回收测试触碰默认开发库）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()
    yield


@pytest.fixture(autouse=True)
def _cleanup(monkeypatch):
    """每个测试后：清空锁表 + 进程内互斥集合 + 撤销开关/instance_id 修改，防污染。"""
    yield
    from app.db import SessionLocal

    with SessionLocal() as db:
        db.query(FlowRunLock).delete()
        db.commit()
    with runner._flow_run_lock:
        runner._active_flow_runs.clear()
    monkeypatch.undo()


@pytest.fixture()
def client(_meta_db):
    from app.main import app

    return TestClient(app)


def _enable_db_lock(monkeypatch):
    """开启 DB 级认领开关（多实例部署场景）。"""
    monkeypatch.setattr(config.settings, "multi_instance_lock", True)


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client, token: str) -> int:
    """constant → output 流程（无需数据源即可运行，row_count=2）。"""
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "互斥流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return "v1"


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _lock_row(flow_id: int) -> dict | None:
    """锁表当前行（测试断言用）。"""
    from app.db import SessionLocal
    from app.models import FlowRunLock

    with SessionLocal() as db:
        row = db.get(FlowRunLock, flow_id)
        if row is None:
            return None
        return {"flow_id": row.flow_id, "claimed_by": row.claimed_by, "claimed_at": row.claimed_at}


def _backdate_lock(flow_id: int, seconds: int = 601):
    """把锁的 claimed_at 回拨到 seconds 秒前（模拟进程崩溃残留的过期锁）。"""
    from app.db import SessionLocal
    from app.models import FlowRunLock

    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=seconds)
    with SessionLocal() as db:
        db.execute(
            update(FlowRunLock)
            .where(FlowRunLock.flow_id == flow_id)
            .values(claimed_at=old)
            .execution_options(synchronize_session=False)
        )
        db.commit()


# ============ 认领原语（DB 级） ============


def test_db_claim_writes_claimed_by_and_rejects_second_instance(monkeypatch):
    """认领写 claimed_by/claimed_at；他方实例持有 → 拒绝；释放后可再认领。"""
    _enable_db_lock(monkeypatch)
    monkeypatch.setattr(runner, "instance_id", INST_A)

    assert acquire_flow_run(1) is True
    row = _lock_row(1)
    assert row is not None and row["claimed_by"] == INST_A
    assert row["claimed_at"] is not None
    assert row["claimed_at"] > datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)

    # 另一实例（不同 instance_id）认领同一流程 → 拒绝
    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(1) is False

    # 非持有者释放不生效（B 释放不了 A 的锁）
    release_flow_run(1)
    assert _lock_row(1) is not None
    assert acquire_flow_run(1) is False

    # 持有者释放 → 锁行删除，可再认领
    monkeypatch.setattr(runner, "instance_id", INST_A)
    release_flow_run(1)
    assert _lock_row(1) is None
    assert acquire_flow_run(1) is True
    release_flow_run(1)


def test_db_lock_release_only_own_claim_after_steal(monkeypatch):
    """他方超时强占后，原持有者的 release 不得误删他人锁。"""
    _enable_db_lock(monkeypatch)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    assert acquire_flow_run(1) is True

    # 原持有者崩溃（锁过期）→ 另一实例强占成功
    _backdate_lock(1)
    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(1) is True
    assert _lock_row(1)["claimed_by"] == INST_B

    # 原持有者（假死复活）释放 → 只删自己的认领，B 的锁保留
    monkeypatch.setattr(runner, "instance_id", INST_A)
    release_flow_run(1)
    assert _lock_row(1)["claimed_by"] == INST_B

    # B 正常释放 → 锁行删除
    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(1)
    assert _lock_row(1) is None


def test_db_lock_release_idempotent(monkeypatch):
    """幂等释放：未持有也安全，不抛异常。"""
    _enable_db_lock(monkeypatch)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    release_flow_run(999)
    assert acquire_flow_run(999) is True
    release_flow_run(999)
    release_flow_run(999)  # 重复释放安全
    assert _lock_row(999) is None


# ============ 超时回收 ============


def test_db_lock_timeout_steal_at_acquire(monkeypatch):
    """claimed_at 超时（>600s）的锁在认领时被原子强占，流程可重新触发。"""
    _enable_db_lock(monkeypatch)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    assert acquire_flow_run(1) is True
    _backdate_lock(1)  # 模拟 A 进程崩溃后锁残留 10 分钟+

    # 未超时前不可抢占（把阈值调大模拟）——用直接插入过期锁验证强占逻辑即可：
    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(1) is True  # 过期锁被强占
    row = _lock_row(1)
    assert row["claimed_by"] == INST_B
    assert row["claimed_at"] > datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)


def test_reclaim_orphan_locks_startup_sweep(monkeypatch):
    """启动回收（reclaim_orphan_locks）：本实例遗留锁 + 超时锁删除，他方新鲜锁保留。

    「本实例遗留」指部署固定 DATASAIL_INSTANCE_ID（如容器名）时，进程重启后
    instance_id 不变，启动回收自己上次崩溃遗留的锁。
    """
    _enable_db_lock(monkeypatch)
    monkeypatch.setattr(runner, "instance_id", INST_A)

    # 三类锁行：本实例遗留（新鲜）、他方超时、他方新鲜
    assert acquire_flow_run(1) is True  # 本实例（INST_A）遗留
    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(2) is True  # 他方
    assert acquire_flow_run(3) is True  # 他方
    _backdate_lock(2)  # 他方超时 → 孤儿

    # 模拟进程重启（instance_id 固定不变）后回收
    monkeypatch.setattr(runner, "instance_id", INST_A)
    deleted = reclaim_orphan_locks()
    assert deleted == 2  # flow 1（本实例遗留）+ flow 2（超时）
    assert _lock_row(1) is None
    assert _lock_row(2) is None
    assert _lock_row(3) is not None and _lock_row(3)["claimed_by"] == INST_B


def test_init_db_hook_reclaims_stale_locks(monkeypatch):
    """init_db 启动挂接：建表后自动回收孤儿锁。"""
    _enable_db_lock(monkeypatch)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    assert acquire_flow_run(1) is True  # 本实例遗留
    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(2) is True
    _backdate_lock(2)  # 他方超时

    from app import db as db_module

    # 模拟进程重启：instance_id 固定不变（DATASAIL_INSTANCE_ID 部署），
    # init_db 启动挂接回收本实例遗留锁 + 他方超时锁
    monkeypatch.setattr(runner, "instance_id", INST_A)
    db_module.init_db()
    assert _lock_row(1) is None  # 本实例遗留被回收
    assert _lock_row(2) is None  # 超时被回收


# ============ 开关回退（默认关闭 = 进程内互斥，不碰 DB） ============


def test_switch_off_keeps_in_process_mutex(monkeypatch):
    """开关默认关：纯进程内互斥（不写锁表、不读锁表），DB 残留锁被忽略。"""
    assert config.settings.multi_instance_lock is False  # 默认保持现行为
    # 预置一条 DB 残留锁（历史开启期遗留 / 他方持有）——开关关时应被完全忽略
    monkeypatch.setattr(runner, "instance_id", INST_A)
    assert acquire_flow_run(1) is True  # 进程内
    assert acquire_flow_run(1) is False  # 进程内占用拒绝
    release_flow_run(1)
    assert acquire_flow_run(1) is True  # 释放后可再获取
    release_flow_run(1)
    assert _lock_row(1) is None  # 全程未写锁表


def test_switch_off_ignores_db_lock_rows(monkeypatch):
    """开关关：DB 锁表已有他方锁也不影响进程内判定（两种部署形态互不干扰）。"""
    assert config.settings.multi_instance_lock is False
    # 直接种一条他方锁行（模拟曾开启 DB 模式的历史残留）
    from app.db import SessionLocal
    from app.models import FlowRunLock

    with SessionLocal() as db:
        db.add(FlowRunLock(flow_id=7, claimed_by=INST_A, claimed_at=datetime.now(UTC).replace(tzinfo=None)))
        db.commit()
    # 进程内互斥不受 DB 行影响：可正常获取（不 consult 锁表）
    assert acquire_flow_run(7) is True
    release_flow_run(7)
    # release 也不动锁表
    assert _lock_row(7) is not None


def test_db_lock_unavailable_falls_back_to_in_process(monkeypatch):
    """DB 认领不可用（锁表缺失）降级进程内互斥，不阻断运行（开关「可退回」语义）。"""
    _enable_db_lock(monkeypatch)
    from sqlalchemy import text

    from app.db import SessionLocal

    # 模拟锁表缺失（如旧库未跑 init_db 建表）
    with SessionLocal() as db:
        db.execute(text("DROP TABLE flow_run_locks"))
        db.commit()
    try:
        assert acquire_flow_run(1) is True  # 降级进程内获取成功
        assert acquire_flow_run(1) is False  # 进程内互斥仍生效
        release_flow_run(1)
        assert acquire_flow_run(1) is True
        release_flow_run(1)
    finally:
        # 恢复表结构（autouse 清理依赖锁表存在）
        from app import db as db_module

        db_module.Base.metadata.create_all(bind=db_module.engine)


# ============ 并发认领：多线程同时触发恰好一个成功 ============


def test_concurrent_db_claims_single_winner(monkeypatch):
    """8 线程同时认领同一流程：恰好一个成功（并发触发被拒）。"""
    _enable_db_lock(monkeypatch)
    n = 8
    barrier = threading.Barrier(n)
    results: list[bool] = []
    results_lock = threading.Lock()

    def _try_claim():
        barrier.wait()
        ok = runner.acquire_flow_run(1)
        with results_lock:
            results.append(ok)

    threads = [threading.Thread(target=_try_claim) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 1, f"并发认领应恰好 1 个成功，实际 {sum(results)}: {results}"

    # 释放后可再认领
    release_flow_run(1)
    assert acquire_flow_run(1) is True
    release_flow_run(1)


# ============ 六入口仍全通（DB 模式下占用拒绝 + 释放后正常） ============


def test_db_mode_debug_run_busy_409_then_ok(client, monkeypatch):
    """试运行：DB 锁被另一实例持有 → 409；释放后正常执行；占用拒绝不落运行历史。"""
    _enable_db_lock(monkeypatch)
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)

    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(flow_id) is True  # 另一实例正在运行
    monkeypatch.setattr(runner, "instance_id", INST_A)

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 409, r.text
    assert "正在运行" in r.json()["detail"]
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=debug", headers=headers).json()
    assert runs["total"] == 0

    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(flow_id)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["outputs"]) == 1
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=debug", headers=headers).json()
    assert runs["total"] == 1
    assert runs["items"][0]["status"] == "ok"


def test_db_mode_open_busy_429_then_ok(client, monkeypatch):
    """开放端口：DB 锁占用 → 429（与 L4 限流同语义）；释放后正常。"""
    _enable_db_lock(monkeypatch)
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)

    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(flow_id) is True
    monkeypatch.setattr(runner, "instance_id", INST_A)

    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=headers)
    assert r.status_code == 429, r.text
    assert "正在运行" in r.json()["detail"]
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=open", headers=headers).json()
    assert runs["total"] == 0

    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(flow_id)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=headers)
    assert r.status_code == 200, r.text
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=open", headers=headers).json()
    assert runs["total"] == 1
    assert runs["items"][0]["status"] == "ok"


def test_db_mode_schedule_skip_when_busy_then_executes(client, monkeypatch):
    """定时调度：DB 锁占用 → 跳过（skipped/flow_busy）且不产生运行记录；释放后执行。"""
    _enable_db_lock(monkeypatch)
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)

    r = client.post(
        "/api/schedules",
        json={
            "name": "每日汇总",
            "flow_id": flow_id,
            "version": "v1",
            "cron": "*/5 * * * *",
            "params": {},
            "enabled": True,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    from app import db as db_module
    from app.models import FlowSchedule

    def _make_due():
        with db_module.SessionLocal() as db:
            s = db.get(FlowSchedule, sid)
            s.next_run_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
            db.commit()

    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(flow_id) is True
    monkeypatch.setattr(runner, "instance_id", INST_A)

    _make_due()
    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "skipped"
    assert result["executed"][0]["reason"] == "flow_busy"
    runs = client.get(f"/api/schedules/{sid}/runs", headers=headers).json()
    assert len(runs) == 0

    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(flow_id)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    _make_due()
    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "ok"
    runs = client.get(f"/api/schedules/{sid}/runs", headers=headers).json()
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"


def test_db_mode_webhook_busy_429_then_ok(client, monkeypatch):
    """Webhook 公开触发：DB 锁占用 → 429 且不写投递日志；释放后正常投递。"""
    _enable_db_lock(monkeypatch)
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)
    url = _make_webhook(client, token, flow_id)

    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(flow_id) is True
    monkeypatch.setattr(runner, "instance_id", INST_A)

    r = client.post(url, json={})
    assert r.status_code == 429, r.text
    assert "正在运行" in r.json()["detail"]
    deliveries = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=headers).json()
    assert len(deliveries["items"]) == 0

    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(flow_id)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    deliveries = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=headers).json()
    assert len(deliveries["items"]) == 1
    assert deliveries["items"][0]["status"] == "success"


def test_db_mode_rerun_busy_409_then_ok(client, monkeypatch):
    """重跑：DB 锁占用 → 409；释放后正常。"""
    _enable_db_lock(monkeypatch)
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()
    source_run_id = runs["items"][0]["id"]

    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(flow_id) is True
    monkeypatch.setattr(runner, "instance_id", INST_A)

    r = client.post(f"/api/runs/{source_run_id}/rerun", headers=headers)
    assert r.status_code == 409, r.text
    assert "正在运行" in r.json()["detail"]

    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(flow_id)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    r = client.post(f"/api/runs/{source_run_id}/rerun", headers=headers)
    assert r.status_code == 200, r.text
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()
    assert runs["total"] == 2
    assert any(it["source"] == "rerun" for it in runs["items"])


def test_db_mode_testcase_run_busy_409_then_ok(client, monkeypatch):
    """用例运行：DB 锁占用 → 409；释放后正常。"""
    _enable_db_lock(monkeypatch)
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)

    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": "用例1", "params": {}, "expected": None},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    case_id = r.json()["id"]

    monkeypatch.setattr(runner, "instance_id", INST_B)
    assert acquire_flow_run(flow_id) is True
    monkeypatch.setattr(runner, "instance_id", INST_A)

    r = client.post(f"/api/testcases/{case_id}/run", headers=headers)
    assert r.status_code == 409, r.text
    assert "正在运行" in r.json()["detail"]

    monkeypatch.setattr(runner, "instance_id", INST_B)
    release_flow_run(flow_id)
    monkeypatch.setattr(runner, "instance_id", INST_A)
    r = client.post(f"/api/testcases/{case_id}/run", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is True
