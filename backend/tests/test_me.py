"""S1 设置页集成测试：修改个人资料 / 修改密码。

覆盖：
- PATCH /api/me：昵称/邮箱更新、空串清除、邮箱冲突 409、格式 422、未登录 401；
- POST /api/me/password：旧密码错 400、新密码过短 422、成功后旧密失效新密生效、
  现有 token 不失效（不强制登出）。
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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_user(client, token: str, username: str, password: str = "pass123456") -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------- PATCH /api/me：个人资料 ----------

def test_update_profile_nickname_email(client):
    token = _admin_token(client)
    r = client.patch(
        "/api/me",
        json={"nickname": "  数帆管理员  ", "email": "admin@datasail.local"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["nickname"] == "数帆管理员"
    assert body["email"] == "admin@datasail.local"

    # GET /me 立即反映
    r2 = client.get("/api/auth/me", headers=_auth(token))
    assert r2.status_code == 200
    assert r2.json()["nickname"] == "数帆管理员"
    assert r2.json()["email"] == "admin@datasail.local"


def test_update_profile_partial_keeps_other_fields(client):
    token = _admin_token(client)
    client.patch("/api/me", json={"nickname": "小帆", "email": "a@b.com"}, headers=_auth(token))
    r = client.patch("/api/me", json={"nickname": "新昵称"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["nickname"] == "新昵称"
    assert body["email"] == "a@b.com"  # 未提交字段保持不变


def test_update_profile_empty_string_clears(client):
    token = _admin_token(client)
    client.patch("/api/me", json={"nickname": "小帆", "email": "a@b.com"}, headers=_auth(token))
    r = client.patch("/api/me", json={"nickname": "  ", "email": ""}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["nickname"] is None
    assert body["email"] is None


def test_update_profile_email_conflict_409(client):
    token = _admin_token(client)
    _create_user(client, token, "alice")  # 普通用户 alice
    # 先给 alice 占一个邮箱，再让 admin 抢 → 409
    r_alice = client.patch(
        "/api/me",
        json={"email": "shared@datasail.local"},
        headers=_auth(_login(client, "alice", "pass123456")),
    )
    assert r_alice.status_code == 200, r_alice.text

    r = client.patch("/api/me", json={"email": "shared@datasail.local"}, headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "邮箱" in r.json()["detail"]

    # 改成自己的邮箱（不与其他用户冲突）→ 成功
    r2 = client.patch("/api/me", json={"email": "shared@datasail.local"}, headers=_auth(_login(client, "alice", "pass123456")))
    assert r2.status_code == 200, r2.text


def test_update_profile_invalid_email_422(client):
    token = _admin_token(client)
    for bad in ("not-an-email", "a@b", "a@b@c.com"):
        r = client.patch("/api/me", json={"email": bad}, headers=_auth(token))
        assert r.status_code == 422, (bad, r.text)


def test_update_profile_requires_auth(client):
    r = client.patch("/api/me", json={"nickname": "x"})
    assert r.status_code == 401


def test_update_profile_too_long_422(client):
    token = _admin_token(client)
    r = client.patch("/api/me", json={"nickname": "长" * 100}, headers=_auth(token))
    assert r.status_code == 422


# ---------- POST /api/me/password：修改密码 ----------

def test_change_password_old_wrong_400(client):
    token = _admin_token(client)
    r = client.post(
        "/api/me/password",
        json={"old_password": "wrong-old", "new_password": "newpass123"},
        headers=_auth(token),
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "旧密码不正确"


def test_change_password_too_short_422(client):
    token = _admin_token(client)
    r = client.post(
        "/api/me/password",
        json={"old_password": "admin123", "new_password": "12345"},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text


def test_change_password_old_invalid_new_valid(client):
    token = _admin_token(client)
    r = client.post(
        "/api/me/password",
        json={"old_password": "admin123", "new_password": "newpass123"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True}

    # 旧密码失效
    r_old = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r_old.status_code == 401
    # 新密码生效
    r_new = client.post("/api/auth/login", json={"username": "admin", "password": "newpass123"})
    assert r_new.status_code == 200


def test_change_password_token_stays_valid(client):
    """成功后不强制登出：旧 token 继续可用。"""
    token = _admin_token(client)
    r = client.post(
        "/api/me/password",
        json={"old_password": "admin123", "new_password": "newpass123"},
        headers=_auth(token),
    )
    assert r.status_code == 200

    r_me = client.get("/api/auth/me", headers=_auth(token))
    assert r_me.status_code == 200
    assert r_me.json()["username"] == "admin"


def test_change_password_requires_auth(client):
    r = client.post("/api/me/password", json={"old_password": "x", "new_password": "newpass123"})
    assert r.status_code == 401


def test_change_password_success_writes_audit(client):
    """改密成功落 change_password 审计：resource=user、resource_id=user.id、detail 含 username。"""
    from app.db import SessionLocal
    from app.models import AuditLog

    token = _admin_token(client)
    r = client.post(
        "/api/me/password",
        json={"old_password": "admin123", "new_password": "newpass123"},
        headers=_auth(token),
    )
    assert r.status_code == 200

    with SessionLocal() as db:
        rows = db.query(AuditLog).filter(AuditLog.action == "change_password").all()
    assert len(rows) == 1
    row = rows[0]
    assert row.resource_type == "user"
    assert row.resource_id is not None  # user.id
    assert row.user_id is not None
    assert row.detail.get("username") == "admin"
    assert row.ip  # 来源 IP 留痕
    # 敏感值不落库（旧/新密码原文均不得出现；action/reason 含 "password" 字样属正常）
    assert "admin123" not in str(row.detail)
    assert "newpass123" not in str(row.detail)


def test_change_password_old_wrong_writes_audit(client):
    """旧密码错误落 change_password_failed 审计：detail 含 username 与失败原因（与 login_failed 先例一致）。"""
    from app.db import SessionLocal
    from app.models import AuditLog

    token = _admin_token(client)
    r = client.post(
        "/api/me/password",
        json={"old_password": "wrong-old", "new_password": "newpass123"},
        headers=_auth(token),
    )
    assert r.status_code == 400

    with SessionLocal() as db:
        row = db.query(AuditLog).filter(AuditLog.action == "change_password_failed").first()
    assert row is not None
    assert row.resource_type == "user"
    assert row.resource_id is not None
    assert row.detail.get("username") == "admin"
    assert row.detail.get("reason") == "wrong_old_password"
    assert row.ip
    # 敏感值不落库（旧/新密码原文均不得出现；reason "wrong_old_password" 中的 password 是原因词而非密码）
    assert "wrong-old" not in str(row.detail)
    assert "newpass123" not in str(row.detail)
