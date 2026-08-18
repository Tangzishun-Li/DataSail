"""Run58-D 节点钻取 API：/api/stats/node-failures sample_run_ids + list_runs node_label 过滤验证。

覆盖（任务验收口径）：sample_run_ids 最近 3 个失败运行 id（created_at 倒序）/
单运行同 label 去重 / 老记录 node_outputs NULL 兼容（不进 sample_list 也不炸）/
节点已删除或改名退回 node_id（与 node-failures 一致）/ list_runs node_label
过滤（status∈error/rate_limited 且该节点失败才命中；成功/其它节点运行排除）/
无 node_label 参数行为不变（向后兼容）/ 普通用户归属隔离 / node_label 超长 422。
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


def _seed_flow(db, name: str, nodes: list[dict] | None = None, owner_id: int | None = None) -> Flow:
    f = Flow(name=name, dsl={"nodes": nodes or [], "edges": []}, current_version="v1", owner_id=owner_id)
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
    hours_ago: int = 0,
):
    """插入一条运行记录：上海正午时间落库，days_ago/hours_ago 控制时间戳（倒序用）。

    node_outputs 允许传任意 JSON 值（含 None/空 dict/非 dict 脏数据，容错用例用）。
    """
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    base = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = (base - timedelta(hours=hours_ago)).astimezone(timezone.utc).replace(tzinfo=None)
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


def _node(status: str = "ok", error: str = "") -> dict:
    return {"schema": [], "records": [], "row_count": 0, "cached": False, "_truncated": False, "warning": "", "mocked": False, "status": status, "error": error}


def _by_label(data: list[dict], label: str) -> dict:
    return next(x for x in data if x["label"] == label)


def test_node_failures_sample_run_ids_recent3_desc(client):
    """sample_run_ids = 该 label 失败的最多 3 个运行 id，按 created_at 倒序（同秒按 id 倒序）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n2", "type": "output", "label": "输出结果", "config": {}},
    ])
    # 5 次失败：今天 2 次（n1+n2 同运行去重只计 1）/ 1 天前 / 2 天前 / 3 天前 / 4 天前
    # 期望 sample = 最近 3 个运行 id（今天 2 个 + 1 天前），且倒序（今天最新在前）
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "a"), "n2": _node("error", "b")}, days_ago=0)      # run1（n1+n2 双失败同运行）
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "c")}, days_ago=0, hours_ago=3)                   # run2（3 小时前）
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "d")}, days_ago=1)                               # run3
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "e")}, days_ago=2)                               # run4
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error", "f")}, days_ago=3)                               # run5
    db.close()

    ids = [r.id for r in db_module.SessionLocal().query(FlowRun).order_by(FlowRun.id).all()]
    r1, r2, r3, r4, r5 = ids
    data = client.get("/api/stats/node-failures?days=7", headers=_auth(token)).json()
    top = _by_label(data, "查订单表")
    # 倒序：run2（3h 前，非今午）< run1（今午）→ 按 created_at desc 应先 run1 后 run2…… 核对精确顺序由下面断言：
    # created_at 排序：run1=今午12:00（最新）> run2=今午9:00 > run3=昨午 > run4 > run5
    assert top["sample_run_ids"] == [r1, r2, r3]  # 最近 3 个，时间倒序
    # 输出结果的 sample 只含 run1（它只在 run1 失败）
    out = _by_label(data, "输出结果")
    assert out["sample_run_ids"] == [r1]
    assert top["failures"] == 5


def test_node_failures_sample_ids_old_records_null_ok(client):
    """老记录 node_outputs NULL 兼容：不进聚合、不进 sample_run_ids，接口不炸。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="error", node_outputs=None, days_ago=0)      # M4 前老记录（无节点维度）
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0, hours_ago=1)  # 有效失败
    db.close()

    data = client.get("/api/stats/node-failures", headers=_auth(token)).json()
    assert len(data) == 1 and data[0]["label"] == "查订单表"
    assert data[0]["failures"] == 1  # 老记录不计入
    assert len(data[0]["sample_run_ids"]) == 1  # 只有有效失败那条


def test_list_runs_node_label_filter(client):
    """list_runs node_label：仅命中该节点失败（status=error）的运行；成功节点/其它节点/老记录排除；
    status∈error/rate_limited 均命中；无 node_label 时列表全量（向后兼容）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n2", "type": "output", "label": "输出结果", "config": {}},
    ])
    _seed_run(db, flow_id=fa.id, status="ok", node_outputs={"n1": _node(), "n2": _node()}, days_ago=0)                  # ok 运行：排除
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error"), "n2": _node()}, days_ago=0, hours_ago=1)  # n1 失败 n2 成功
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n2": _node("error")}, days_ago=0, hours_ago=2)          # n2 失败：查订单表不命中
    _seed_run(db, flow_id=fa.id, status="rate_limited", node_outputs={"n1": _node("error")}, days_ago=0, hours_ago=3)  # rate_limited 内 n1 失败：命中
    _seed_run(db, flow_id=fa.id, status="error", node_outputs=None, days_ago=0, hours_ago=4)                            # 老记录无 node_outputs：排除
    db.close()

    h = _auth(token)
    r = client.get("/api/runs?node_label=查订单表", headers=h)
    assert r.status_code == 200
    data = r.json()
    # 命中：今午 n1 失败 + rate_limited n1 失败（默认 id desc：后插入的 rate_limited 排前）
    assert data["total"] == 2 and len(data["items"]) == 2
    assert [it["status"] for it in data["items"]] == ["rate_limited", "error"]
    assert data["items"][0]["id"] > data["items"][1]["id"]

    # 输出结果 label：只命中 n2 失败那条（n1 失败运行中 n2 是 ok → 不命中；rate_limited 无 n2）
    r2 = client.get("/api/runs?node_label=输出结果", headers=h)
    assert r2.json()["total"] == 1

    # 不存在的 label → 空
    r3 = client.get("/api/runs?node_label=不存在的节点", headers=h)
    assert r3.json()["total"] == 0

    # 无 node_label：全量（5 条，含 ok/老记录）——向后兼容
    r4 = client.get("/api/runs", headers=h)
    assert r4.json()["total"] == 5


