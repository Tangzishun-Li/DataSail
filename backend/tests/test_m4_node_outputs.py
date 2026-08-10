"""M4 全量运行节点级输出落库：schedule / webhook / open 触发的运行，FlowRun.node_outputs 非空且为截断摘要。

覆盖：
- webhook 成功运行 → node_outputs 含各节点 schema/records(≤10)/row_count/status；
- webhook 大结果（>64KB）→ 全局上限生效：records 丢弃 + __records_dropped__ 标记 + row_count 保留；
- 失败运行（引擎内错误）→ 失败节点带 status=error + error 进快照，已执行节点保留输出；
- schedule tick 触发的运行 → node_outputs 非空（摘要形状）；
- open 端口调用 → node_outputs 摘要落库；
- 老路径兼容：rate_limited 等无引擎结果的运行 node_outputs 保持 None。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient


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


def _constant_dsl(rows: list[dict], extra_nodes: list[dict] | None = None) -> dict:
    """constant → output 流程；extra_nodes 可插入 n1 与 n2 之间的中间节点。"""
    nodes = [
        {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": list(rows[0].keys()) if rows else [], "rows": rows}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ]
    edges = [{"id": "e1", "source": "n1", "target": "n2"}]
    if extra_nodes:
        nodes = [nodes[0], *extra_nodes, nodes[1]]
        prev = "n1"
        for i, extra in enumerate(extra_nodes):
            edges.append({"id": f"e{i+2}", "source": prev, "target": extra["id"]})
            prev = extra["id"]
        edges.append({"id": f"e{len(extra_nodes)+2}", "source": prev, "target": "n2"})
    return {"nodes": nodes, "edges": edges}


def _make_flow(client, token: str, name: str, dsl: dict) -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_publish_webhook(client, token: str, flow_id: int) -> str:
    assert client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token)).status_code == 200
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _run_detail(client, token: str, run_id: int) -> dict:
    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


# ============ webhook 成功运行：摘要落库 ============

def test_webhook_run_persists_node_outputs_summary(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "M4摘要", _constant_dsl([{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]))
    url = _make_publish_webhook(client, token, flow_id)

    r = client.post(url, json={})
    assert r.status_code == 200, r.text

    # 找到该 webhook 触发的运行
    runs = client.get("/api/runs?source=webhook", headers=_auth(token)).json()["items"]
    assert len(runs) == 1
    detail = _run_detail(client, token, runs[0]["id"])

    no = detail["node_outputs"]
    assert no is not None and "n1" in no and "n2" in no
    n1 = no["n1"]
    # 摘要形状：schema / 预览 records / 总数 / 状态
    assert [c["name"] for c in n1["schema"]] == ["a", "b"]
    assert n1["row_count"] == 2
    assert len(n1["records"]) == 2
    assert n1["records"][0] == {"a": 1, "b": "x"}
    assert n1["status"] == "ok"
    assert n1["error"] == ""
    assert "cached" in n1 and "_truncated" in n1 and "mocked" in n1


# ============ 大结果：64KB 全局上限生效 ============

def test_webhook_big_output_records_dropped(client):
    token = _login(client)
    # 每行 ~30KB：10 行预览 ≈ 600KB（两节点）> 64KB，3 行降级 ≈ 180KB 仍超
    # → records 全丢弃，只留行数/字段摘要 + __records_dropped__ 标记
    rows = [{"v": f"payload-{i}-" + "x" * 30000} for i in range(20)]
    flow_id = _make_flow(client, token, "M4大结果", _constant_dsl(rows))
    url = _make_publish_webhook(client, token, flow_id)

    r = client.post(url, json={})
    assert r.status_code == 200, r.text

    run_id = client.get("/api/runs?source=webhook", headers=_auth(token)).json()["items"][0]["id"]
    no = _run_detail(client, token, run_id)["node_outputs"]
    assert no is not None
    assert no["__records_dropped__"] is True
    n1 = no["n1"]
    assert n1["records"] == []
    assert n1["row_count"] == 20
    assert len(n1["schema"]) == 1
    assert n1["status"] == "ok"


def test_webhook_mid_output_records_trimmed_to_10(client):
    token = _login(client)
    # 20 行 × ~700 字节 ≈ 14KB（两节点 10 行预览）< 64KB → 只留前 10 行预览 + row_count
    rows = [{"v": f"payload-{i}-" + "x" * 680} for i in range(20)]
    flow_id = _make_flow(client, token, "M4中结果", _constant_dsl(rows))
    url = _make_publish_webhook(client, token, flow_id)

    assert client.post(url, json={}).status_code == 200
    run_id = client.get("/api/runs?source=webhook", headers=_auth(token)).json()["items"][0]["id"]
    no = _run_detail(client, token, run_id)["node_outputs"]
    assert "__records_dropped__" not in no
    assert len(no["n1"]["records"]) == 10
    assert no["n1"]["row_count"] == 20


# ============ 失败运行：失败节点进快照 ============

def test_webhook_failed_run_keeps_partial_node_outputs(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    token = _login(client)
    # n1 正常出 2 行 → n2 脚本节点抛错 → n3 输出（永不执行）
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}, {"a": 2}]}},
            {"id": "n2", "type": "script", "label": "炸", "config": {"expressions": [{"as": "bad", "expr": "1 / 0"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    flow_id = _make_flow(client, token, "M4失败", dsl)
    url = _make_publish_webhook(client, token, flow_id)

    r = client.post(url, json={})
    assert r.status_code == 400  # 重试耗尽后返回失败

    run_id = client.get("/api/runs?source=webhook", headers=_auth(token)).json()["items"][0]["id"]
    detail = _run_detail(client, token, run_id)
    assert detail["status"] == "error"
    # 失败运行也带详情（入参快照 → has_detail=true），抽屉才能展示节点定位
    assert detail["has_detail"] is True
    no = detail["node_outputs"]
    assert no is not None
    # 已执行节点保留输出
    assert no["n1"]["row_count"] == 2
    assert no["n1"]["status"] == "ok"
    # 失败节点：无输出帧但带 status/error
    assert no["n2"]["status"] == "error"
    assert "ZeroDivisionError" in no["n2"]["error"]
    assert no["n2"]["records"] == []
    # n3 未执行 → 不在快照里
    assert "n3" not in no


# ============ schedule tick 运行 ============

def test_schedule_tick_run_persists_node_outputs(client, tmp_path):
    from datetime import datetime, timedelta, timezone

    from app import db as db_module
    from app.models import FlowSchedule
    from app.scheduler import tick_due_schedules

    token = _login(client)
    flow_id = _make_flow(client, token, "M4定时", _constant_dsl([{"a": 1}, {"a": 2}, {"a": 3}]))
    assert client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token)).status_code == 200
    r = client.post(
        "/api/schedules",
        json={"name": "M4定时任务", "flow_id": flow_id, "version": "v1", "cron": "*/5 * * * *", "params": {}, "enabled": True},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    # 拨到过去 → tick 触发
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()

    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "ok"

    runs = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token)).json()
    assert len(runs) == 1
    detail = _run_detail(client, token, runs[0]["id"])
    no = detail["node_outputs"]
    assert no is not None
    assert no["n1"]["row_count"] == 3
    assert len(no["n1"]["records"]) == 3
    assert no["n2"]["status"] == "ok"


# ============ open 端口运行 ============

def test_open_run_persists_node_outputs(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "M4开放", _constant_dsl([{"a": 10}]))
    assert client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token)).status_code == 200

    r = client.get(f"/api/open/{flow_id}/v1", headers=_auth(token))
    assert r.status_code == 200, r.text

    runs = client.get("/api/runs?source=open", headers=_auth(token)).json()["items"]
    assert len(runs) == 1
    no = _run_detail(client, token, runs[0]["id"])["node_outputs"]
    assert no is not None
    assert no["n1"]["row_count"] == 1
    assert no["n1"]["records"][0] == {"a": 10}


# ============ 无引擎结果路径保持 None（老语义兼容） ============

def test_rate_limited_run_node_outputs_stays_null(client):
    """限流拒绝没有引擎结果 → node_outputs 保持 None（前端优雅降级分支）。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "M4限流", _constant_dsl([{"a": 1}]))
    assert client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token)).status_code == 200

    # 直接触发限流：用无权限 key 循环打开放端口，或对不存在版本触发 429 不现实——
    # 改为直插语义等价记录：rate_limited 的 record_run 调用不带 node_outputs 参数
    from app import db as db_module
    from app.models import FlowRun
    from app.runner import record_run

    with db_module.SessionLocal() as db:
        run = record_run(
            db,
            flow_id=flow_id,
            version="v1",
            source="open",
            status="rate_limited",
            params_keys=[],
        )
        rid = run.id
    detail = _run_detail(client, token, rid)
    assert detail["node_outputs"] is None
    assert detail["has_detail"] is False  # 老形状：无快照 → 前端 EmptyState


# ============ 存储体积上限自检（单次运行 node_outputs 落库大小） ============

def test_node_outputs_storage_cap(client, tmp_path):
    """单次运行 node_outputs 序列化后远小于原始结果（截断生效，不撑库）。"""
    token = _login(client)
    rows = [{"v": f"payload-{i}-" + "x" * 680} for i in range(500)]  # ~350KB 原始
    flow_id = _make_flow(client, token, "M4体积", _constant_dsl(rows))
    url = _make_publish_webhook(client, token, flow_id)
    assert client.post(url, json={}).status_code == 200

    import sqlite3

    conn = sqlite3.connect(str(tmp_path / "meta.db"))
    try:
        row = conn.execute("SELECT node_outputs FROM flow_runs ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    assert row is not None and row[0] is not None
    size = len(row[0].encode("utf-8")) if isinstance(row[0], str) else len(json.dumps(row[0]).encode("utf-8"))
    # 350KB 原始结果 → 摘要（每节点仅 10 行预览 + 行数/字段）远小于原始体积
    assert size < 64 * 1024
    no = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    assert no["n1"]["row_count"] == 500
    assert len(no["n1"]["records"]) == 10
    assert "__records_dropped__" not in no
