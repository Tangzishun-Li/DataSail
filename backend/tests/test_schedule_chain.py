"""Run41-B 调度链：流程运行成功后自动触发下游流程。

覆盖（卡验收）：成功触发下游（下游落一条 source=schedule 运行，参数同名透传）/
失败不触发 / 自指拒绝 / 环拒绝（A→B→A，创建与 PATCH 双路径）/ 深度超限拒绝 /
下游占用跳过（acquire_flow_run 非阻塞）/ 下游归档跳过 / 审计留痕 / 清除链 / 副本继承。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.scheduler import CHAIN_MAX_DEPTH
from app.runner import acquire_flow_run, release_flow_run

UTC = timezone.utc


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = __import__("sqlite3").connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _constant_dsl(start_params: list[dict] | None = None) -> dict:
    """start → constant → output 常量 DSL（无需数据源，必成功；可声明开始参数）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": start_params or []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _sql_dsl(datasource_id: int) -> dict:
    """sql_source（外部库 customers）→ output。"""
    return {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户", "config": {
                "datasource_id": datasource_id,
                "sql": "SELECT name, city FROM customers",
                "params": {},
            }},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_published_flow(
    client, token: str, name: str, start_params: list[dict] | None = None,
    dsl: dict | None = None,
) -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": dsl or _constant_dsl(start_params)}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow_id


def _make_schedule(
    client, token: str, flow_id: int, name: str = "链调度", cron: str = "0 9 * * *",
    params: dict | None = None, downstream: int | None = None,
) -> dict:
    body = {
        "name": name,
        "flow_id": flow_id,
        "version": "v1",
        "cron": cron,
        "params": params or {},
        "enabled": True,
        "downstream_flow_id": downstream,
    }
    r = client.post("/api/schedules", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _flow_runs(flow_id: int) -> list:
    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        return (
            db.query(FlowRun)
            .filter(FlowRun.flow_id == flow_id)
            .order_by(FlowRun.id.asc())
            .all()
        )


def _audit_schedule_logs(resource_id: int) -> list[dict]:
    """该调度的审计记录（create/update，含 detail）。"""
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "schedule", AuditLog.resource_id == resource_id)
            .order_by(AuditLog.id.asc())
            .all()
        )
        return [{"action": r.action, "detail": r.detail or {}} for r in rows]


# ---------- 成功触发 + 参数透传 ----------

def test_chain_success_triggers_downstream_once(client):
    """A(downstream=B) 运行成功 → B 落一条 source=schedule 运行；A 只多自己的 1 条。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    # 列表回显下游字段
    lst = client.get("/api/schedules", headers=_auth(token)).json()
    row = next(x for x in lst if x["id"] == s["id"])
    assert row["downstream_flow_id"] == b_id
    assert row["downstream_flow_name"] == "链下游B"

    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    runs_a, runs_b = _flow_runs(a_id), _flow_runs(b_id)
    assert len(runs_a) == 1  # 只有调度自身的一次运行
    assert len(runs_b) == 1
    assert runs_b[0].source == "schedule"
    assert runs_b[0].status == "ok"
    assert runs_b[0].schedule_id is None  # 链触发运行不挂任何调度的周期


def test_chain_param_passthrough_same_name(client):
    """下游声明入参 → 上游运行参数同名透传；未声明入参 → 空参（缺省默认值由引擎兜底）。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A带参")
    b_id = _make_published_flow(
        client, token, "链下游B带参",
        start_params=[{"name": "city", "type": "string", "required": False, "default": "Beijing"}],
    )
    b_plain_id = _make_published_flow(client, token, "链下游B无参")
    s = _make_schedule(client, token, a_id, downstream=b_id, params={"city": "Shanghai", "extra": 1})
    s2 = _make_schedule(client, token, a_id, name="链调度无参下游", downstream=b_plain_id, params={"city": "Guangzhou"})

    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.json()["ok"] is True
    r2 = client.post(f"/api/schedules/{s2['id']}/run", headers=_auth(token))
    assert r2.json()["ok"] is True

    runs_b = _flow_runs(b_id)
    assert len(runs_b) == 1
    assert sorted(runs_b[0].params_keys) == ["city"]  # 同名透传，多余参数不注入
    assert (runs_b[0].params or {}).get("city") == "Shanghai"

    runs_plain = _flow_runs(b_plain_id)
    assert len(runs_plain) == 1
    assert runs_plain[0].params_keys == []  # 下游无入参 → 空参


# ---------- 失败不触发 ----------