def test_list_runs_node_label_fallback_node_id(client):
    """节点已删除/改名（不在流程当前 DSL）→ 退回 node_id 精确匹配，与 node-failures 一致。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    # 运行落库时节点叫 n1，后来 DSL 里把它改名/删除 → node_outputs 仍含 ghost_node
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"ghost_node": _node("error")}, days_ago=0)
    db.close()

    h = _auth(token)
    # node-failures 聚合退回 node_id → label 是 ghost_node
    data = client.get("/api/stats/node-failures", headers=h).json()
    assert len(data) == 1 and data[0]["label"] == "ghost_node"
    assert data[0]["sample_run_ids"]  # 非空
    # list_runs 同样按 node_id 命中
    r = client.get("/api/runs?node_label=ghost_node", headers=h)
    assert r.json()["total"] == 1
    # 按旧 label 查不到（DSL 已不含该 label）
    r2 = client.get("/api/runs?node_label=查订单表", headers=h)
    assert r2.json()["total"] == 0


def test_list_runs_node_label_backward_compat(client):
    """无 node_label 参数：返回行为与之前完全一致（total=全量、默认 id desc 排序、500 上限）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [{"id": "n1", "type": "sql", "label": "查订单表", "config": {}}])
    _seed_run(db, flow_id=fa.id, status="ok", node_outputs={"n1": _node()}, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=1)
    db.close()

    r = client.get("/api/runs", headers=_auth(token))
    assert r.status_code == 200
    d = r.json()
    assert d["total"] == 2 and len(d["items"]) == 2
    assert d["items"][0]["id"] > d["items"][1]["id"]  # 默认 id desc


def test_list_runs_node_label_owner_isolation(client):
    """越权隔离：普通用户 node_label 只统计自己流程的运行，看不到他人流程（与 stats 同口径）。"""
    token = _login(client)
    admin_headers = _auth(token)
    db = db_module.SessionLocal()
    r = client.post("/api/users", json={"username": "alice", "password": "alicepass1", "is_admin": False}, headers=admin_headers)
    assert r.status_code in (200, 201), r.text
    alice_id = r.json()["id"]
    r = client.post("/api/users", json={"username": "bob", "password": "bobpass123", "is_admin": False}, headers=admin_headers)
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
    # alice 查自己 label 命中 1 条；查 bob 的 label（跨归属）→ 命中 0（不会泄露）
    r_a = client.get("/api/runs?node_label=查订单表", headers=_auth(token_alice))
    assert r_a.json()["total"] == 1
    r_b = client.get("/api/runs?node_label=查库存表", headers=_auth(token_alice))
    assert r_b.json()["total"] == 0
    # 管理员全量 → 两个 label 各 1 条
    r_admin = client.get("/api/runs?node_label=查库存表", headers=admin_headers)
    assert r_admin.json()["total"] == 1


def test_list_runs_node_label_overlong_422(client):
    """node_label 超过 128 字符 → 422（FastAPI Query max_length）。"""
    token = _login(client)
    r = client.get(f"/api/runs?node_label={'长' * 129}", headers=_auth(token))
    assert r.status_code == 422
    # 恰好 128 字符通过（哪怕无命中，200 + total 0）
    r2 = client.get(f"/api/runs?node_label={'长' * 128}", headers=_auth(token))
    assert r2.status_code == 200 and r2.json()["total"] == 0


def test_list_runs_node_label_pagination_after_filter(client):
    """分页作用在 node_label 过滤之后：total 为过滤后总数，limit/offset 按过滤结果切片。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询", [
        {"id": "n1", "type": "sql", "label": "查订单表", "config": {}},
        {"id": "n2", "type": "output", "label": "输出结果", "config": {}},
    ])
    # 6 次 n1 失败 + 1 次 n2 失败（n2 独占最后一小时）
    for i in range(6):
        _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n1": _node("error")}, days_ago=0, hours_ago=i + 1)
    _seed_run(db, flow_id=fa.id, status="error", node_outputs={"n2": _node("error")}, days_ago=0, hours_ago=0)
    db.close()

    h = _auth(token)
    r1 = client.get("/api/runs?node_label=查订单表&limit=2", headers=h)
    d1 = r1.json()
    assert d1["total"] == 6 and len(d1["items"]) == 2  # total 是过滤后的 6，不是全量 7
    r2 = client.get("/api/runs?node_label=查订单表&limit=2&offset=2", headers=h)
    assert r2.json()["total"] == 6 and len(r2.json()["items"]) == 2
    # offset=5 → 只剩 1 条
    r3 = client.get("/api/runs?node_label=查订单表&limit=2&offset=5", headers=h)
    assert r3.json()["total"] == 6 and len(r3.json()["items"]) == 1