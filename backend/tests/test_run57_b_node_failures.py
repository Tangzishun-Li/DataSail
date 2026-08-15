"""Run57-B 节点失败分布 API：/api/stats/node-failures 跨运行聚合验证。

覆盖（任务验收口径）：多运行多节点聚合（失败/成功节点区分）/ 同 label 跨流程
合并计数 + flow_count / 失败率与 runs_containing 口径 / 老记录无 node_outputs
容错 / 非 dict 与空 dict 跳过 / 窗口过滤（7 天外不计入、30 天计入）/ 空态 /
Top10 截断与排序（failures 降序、并列按失败率）/ 未知节点退回 node_id /
__records_dropped__ 标记键跳过 / 匿名 401 / days 白名单 422 / 归属隔离。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.models import Flow, FlowRun

SHANGHAI = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")
    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()
    from app.main import app

    return TestClient(app)


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_flow(db, name: str, nodes: list[dict] | None = None) -> Flow:
    f = Flow(name=name, dsl={"nodes": nodes or [], "edges": []}, current_version="v1")
    db.add(f)
    db.commit()
    db.refresh(f)
    return f


def _seed_run(
    db,
    *,
    flow_id: int | None = None,
    status: str = "ok",
    node_outputs: object = None,
    days_ago: int = 0,
):
    """插入一条运行记录：上海正午时间落库，保证「days_ago 天前」在窗口内的日桶稳定。

    node_outputs 允许传任意 JSON 值（含 None/空 dict/非 dict 脏数据，容错用例用）。
    """
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
    db.add(
        FlowRun(
            flow_id=flow_id,
            version="v1",
            source="open",
            status=status,
            duration_ms=100,
            error="boom" if status == "error" else "",
            node_outputs=node_outputs,
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


# 通用节点输出摘要（M4 形状）：ok 节点带 status=ok，失败节点带 status=error
def _node(status: str = "ok", error: str = "") -> dict:
    return {"schema": [], "records": [], "row_count": 0, "cached": False, "_truncated": False, "warning": "", "mocked": False, "status": status, "error": error}


def test_node_failures_requires_auth(client):
    """匿名 401（与 stats/overview 一致）。"""
    assert client.get("/api/stats/node-failures").status_code == 401


def test_node_failures_invalid_days(client):
    """days 白名单 {1,7,14,30,90}，越界一律 422。"""
    token = _login(client)
    h = _auth(token)
    for bad in (0, 91, -7, 2, 45):
        assert client.get(f"/api/stats/node-failures?days={bad}", headers=h).status_code == 422, f"days={bad}"
    for d in (1, 7, 14, 30, 90):
        r = client.get(f"/api/stats/node-failures?days={d}", headers=h)
        assert r.status_code == 200, r.text


def test_node_failures_aggregate_and_cross_flow(client):
    """多运行多节点：失败节点按 label 聚合；成功节点计入 runs_containing 不记 failures；
    同 label 跨流程合并计数 + flow_count；失败率口径。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n2", "type": "output", "label": "输出结果", "config": {}},
    ])
    fb = _seed_flow(db, "报表导出", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n3", "type": "transform", "label": "字段清洗", "config": {}},
    ])
    # flow A：run1 失败在 查订单表（输出成功）；run2 失败在 查订单表
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "connect timeout"), "n2": _node()}, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "connect timeout")}, days_ago=0)
    # flow B：同 label 节点也在失败运行中挂掉 → 跨流程合并计数
    _seed_run(db, flow_id=fb.id, status="error", node_outputs={"n1": _node("error", "connect timeout"), "n3": _node("error", "type mismatch")}, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures?days=7", headers=_auth(token)).json()
    assert len(data) == 2
    top = data[0]
    assert top["label"] == "查订单表" and top["type"] == "sql"
    # flow A 两次失败 + flow B 一次失败 → failures=3, runs_containing=3（率 100%）
    assert top["failures"] == 3 and top["runs_containing"] == 3
    assert top["failure_rate"] == 1.0 and top["flow_count"] == 2  # 同 label 跨流程合并
    second = data[1]
    assert second["label"] == "字段清洗" and second["type"] == "transform"
    assert second["failures"] == 1 and second["runs_containing"] == 1
    assert second["failure_rate"] == 1.0 and second["flow_count"] == 1


def test_node_failures_rate_with_ok_appearances(client):
    """失败率口径：节点在失败运行中出现过但未失败（runs_containing > failures），
    失败率 < 100%；只出现未失败的节点不建组不进榜。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n2", "type": "transform", "label": "字段清洗", "config": {}},
    ])
    # run1：n1 失败、n2 成功；run2：n1 成功、n2 失败 → 两者 failures=1, runs_containing=2
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error"), "n2": _node()}, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node(), "n2": _node("error")}, days_ago=0)
    # run3：全部节点成功（引擎级失败无节点背锅）→ 不产生任何组
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node(), "n2": _node()}, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert len(data) == 2  # 全部成功的运行不建组
    by_label = {x["label"]: x for x in data}
    for label in ("查订单表", "字段清洗"):
        # 两节点都在 3 次失败运行中出现（含 run3 全成功），各自只失败 1 次
        assert by_label[label]["failures"] == 1
        assert by_label[label]["runs_containing"] == 3
        assert by_label[label]["failure_rate"] == round(1 / 3, 4)


def test_node_failures_tie_break_by_rate(client):
    """并列按失败率降序：同 failures 数，失败率高者排前。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "流程A", [
        {"id": "n1", "type": "sql", "label": "节点甲", "config": {}},
        {"id": "n2", "type": "sql", "label": "节点乙", "config": {}},
    ])
    # 节点甲：2 运行 2 失败（率 1.0）；节点乙：2 运行 1 失败（率 0.5）
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error"), "n2": _node()}, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n2": _node("error")}, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    # 节点甲 failures=2 率 1.0 排前；节点乙 failures=1 率 0.5 排后
    assert [x["label"] for x in data] == ["节点甲", "节点乙"]
    assert [x["failures"] for x in data] == [2, 1]
    assert data[0]["failure_rate"] == 1.0 and data[1]["failure_rate"] == 0.5


