"""Run30-D 用户「最后登录 IP」集成测试：登录打点 / 列表输出 / 存量库补列迁移。

覆盖：
- 登录成功后 user.last_login_ip 非空（直查库 + /api/users 列表均可见，UserOut 透出）；
- 两次登录不同来源 IP 时 last_login_ip 更新为最近一次；
- 登录失败（错密码）不更新 last_login_ip（失败来源由 audit 记录）；
- 新创建用户 last_login_ip 为 NULL（从未登录）；
- 旧库（无 last_login_ip 列）init_db 补列迁移不炸，升级后登录 + 用户列表正常。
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


def _login(client, username: str, password: str, xff: str | None = None) -> str:
    headers = {"X-Forwarded-For": xff} if xff else None
    r = client.post("/api/auth/login", json={"username": username, "password": password}, headers=headers)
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


# ---------- 登录打点 ----------

def test_login_success_sets_last_login_ip(client):
    """登录成功后：库里 last_login_ip 非空，且 /api/users 列表透出（UserOut）。"""
    token = _admin_token(client)
    r = client.get("/api/users", headers=_auth(token))
    assert r.status_code == 200, r.text
    users = r.json()
    admin = next(u for u in users if u["username"] == "admin")
    # TestClient 默认来源 host；直连时 client_ip 取 request.client.host（非空）
    assert admin["last_login_ip"]

    # 直查库确认落库
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.last_login_ip


def test_login_updates_last_login_ip_on_second_login(client):
    """两次登录不同来源 IP：last_login_ip 更新为最近一次（X-Forwarded-For 模拟反代场景）。"""
    _login(client, "admin", "admin123", xff="203.0.113.7")
    token = _login(client, "admin", "admin123", xff="198.51.100.9")

    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.last_login_ip == "198.51.100.9"

    users = client.get("/api/users", headers=_auth(token)).json()
    admin = next(u for u in users if u["username"] == "admin")
    assert admin["last_login_ip"] == "198.51.100.9"


def test_new_user_last_login_ip_null(client):
    """新创建用户从未登录：列表输出 last_login_ip 为 null（前端显示「—」）。"""
    token = _admin_token(client)
    created = _create_user(client, token, "alice")
    assert created["last_login_ip"] is None

    users = client.get("/api/users", headers=_auth(token)).json()
    alice = next(u for u in users if u["username"] == "alice")
    assert alice["last_login_ip"] is None


def test_login_failure_does_not_touch_last_login_ip(client):
    """登录失败（错密码）不更新 last_login_ip：仍是成功登录时记录的 IP。"""
    token = _login(client, "admin", "admin123", xff="203.0.113.7")
    r = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "wrong"},
        headers={"X-Forwarded-For": "198.51.100.9"},
    )
    assert r.status_code == 401

    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.last_login_ip == "203.0.113.7"  # 仍是成功登录时记录的 IP，未被失败请求覆盖

    users = client.get("/api/users", headers=_auth(token)).json()
    admin = next(u for u in users if u["username"] == "admin")
    assert admin["last_login_ip"] == "203.0.113.7"


# ---------- 存量库补列迁移 ----------

def test_legacy_db_migration_adds_last_login_ip(tmp_path, monkeypatch):
    """旧库（users 无 last_login_ip 列）→ init_db 补列，升级后登录 + 列表不报错。"""
    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username VARCHAR(64),
            password_hash VARCHAR(256),
            nickname VARCHAR(64),
            email VARCHAR(128),
            is_admin BOOLEAN,
            is_active BOOLEAN,
            created_at DATETIME
        );
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()  # 应 ALTER TABLE users ADD COLUMN last_login_ip

    # 列已补上
    with sqlite3.connect(meta_db) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    assert "last_login_ip" in cols

    # 升级后登录成功 → IP 打点写入；用户列表正常返回
    from app.main import app

    tc = TestClient(app)
    token = _login(tc, "admin", "admin123", xff="203.0.113.7")
    r = tc.get("/api/users", headers=_auth(token))
    assert r.status_code == 200, r.text
    admin = next(u for u in r.json() if u["username"] == "admin")
    assert admin["last_login_ip"] == "203.0.113.7"