def test_chain_failure_does_not_trigger(client, external_db):
    """上游运行失败（SQL 执行错误）→ 不触发下游（数据链「上游没产出、下游没得消费」）。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "示例库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    a_id = _make_published_flow(client, token, "链上游SQL", dsl=_sql_dsl(r.json()["id"]))
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    # 删掉外部表 → A 运行失败
    conn = __import__("sqlite3").connect(str(external_db))
    conn.execute("DROP TABLE customers")
    conn.commit()
    conn.close()
    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.status_code == 200 and r.json()["ok"] is False

    assert len(_flow_runs(b_id)) == 0  # 下游未被触发
    assert len(_flow_runs(a_id)) == 1 and _flow_runs(a_id)[0].status == "error"


# ---------- 自指 / 环拒绝 ----------

def test_chain_self_ref_rejected_create_and_patch(client):
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")

    # 创建：downstream == 自身 → 400
    r = client.post(
        "/api/schedules",
        json={"name": "自指", "flow_id": a_id, "version": "v1", "cron": "0 9 * * *",
              "params": {}, "enabled": True, "downstream_flow_id": a_id},
        headers=_auth(token),
    )
    assert r.status_code == 400, r.text
    assert "自身" in r.json()["detail"]

    # PATCH：改出自身 → 400
    s = _make_schedule(client, token, a_id)
    r = client.patch(f"/api/schedules/{s['id']}", json={"downstream_flow_id": a_id}, headers=_auth(token))
    assert r.status_code == 400, r.text
    assert "自身" in r.json()["detail"]
    # 未落库（PATCH 失败不改变原值）
    row = next(x for x in client.get("/api/schedules", headers=_auth(token)).json() if x["id"] == s["id"])
    assert row["downstream_flow_id"] is None


def test_chain_cycle_rejected_create_and_patch(client):
    """A→B 已存在；再建 B→A（或 PATCH 改出）→ 环拒绝。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s_a = _make_schedule(client, token, a_id, downstream=b_id)  # A→B 合法

    # 创建 B 的调度 downstream=A → 环 A→B→A 拒绝
    r = client.post(
        "/api/schedules",
        json={"name": "回环", "flow_id": b_id, "version": "v1", "cron": "0 9 * * *",
              "params": {}, "enabled": True, "downstream_flow_id": a_id},
        headers=_auth(token),
    )
    assert r.status_code == 400, r.text
    assert "成环" in r.json()["detail"]

    # PATCH 路径同样拒绝
    s_b = _make_schedule(client, token, b_id, name="B任务")
    r = client.patch(f"/api/schedules/{s_b['id']}", json={"downstream_flow_id": a_id}, headers=_auth(token))
    assert r.status_code == 400, r.text
    assert "成环" in r.json()["detail"]

    # 换一个合法下游（C）→ 200；A→B 链不受影响
    c_id = _make_published_flow(client, token, "链下游C")
    r = client.patch(f"/api/schedules/{s_b['id']}", json={"downstream_flow_id": c_id}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["downstream_flow_id"] == c_id


# ---------- 深度超限拒绝 ----------

def test_chain_depth_limit_refused(client):
    """A→B→C→D→E→F→G 七级链：连续触发上限 CHAIN_MAX_DEPTH，G 被拒（超限警告日志）。"""
    token = _login(client)
    ids = [_make_published_flow(client, token, f"链流程{chr(65 + i)}") for i in range(7)]
    a_id, b_id, c_id, d_id, e_id, f_id, g_id = ids
    sched_ids: dict[int, int] = {}
    for i in range(6):
        s = _make_schedule(client, token, ids[i], name=f"链调度{chr(65 + i)}", downstream=ids[i + 1])
        sched_ids[ids[i]] = s["id"]

    r = client.post(f"/api/schedules/{sched_ids[a_id]}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    assert CHAIN_MAX_DEPTH == 5
    # B..F 各落 1 条（连续 5 次触发），G 被深度上限拒绝（0 条）
    for fid in (b_id, c_id, d_id, e_id, f_id):
        runs = _flow_runs(fid)
        assert len(runs) == 1, f"flow {fid} 应被触发 1 次"
        assert runs[0].status == "ok"
    assert _flow_runs(g_id) == []
    # A 自身也只有 1 条调度运行
    assert len(_flow_runs(a_id)) == 1


# ---------- 下游占用跳过 ----------

def test_chain_downstream_busy_skip(client):
    """下游流程被占用（acquire_flow_run 非阻塞）→ 本次跳过 + 不阻塞；释放后恢复触发。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    # 模拟 B 正在运行：占用互斥锁
    assert acquire_flow_run(b_id) is True
    try:
        r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is True  # 上游照常成功，下游跳过不影响本调度
        assert _flow_runs(b_id) == []
    finally:
        release_flow_run(b_id)

    # 释放后再次运行 → 下游正常触发
    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.json()["ok"] is True
    assert len(_flow_runs(b_id)) == 1


# ---------- 下游不可用跳过 + 清除链 + 副本继承 + 审计 ----------

def test_chain_downstream_archived_or_deleted_skip(client):
    """下游归档 / 软删除 → 触发跳过（防御性，不报错）；恢复后原样可触发。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    # 归档 B → 触发跳过
    r = client.patch(f"/api/flows/{b_id}", json={"archived": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.json()["ok"] is True
    assert _flow_runs(b_id) == []

    # 取消归档 → 恢复触发
    r = client.patch(f"/api/flows/{b_id}", json={"archived": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.json()["ok"] is True
    assert len(_flow_runs(b_id)) == 1


def test_chain_clear_downstream_via_patch(client):
    """PATCH 显式传 downstream_flow_id=null → 清除链；不传该字段 → 不动。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    # 不传 downstream 字段（只改名称）→ 链保持
    r = client.patch(f"/api/schedules/{s['id']}", json={"name": "改名"}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["downstream_flow_id"] == b_id

    # 显式 null → 清除
    r = client.patch(f"/api/schedules/{s['id']}", json={"downstream_flow_id": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["downstream_flow_id"] is None

    # 清除后运行不再触发下游
    r = client.post(f"/api/schedules/{s['id']}/run", headers=_auth(token))
    assert r.json()["ok"] is True
    assert _flow_runs(b_id) == []


def test_chain_duplicate_inherits_downstream(client):
    """复制调度：downstream_flow_id 随副本整体继承。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    copy = client.post(f"/api/schedules/{s['id']}/duplicate", headers=_auth(token)).json()
    assert copy["id"] != s["id"]
    assert copy["downstream_flow_id"] == b_id


def test_chain_audit_records_downstream(client):
    """审计：create / update（含清除）detail 均含 downstream_flow_id。"""
    token = _login(client)
    a_id = _make_published_flow(client, token, "链上游A")
    b_id = _make_published_flow(client, token, "链下游B")
    s = _make_schedule(client, token, a_id, downstream=b_id)

    logs = _audit_schedule_logs(s["id"])
    create_log = next(x for x in logs if x["action"] == "create")
    assert create_log["detail"].get("downstream_flow_id") == b_id

    # PATCH 改下游 → update 审计 changed 含 downstream_flow_id，detail 带新值
    r = client.patch(f"/api/schedules/{s['id']}", json={"downstream_flow_id": None}, headers=_auth(token))
    assert r.status_code == 200
    logs = _audit_schedule_logs(s["id"])
    update_log = next(x for x in logs if x["action"] == "update")
    assert "downstream_flow_id" in update_log["detail"].get("changed", [])
    assert update_log["detail"].get("downstream_flow_id") is None

    # 普通 PATCH（不含 downstream 字段）→ changed 不含 downstream
    r = client.patch(f"/api/schedules/{s['id']}", json={"cron": "*/5 * * * *"}, headers=_auth(token))
    assert r.status_code == 200
    logs = _audit_schedule_logs(s["id"])
    update_log = [x for x in logs if x["action"] == "update"][-1]
    assert "downstream_flow_id" not in update_log["detail"].get("changed", [])


# ---------- 链续接参数：上游运行参数沿链透传 ----------

def test_chain_multi_hop_param_flow(client):
    """A→B→C 两级链：B 的链续接把 B 的入参（透传自 A）继续传给 C（同名透传逐级）。"""
    token = _login(client)
    start_param = [{"name": "city", "type": "string", "required": False, "default": "Beijing"}]
    a_id = _make_published_flow(client, token, "链上游A", start_params=start_param)
    b_id = _make_published_flow(client, token, "链中游B", start_params=start_param)
    c_id = _make_published_flow(client, token, "链下游C", start_params=start_param)
    _make_schedule(client, token, a_id, name="A任务", downstream=b_id, params={"city": "Shenzhen"})
    _make_schedule(client, token, b_id, name="B任务", downstream=c_id)

    r = client.post(f"/api/schedules/{_schedule_id_by_name(client, token, 'A任务')}/run", headers=_auth(token))
    assert r.json()["ok"] is True

    runs_b, runs_c = _flow_runs(b_id), _flow_runs(c_id)
    assert len(runs_b) == 1 and len(runs_c) == 1
    assert (runs_b[0].params or {}).get("city") == "Shenzhen"
    assert (runs_c[0].params or {}).get("city") == "Shenzhen"  # 逐级透传
    assert _flow_runs(a_id)[0].source == "schedule"


def _schedule_id_by_name(client, token: str, name: str) -> int:
    for s in client.get("/api/schedules", headers=_auth(token)).json():
        if s["name"] == name:
            return s["id"]
    raise AssertionError(f"调度 {name} 不存在")
