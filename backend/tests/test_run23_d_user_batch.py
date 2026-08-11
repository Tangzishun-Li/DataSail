"""Run23-D 用户批量启停端点：POST /api/users/batch-disable|batch-enable 集成测试。

覆盖验收点：
- 批量禁用/启用成功 → updated=N，状态列（is_active）正确翻转
- 跳过不存在 id → skipped=[not_found]，其余照常处理
- 防自锁：batch-disable 包含当前管理员自己 → skipped=[self_lock]，自己不被禁用
- 越权：非管理员调用 → 403 整体拒绝
- 审计日志落库：action=batch_disable/batch_enable 各一条，detail 带 id 列表
- 空 ids / 重复 id 去重 / 未登录 401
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


def _create_user(client, token: str, username: str, is_admin: bool = False) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _list_users(client, token: str) -> list[dict]:
    r = client.get("/api/users", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _active_map(client, token: str) -> dict[str, bool]:
    return {u["username"]: u["is_active"] for u in _list_users(client, token)}


def _audit_rows(client, token: str, action: str) -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource=user", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 批量禁用 / 启用成功 ----------

def test_batch_disable_multiple_success(client):
    token = _login(client)
    headers = _auth(token)
    alice = _create_user(client, token, "alice")
    bob = _create_user(client, token, "bob")
    _create_user(client, token, "carol")

    r = client.post("/api/users/batch-disable", json={"ids": [alice["id"], bob["id"]]}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "skipped": []}

    active = _active_map(client, token)
    assert active["alice"] is False and active["bob"] is False
    assert active["carol"] is True and active["admin"] is True


def test_batch_enable_success(client):
    token = _login(client)
    headers = _auth(token)
    alice = _create_user(client, token, "alice")
    client.post("/api/users/batch-disable", json={"ids": [alice["id"]]}, headers=headers)

    r = client.post("/api/users/batch-enable", json={"ids": [alice["id"]]}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1, "skipped": []}
    assert _active_map(client, token)["alice"] is True


# ---------- 跳过不存在 / 防自锁 / 越权 ----------

def test_batch_disable_skips_not_found_and_self_lock(client):
    token = _login(client)
    headers = _auth(token)
    admin_id = _list_users(client, token)[0]["id"]
    alice = _create_user(client, token, "alice")

    r = client.post(
        "/api/users/batch-disable",
        json={"ids": [alice["id"], admin_id, 999999]},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] == 1
    reasons = {s["id"]: s["reason"] for s in body["skipped"]}
    assert reasons == {admin_id: "self_lock", 999999: "not_found"}

    active = _active_map(client, token)
    assert active["alice"] is False
    assert active["admin"] is True  # 防自锁：自己未被禁用


def test_batch_disable_self_only_refused(client):
    token = _login(client)
    headers = _auth(token)
    admin_id = _list_users(client, token)[0]["id"]

    r = client.post("/api/users/batch-disable", json={"ids": [admin_id]}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "skipped": [{"id": admin_id, "reason": "self_lock"}]}
    assert _active_map(client, token)["admin"] is True


def test_batch_endpoints_forbidden_for_non_admin(client):
    token = _login(client)
    _create_user(client, token, "alice")
    alice_token = _login(client, "alice", "pass123456")

    r = client.post("/api/users/batch-disable", json={"ids": [1]}, headers=_auth(alice_token))
    assert r.status_code == 403
    r = client.post("/api/users/batch-enable", json={"ids": [1]}, headers=_auth(alice_token))
    assert r.status_code == 403


# ---------- 审计日志 ----------

def test_batch_audit_logs_written(client):
    token = _login(client)
    headers = _auth(token)
    alice = _create_user(client, token, "alice")
    bob = _create_user(client, token, "bob")

    client.post("/api/users/batch-disable", json={"ids": [alice["id"], bob["id"]]}, headers=headers)
    client.post("/api/users/batch-enable", json={"ids": [bob["id"]]}, headers=headers)

    disables = _audit_rows(client, token, "batch_disable")
    enables = _audit_rows(client, token, "batch_enable")
    assert len(disables) == 1
    assert len(enables) == 1
    assert set(disables[0]["detail"]["ids"]) == {alice["id"], bob["id"]}
    assert disables[0]["detail"]["count"] == 2
    assert set(enables[0]["detail"]["ids"]) == {bob["id"]}
    assert enables[0]["detail"]["count"] == 1


# ---------- 边界：空 ids / 去重 / 未登录 ----------

def test_batch_empty_ids_and_dedupe(client):
    token = _login(client)
    headers = _auth(token)
    alice = _create_user(client, token, "alice")

    r = client.post("/api/users/batch-disable", json={"ids": []}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "skipped": []}

    r = client.post("/api/users/batch-disable", json={"ids": [alice["id"], alice["id"]]}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1, "skipped": []}


def test_batch_requires_auth(client):
    r = client.post("/api/users/batch-disable", json={"ids": [1]})
    assert r.status_code == 401
    r = client.post("/api/users/batch-enable", json={"ids": [1]})
    assert r.status_code == 401


def test_batch_bad_body(client):
    token = _login(client)
    r = client.post("/api/users/batch-disable", json={"ids": "not-a-list"}, headers=_auth(token))
    assert r.status_code == 422
