"""O4 强制改密集成测试：must_change_password 标志全流程。

覆盖：
- 新建默认库：init_db 创建的默认管理员 must_change_password=True；
- 登录响应携带该字段（默认管理员 True / 管理员新建用户 False）；
- POST /api/me/password 改密成功后标志清零（重新登录返回 False）；
- 管理员重置他人密码【不】清标志（被重置者下次登录仍需改密）；
- 存量库（无该列）迁移后补列、存量用户默认 False（不强制老部署）；
- 边界：被禁用用户登录仍 403，行为不受标志影响。
"""
from __future__ import annotations

import sqlite3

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


def _login(client, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(client, token: str, username: str, password: str = "pass123456") -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 新建默认库：默认管理员强制改密 ----------

def test_new_db_default_admin_flag_true(client):
    """首启创建的默认管理员 must_change_password=True（默认口令必须首登改密）。"""
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        admin = db.query(User).filter(User.username == "admin").first()
        assert admin is not None
        assert admin.must_change_password is True


def test_login_response_carries_flag(client):
    """登录响应携带 must_change_password：默认管理员 True，管理员新建用户 False。"""
    body = _login(client, "admin", "admin123")
    assert body["must_change_password"] is True

    admin_token = body["access_token"]
    _create_user(client, admin_token, "alice")
    body2 = _login(client, "alice", "pass123456")
    assert body2["must_change_password"] is False


def test_change_password_clears_flag(client):
    """POST /api/me/password 改密成功后标志清零（无论改的是不是默认密码）。"""
    body = _login(client, "admin", "admin123")
    token = body["access_token"]
    assert body["must_change_password"] is True

    r = client.post(
        "/api/me/password",
        json={"old_password": "admin123", "new_password": "newpass123"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text

    body2 = _login(client, "admin", "newpass123")
    assert body2["must_change_password"] is False

    # 改密失败（旧密码错）不清标志
    r_bad = client.post(
        "/api/me/password",
        json={"old_password": "wrong", "new_password": "another123"},
        headers=_auth(token),
    )
    assert r_bad.status_code == 400
    body3 = _login(client, "admin", "newpass123")
    assert body3["must_change_password"] is False


def test_admin_reset_password_keeps_flag(client):
    """管理员重置他人密码不清标志：被重置者下次登录仍需改密。"""
    admin_token = _login(client, "admin", "admin123")["access_token"]
    bob = _create_user(client, admin_token, "bob")

    # 借道改密接口把 bob 的标志置位（模拟 bob 也是默认口令创建后未改密的场景）
    bob_token = _login(client, "bob", "pass123456")["access_token"]
    r = client.post(
        "/api/me/password",
        json={"old_password": "pass123456", "new_password": "bobpass123"},
        headers=_auth(bob_token),
    )
    assert r.status_code == 200
    # 上面改密会清零，再人为置位以模拟「管理员重置前标志仍为 True」的状态
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        row = db.query(User).filter(User.username == "bob").first()
        row.must_change_password = True
        db.commit()

    # 管理员重置 bob 密码 → 标志保持 True
    r = client.patch(
        "/api/users/" + str(bob["id"]),
        json={"password": "reset123456"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    body = _login(client, "bob", "reset123456")
    assert body["must_change_password"] is True


def test_legacy_db_migration_default_false(tmp_path, monkeypatch):
    """存量库（users 无 must_change_password 列）迁移后补列，存量用户默认 False。"""
    meta_db = tmp_path / "legacy.db"
    from app.security import hash_password

    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
            nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
            created_at DATETIME
        );
        """
    )
    conn.execute(
        "INSERT INTO users (username, password_hash, is_admin, is_active) VALUES (?, ?, 1, 1)",
        ("admin", hash_password("admin123")),
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()  # 触发 _migrate_columns 补列

    # 列已补上且存量用户默认 False
    conn = sqlite3.connect(meta_db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert "must_change_password" in cols
    row = conn.execute("SELECT must_change_password FROM users WHERE username='admin'").fetchone()
    assert row[0] == 0
    conn.close()

    from app.main import app

    client = TestClient(app)
    body = _login(client, "admin", "admin123")
    assert body["must_change_password"] is False  # 存量部署不强制


def test_disabled_user_behavior_unchanged(client):
    """边界：禁用用户登录仍 403，标志不影响禁用语义。"""
    admin_token = _login(client, "admin", "admin123")["access_token"]
    user = _create_user(client, admin_token, "carol")

    r = client.patch(
        "/api/users/" + str(user["id"]),
        json={"is_active": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    r_login = client.post("/api/auth/login", json={"username": "carol", "password": "pass123456"})
    assert r_login.status_code == 403