def test_node_failures_old_records_tolerated(client):
    """老记录容错：node_outputs NULL 的运行跳过；空 dict / 非 dict / 无 status 条目不炸。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n2", "type": "sql", "label": "查库存表", "config": {}},
    ])
    _seed_run(db, flow_id=fa.id, status="error", node_outputs=None, days_ago=0)           # M4 之前老记录
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={}, days_ago=0)              # 空 dict
    _seed_run(db, flow_id=fa.id, status="error", node_outputs=[1, 2], days_ago=0)          # 非 dict 脏数据
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": {"records": [], "row_count": 1}}, days_ago=0)  # 无 status 老条目
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0)  # 有效失败
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    # 无 status 的 n1 条目：未失败 → 不记 failures，但该节点确实出现在失败运行中
    # （有 records/row_count）→ 计入 runs_containing（与「含成功节点」同口径），
    # 失败率 = 1/2；仅最后一次失败 → failures=1。
    assert len(data) == 1
    assert data[0]["label"] == "查订单表" and data[0]["failures"] == 1
    assert data[0]["runs_containing"] == 2 and data[0]["failure_rate"] == 0.5


def test_node_failures_records_dropped_marker(client):
    """__records_dropped__ 顶层标记键不参与统计，条目仍正常聚合。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"__records_dropped__": True, "n1": _node("error")}, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert len(data) == 1 and data[0]["label"] == "查订单表" and data[0]["failures"] == 1


def test_node_failures_days_filter(client):
    """跨天：7 天窗口外（8 天前）的失败不统计；30 天窗口计入。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=8)   # 7 天窗口外
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=20)  # 30 天窗口内
    db.close()

    h = _auth(token)
    d7 = client.get("/api/stats/node-failures?days=7", headers=h).json()
    assert d7 == []  # 两条都在 7 天窗口外

    d30 = client.get("/api/stats/node-failures?days=30", headers=h).json()
    assert len(d30) == 1 and d30[0]["failures"] == 2


def test_node_failures_ok_runs_excluded(client):
    """仅成功/限流运行 → 空列表（前端据此显示「窗口内无失败节点」）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="ok", node_outputs={"n1": _node()}, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="rate_limited", node_outputs=None, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert data == []


def test_node_failures_unknown_node_fallback(client):
    """节点不在流程当前 DSL（已删除/改名）→ 退回 node_id 作 label，type 为空串。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"ghost_node": _node("error")}, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert len(data) == 1
    assert data[0]["label"] == "ghost_node" and data[0]["type"] == ""


def test_node_failures_flow_deleted(client):
    """流程已删除（outerjoin 落空）→ 节点退回 node_id，不炸。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0)
    db.query(Flow).filter(Flow.id == fa.id).delete()  # 软删不落 deleted_at，直接物理删行模拟外键悬空
    db.commit()
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert len(data) == 1 and data[0]["label"] == "n1" and data[0]["failures"] == 1


def test_node_failures_top10(client):
    """Top10 截断：12 个失败节点只返回 10 个，按 failures 降序。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": f"n{i}", "type": "sql", "label": f"节点{i:02d}", "config": {}} for i in range(12)])
    for i in range(12):
        _seed_run(db, flow_id=fa.id, status="error", node_outputs={f"n{i}": _node("error")}, days_ago=0)
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert len(data) == 10
    assert all(data[i]["failures"] >= data[i + 1]["failures"] for i in range(len(data) - 1))


def test_node_failures_owner_isolation(client):
    """普通用户只统计自己流程的失败（管理员全量）。"""
    token = _login(client)
    admin_headers = _auth(token)
    db = db_module.SessionLocal()
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alicepass1", "is_admin": False},
        headers=admin_headers,
    )
    assert r.status_code in (200, 201), r.text
    alice_id = r.json()["id"]
    r = client.post(
        "/api/users",
        json={"username": "bob", "password": "bobpass123", "is_admin": False},
        headers=admin_headers,
    )
    bob_id = r.json()["id"]

    f_alice = Flow(name="Alice流程", dsl={"nodes": [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}], "edges": []}, current_version="v1", owner_id=alice_id)
    f_bob = Flow(name="Bob流程", dsl={"nodes": [{"id": "n1", "type": "sql", "label": "查库存表", "config": {}}], "edges": []}, current_version="v1", owner_id=bob_id)
    db.add_all([f_alice, f_bob])
    db.commit()
    db.refresh(f_alice)
    db.refresh(f_bob)
    _seed_run(db, flow_id=f_alice.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0)
    _seed_run(db, flow_id=f_bob.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0)
    db.close()

    token_alice = _login(client, username="alice", password="alicepass1")
    data = client.get("/api/stats/node-failures", headers=_auth(token_alice)).json()
    assert len(data) == 1 and data[0]["label"] == "查订单表" and data[0]["failures"] == 1

    data_admin = client.get("/api/stats/node-failures", headers=admin_headers).json()
    assert len(data_admin) == 2
