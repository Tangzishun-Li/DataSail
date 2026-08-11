"""U2 同流程并发运行互斥：debug/schedule/open/webhook/rerun/testcase 六入口统一接入。

覆盖：
- 互斥原语：acquire/release/上下文管理器（占用拒绝、异常路径释放、幂等释放）
- 试运行占用中 → 409（detail 中文断言）；释放后可正常再跑；引擎异常路径也释放
- 开放端口占用中 → 429（与 L4 限流语义一致）；释放后可正常再跑；占用拒绝不落运行历史
- 定时调度占用中 → 跳过不抛异常（status=skipped），next_run_at 照常推进，调度循环继续
- Webhook 占用中 → 429，不写投递日志；释放后可正常投递
- 重跑 / 用例运行占用中 → 409；释放后可正常执行
- 互斥按流程隔离：流程 A 占用不影响流程 B 运行
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.runner import (
    FlowRunBusyError,
    acquire_flow_run,
    flow_run_guard,
    release_flow_run,
)
from app.scheduler import tick_due_schedules

UTC = timezone.utc


@pytest.fixture(autouse=True)
def _clean_flow_run_lock():
    """每个测试后清空进程内互斥集合，防失败测试残留污染后续用例。"""
    yield
    from app import runner

    with runner._flow_run_lock:
        runner._active_flow_runs.clear()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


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


# ============ 互斥原语 ============


def test_flow_run_lock_primitives():
    """acquire/release/guard：占用拒绝、异常路径释放、幂等释放。"""
    assert acquire_flow_run(1) is True
    assert acquire_flow_run(1) is False  # 占用中拒绝
    assert acquire_flow_run(2) is True  # 不同流程互不影响
    release_flow_run(1)
    release_flow_run(1)  # 幂等：重复释放安全
    assert acquire_flow_run(1) is True
    release_flow_run(1)
    release_flow_run(2)

    # 上下文管理器：占用中抛 FlowRunBusyError
    with flow_run_guard(3):
        with pytest.raises(FlowRunBusyError):
            with flow_run_guard(3):
                pass
    # 退出后释放
    assert acquire_flow_run(3) is True
    release_flow_run(3)

    # 上下文管理器：块内异常也释放
    with pytest.raises(RuntimeError):
        with flow_run_guard(4):
            raise RuntimeError("boom")
    assert acquire_flow_run(4) is True
    release_flow_run(4)


# ============ 试运行（debug_run）============


def test_debug_run_busy_409_then_ok(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)

    # 占用锁（模拟另一实例正在运行同一流程）→ 第二次试运行 409 + 中文 detail
    assert acquire_flow_run(flow_id) is True
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 409, r.text
    assert "正在运行" in r.json()["detail"]

    # 占用拒绝不产生运行记录
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=debug", headers=headers).json()
    assert runs["total"] == 0

    # 释放后正常再跑
    release_flow_run(flow_id)
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["outputs"]) == 1

    runs = client.get(f"/api/runs?flow_id={flow_id}&source=debug", headers=headers).json()
    assert runs["total"] == 1
    assert runs["items"][0]["status"] == "ok"


def test_debug_run_releases_lock_on_engine_exception(client, monkeypatch):
    """引擎异常路径也必须释放（finally 验证）。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)

    import app.routers.flows as flows_mod

    def boom(*args, **kwargs):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(flows_mod, "build_engine", boom)
    with pytest.raises(RuntimeError):
        client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)

    # 异常传播后锁已释放 → 可再次获取
    assert acquire_flow_run(flow_id) is True
    release_flow_run(flow_id)

    # 恢复后正常再跑（锁定未残留）
    monkeypatch.undo()
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text


def test_mutex_is_per_flow(client):
    """流程 A 占用不影响流程 B 运行（互斥按流程隔离）。"""
    token = _login(client)
    headers = _auth(token)
    flow_a = _make_flow(client, token)
    flow_b = _make_flow(client, token)

    assert acquire_flow_run(flow_a) is True
    r = client.post(f"/api/flows/{flow_b}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    release_flow_run(flow_a)


# ============ 开放端口（open._execute）============


def test_open_busy_429_then_ok(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)

    # 占用锁 → 开放端口 429（与 L4 限流语义一致）
    assert acquire_flow_run(flow_id) is True
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=headers)
    assert r.status_code == 429, r.text
    assert "正在运行" in r.json()["detail"]

    # 占用拒绝不落运行历史
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=open", headers=headers).json()
    assert runs["total"] == 0

    # 释放后正常再跑
    release_flow_run(flow_id)
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=headers)
    assert r.status_code == 200, r.text

    runs = client.get(f"/api/runs?flow_id={flow_id}&source=open", headers=headers).json()
    assert runs["total"] == 1
    assert runs["items"][0]["status"] == "ok"


# ============ 定时调度（execute_schedule）============


def test_schedule_skip_when_busy_then_executes(client):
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

    # 占用锁 → tick 跳过：不抛异常、状态 skipped、next_run_at 照常推进
    _make_due()
    assert acquire_flow_run(flow_id) is True
    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "skipped"
    assert result["executed"][0]["reason"] == "flow_busy"
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        assert s.next_run_at > datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    runs = client.get(f"/api/schedules/{sid}/runs", headers=headers).json()
    assert len(runs) == 0  # 跳过不产生运行记录

    # 释放后到期 → 正常执行，调度循环继续
    release_flow_run(flow_id)
    _make_due()
    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "ok"
    runs = client.get(f"/api/schedules/{sid}/runs", headers=headers).json()
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"


# ============ Webhook 公开触发 ============


def test_webhook_busy_429_then_ok(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)
    url = _make_webhook(client, token, flow_id)

    # 占用锁 → 429，不写投递日志
    assert acquire_flow_run(flow_id) is True
    r = client.post(url, json={})
    assert r.status_code == 429, r.text
    assert "正在运行" in r.json()["detail"]
    deliveries = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=headers).json()
    assert len(deliveries["items"]) == 0

    # 释放后正常投递
    release_flow_run(flow_id)
    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    deliveries = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=headers).json()
    assert len(deliveries["items"]) == 1
    assert deliveries["items"][0]["status"] == "success"

    runs = client.get(f"/api/runs?flow_id={flow_id}&source=webhook", headers=headers).json()
    assert runs["total"] == 1


# ============ 运行重跑（rerun）============


def test_rerun_busy_409_then_ok(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, token)
    _publish(client, token, flow_id)

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()
    source_run_id = runs["items"][0]["id"]

    # 占用锁 → 重跑 409
    assert acquire_flow_run(flow_id) is True
    r = client.post(f"/api/runs/{source_run_id}/rerun", headers=headers)
    assert r.status_code == 409, r.text
    assert "正在运行" in r.json()["detail"]

    # 释放后重跑正常
    release_flow_run(flow_id)
    r = client.post(f"/api/runs/{source_run_id}/rerun", headers=headers)
    assert r.status_code == 200, r.text
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()
    assert runs["total"] == 2
    assert any(it["source"] == "rerun" for it in runs["items"])


# ============ 用例运行（testcases._run_case）============


def test_testcase_run_busy_409_then_ok(client):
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

    # 占用锁 → 用例运行 409
    assert acquire_flow_run(flow_id) is True
    r = client.post(f"/api/testcases/{case_id}/run", headers=headers)
    assert r.status_code == 409, r.text
    assert "正在运行" in r.json()["detail"]

    # 释放后正常
    release_flow_run(flow_id)
    r = client.post(f"/api/testcases/{case_id}/run", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is True
