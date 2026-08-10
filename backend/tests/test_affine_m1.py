"""AFFiNE-M1 列表行信息密度：双时间戳 + 首段摘要数据支撑。

覆盖：列表/详情序列化带出 created_at（与 updated_at 并存）、
node_count 由 DSL.nodes 实时推导（2 节点 / 0 节点 / 无 dsl 容错）、
description 原样透出（前端据此显示描述或自动摘要）。
"""
from __future__ import annotations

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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client, token: str, name: str, dsl: dict, description: str = "") -> dict:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": dsl, "description": description},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_flow_out_carries_created_at_and_updated_at(client):
    """列表/创建响应均带 created_at + updated_at 双时间戳（后端列已存在，纯透出）。"""
    token = _login(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    flow = _make_flow(client, token, "M1双时间", dsl)

    assert flow["created_at"] is not None
    assert flow["updated_at"] is not None
    # 新建后两时间几乎一致（列默认值分别取 _now()，允许亚秒级差）
    assert flow["updated_at"] >= flow["created_at"]

    r = client.get("/api/flows", headers=_auth(token))
    assert r.status_code == 200
    items = r.json()
    assert len(items) == 1
    assert items[0]["created_at"] == flow["created_at"]
    assert items[0]["updated_at"] == flow["updated_at"]

    # 详情接口同样透出
    r = client.get(f"/api/flows/{flow['id']}", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["created_at"] == flow["created_at"]


def test_node_count_derived_from_dsl(client):
    """node_count 由 DSL.nodes 实时推导：2 节点 / 0 节点 / 空 dsl 容错。"""
    token = _login(client)
    two = _make_flow(
        client,
        token,
        "两节点",
        {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [],
        },
    )
    empty = _make_flow(client, token, "空流程", {"nodes": [], "edges": []})
    legacy = _make_flow(client, token, "无节点字段", {})

    r = client.get("/api/flows", headers=_auth(token))
    items = {f["name"]: f for f in r.json()}
    assert items["两节点"]["node_count"] == 2
    assert items["空流程"]["node_count"] == 0
    assert items["无节点字段"]["node_count"] == 0


def test_description_passthrough(client):
    """description 原样透出（前端据此决定显示描述或自动摘要）。"""
    token = _login(client)
    flow = _make_flow(client, token, "带描述", {"nodes": [], "edges": []}, description="按日汇总销量")
    r = client.get("/api/flows", headers=_auth(token))
    items = {f["name"]: f for f in r.json()}
    assert items["带描述"]["description"] == "按日汇总销量"
    assert flow["description"] == "按日汇总销量"
