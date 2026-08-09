"""F9 流程星标收藏：starred 字段置位/取消/越权/序列化。

覆盖：星标可切（置位→取消）、FlowOut 序列化带出 starred、
越权操作他人流程 403、不存在的流程 404、非法 body 422。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a');
        """
    )
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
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


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_flow(client, token: str, name: str = "流程") -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": _make_flow_dsl()},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 星标置位 / 取消 / 序列化 ----------

def test_star_set_unset_and_serialized(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "星标测试")

    # 默认未星标
    r = client.get(f"/api/flows/{fid}", headers=headers)
    assert r.status_code == 200
    assert r.json()["starred"] is False

    # 置位：响应带出 starred=true
    r = client.patch(f"/api/flows/{fid}/star", json={"starred": True}, headers=headers)
    assert r.status_code == 200
    assert r.json()["starred"] is True
    assert r.json()["id"] == fid

    # 详情 / 列表均序列化带出
    assert client.get(f"/api/flows/{fid}", headers=headers).json()["starred"] is True
    items = client.get("/api/flows", headers=headers).json()
    assert items[0]["starred"] is True

    # 取消：置回 false
    r = client.patch(f"/api/flows/{fid}/star", json={"starred": False}, headers=headers)
    assert r.status_code == 200
    assert r.json()["starred"] is False
    assert client.get(f"/api/flows/{fid}", headers=headers).json()["starred"] is False

    # 幂等：重复置位同一值仍 200
    client.patch(f"/api/flows/{fid}/star", json={"starred": True}, headers=headers)
    r = client.patch(f"/api/flows/{fid}/star", json={"starred": True}, headers=headers)
    assert r.status_code == 200
    assert r.json()["starred"] is True


# ---------- 越权 ----------

def test_star_foreign_flow_forbidden(client, external_db):
    admin_t = _login(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程")

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    h2 = _auth(t2)

    # 普通用户不能给别人的流程打星标 → 403（且不改变状态）
    r = client.patch(f"/api/flows/{admin_flow}/star", json={"starred": True}, headers=h2)
    assert r.status_code == 403
    assert client.get(f"/api/flows/{admin_flow}", headers=_auth(admin_t)).json()["starred"] is False

    # 管理员可操作任何人的流程（含取消星标）
    alice_flow = _make_flow(client, t2, "alice的流程")
    r = client.patch(f"/api/flows/{alice_flow}/star", json={"starred": True}, headers=_auth(admin_t))
    assert r.status_code == 200
    assert r.json()["starred"] is True


# ---------- 边界 ----------

def test_star_missing_flow_404(client, external_db):
    token = _login(client)
    r = client.patch("/api/flows/99999/star", json={"starred": True}, headers=_auth(token))
    assert r.status_code == 404


def test_star_invalid_body_422(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token)

    # 缺 starred 字段 → 422；非布尔（pydantic 宽松模式不认的字符串）→ 422
    assert client.patch(f"/api/flows/{fid}/star", json={}, headers=headers).status_code == 422
    assert client.patch(f"/api/flows/{fid}/star", json={"starred": "maybe"}, headers=headers).status_code == 422

    # 未登录 → 401
    assert client.patch(f"/api/flows/{fid}/star", json={"starred": True}).status_code == 401
