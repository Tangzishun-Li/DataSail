"""K1 流程批量删除端点：POST /api/flows/batch-delete 集成测试。

覆盖验收点：
- 批量删除多个自有流程 → deleted=N，列表剩余正确
- 越权跳过：ids 混入他人流程 → skipped=[forbidden]，仅删自己的
- 空 ids → deleted=0 且 200（幂等安全）
- 同一请求重复 id 去重
- 未登录 401
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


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


def _list_ids(client, token: str) -> list[int]:
    r = client.get("/api/flows", headers=_auth(token))
    assert r.status_code == 200, r.text
    return [f["id"] for f in r.json()]


# ---------- 批量删除 ----------

def test_batch_delete_multiple_own(client):
    token = _login(client)
    headers = _auth(token)
    f1 = _make_flow(client, token, "批量A")
    f2 = _make_flow(client, token, "批量B")
    f3 = _make_flow(client, token, "批量C")

    r = client.post("/api/flows/batch-delete", json={"ids": [f1, f3]}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"deleted": 2, "skipped": []}

    remaining = _list_ids(client, token)
    assert f2 in remaining and f1 not in remaining and f3 not in remaining
    # 列表响应确认删除生效（数量 -2）
    assert len(remaining) == 1


def test_batch_delete_skips_foreign_and_missing(client):
    admin_token = _login(client)
    _create_user(client, admin_token, "alice")
    _create_user(client, admin_token, "bob")
    alice_token = _login(client, "alice", "pass123456")
    bob_token = _login(client, "bob", "pass123456")

    a1 = _make_flow(client, alice_token, "爱丽丝流程")
    _make_flow(client, alice_token, "爱丽丝流程2")
    b1 = _make_flow(client, bob_token, "鲍勃流程")

    r = client.post(
        "/api/flows/batch-delete",
        json={"ids": [a1, b1, 999999]},
        headers=_auth(alice_token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] == 1
    reasons = {s["id"]: s["reason"] for s in body["skipped"]}
    assert reasons == {b1: "forbidden", 999999: "not_found"}

    # 越权流程未被动到
    assert b1 in _list_ids(client, bob_token)


def test_batch_delete_empty_ids(client):
    token = _login(client)
    r = client.post("/api/flows/batch-delete", json={"ids": []}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 0, "skipped": []}


def test_batch_delete_dedupes_duplicate_ids(client):
    token = _login(client)
    f1 = _make_flow(client, token, "去重A")
    f2 = _make_flow(client, token, "去重B")

    r = client.post("/api/flows/batch-delete", json={"ids": [f1, f1, f2, f1]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "skipped": []}
    assert _list_ids(client, token) == []


def test_batch_delete_requires_auth(client):
    r = client.post("/api/flows/batch-delete", json={"ids": [1]})
    assert r.status_code == 401


def test_batch_delete_bad_body(client):
    token = _login(client)
    r = client.post("/api/flows/batch-delete", json={"ids": "not-a-list"}, headers=_auth(token))
    assert r.status_code == 422
