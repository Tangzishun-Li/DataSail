"""空 DSL / 开始节点语义（Run 12）：创建允许空画布，「至少一个节点」推迟到发布。

背景：新建流程主路径此前必失败（前端发空 DSL → 422「流程至少需要一个节点」）。
现在：创建/编辑允许空 DSL（前端会自动附带一个开始节点），发布时才强制 ≥1 节点。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def _login(client: TestClient) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    with TestClient(app) as c:
        yield c


def test_create_empty_dsl_ok(client):
    """空画布允许创建：这是「新建流程」主路径的基础。"""
    r = client.post(
        "/api/flows", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=_auth(_login(client))
    )
    assert r.status_code == 201, r.text
    assert r.json()["id"] > 0


def test_update_to_empty_dsl_ok(client):
    """编辑保存为空画布也允许（用户把节点全删了也能存）。"""
    token = _login(client)
    r = client.post(
        "/api/flows", json={"name": "有节点", "dsl": {"nodes": [], "edges": []}}, headers=_auth(token)
    )
    flow_id = r.json()["id"]
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "删光了", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text


def test_publish_empty_flow_rejected(client):
    """「至少一个节点」推迟到发布时强制。"""
    token = _login(client)
    r = client.post(
        "/api/flows", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=_auth(token)
    )
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 422
    assert "至少需要一个节点" in r.json()["detail"]


def test_debug_run_empty_flow_ok(client):
    """空画布试运行不报错：无节点 → 无输出。"""
    token = _login(client)
    r = client.post(
        "/api/flows", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=_auth(token)
    )
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output"] is None
    assert data["node_outputs"] == {}


def test_start_node_flow_create_and_publish(client):
    """前端新建流程自动带开始节点 → 可直接发布。"""
    token = _login(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 48, "y": 48}},
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "带开始节点", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v1"
