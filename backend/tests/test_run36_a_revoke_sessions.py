"""Run36-A 管理员强制下线与会话管理：POST /api/users/{id}/revoke-sessions 集成测试。

覆盖验收点：
- 管理员踢人后：被踢用户旧 token 立即 401（未过期也失效），重新登录的新 token 正常；
- 越权：非管理员调用 403、未登录 401、目标用户不存在 404；
- 审计落库：action=user_revoke_sessions，detail 带用户名与递增后 token_version；
- 站内通知：被踢用户收到 kind=system「账号会话已失效」；
- 持久化：token_version 递增落库（重启后仍生效语义）；连续两次踢人版本号 1→2；
- 自踢：管理员踢自己 → 自己的旧 token 也失效（token 泄露自清场景）；
- 旧格式 token（无 tv claim）：未撤销过正常通过，被踢后同样 401；
- 开放端口：被踢用户 JWT 调 /api/open 也 401（resolve_open_caller 同口径）；
- 幂等/边界：重复踢人 token_version 持续递增，踢禁用用户同样有效。
"""
from __future__ import annotations

import jwt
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


def _revoke(client, token: str, user_id: int):
    return client.post(f"/api/users/{user_id}/revoke-sessions", headers=_auth(token))


def _db_user(db_module, user_id: int):
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.get(User, user_id)
        return {"token_version": u.token_version, "username": u.username}


def _audit_rows(client, token: str, action: str) -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource=user", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 核心：踢人后旧 token 401、新登录正常 ----------

def test_old_token_401_after_revoke_and_new_login_ok(client):
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    alice_token = _login(client, "alice", "pass123456")

    # 踢前旧 token 正常
    r = client.get("/api/auth/me", headers=_auth(alice_token))
    assert r.status_code == 200, r.text

    r = _revoke(client, admin_token, alice["id"])
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "token_version": 1}

    # 旧 token 立即 401（未过期也失效）
    r = client.get("/api/auth/me", headers=_auth(alice_token))
    assert r.status_code == 401, r.text
    assert "强制下线" in r.json()["detail"]

    # 重新登录的新 token 正常
    alice_token2 = _login(client, "alice", "pass123456")
    r = client.get("/api/auth/me", headers=_auth(alice_token2))
    assert r.status_code == 200, r.text


def test_revoke_does_not_touch_admin_token(client):
    """踢普通用户不影响管理员自己的会话。"""
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    alice_token = _login(client, "alice", "pass123456")
    _revoke(client, admin_token, alice["id"])

    r = client.get("/api/users", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=_auth(alice_token)).status_code == 401


# ---------- 越权 / 边界 ----------

def test_non_admin_forbidden(client):
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    alice_token = _login(client, "alice", "pass123456")

    r = client.post(
        f"/api/users/{alice['id']}/revoke-sessions", headers=_auth(alice_token)
    )
    assert r.status_code == 403

    # 越权调用不产生副作用：token 仍有效
    assert client.get("/api/auth/me", headers=_auth(alice_token)).status_code == 200


def test_requires_auth_and_404(client):
    admin_token = _login(client)
    assert client.post("/api/users/1/revoke-sessions").status_code == 401
    r = client.post("/api/users/999999/revoke-sessions", headers=_auth(admin_token))
    assert r.status_code == 404


# ---------- 审计与通知 ----------

def test_audit_and_notification_written(client):
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    _revoke(client, admin_token, alice["id"])

    rows = _audit_rows(client, admin_token, "user_revoke_sessions")
    assert len(rows) == 1
    assert rows[0]["detail"]["username"] == "alice"
    assert rows[0]["detail"]["token_version"] == 1
    assert rows[0]["resource_id"] == alice["id"]

    # 被踢用户重新登录后可见 kind=system 通知
    alice_token = _login(client, "alice", "pass123456")
    r = client.get("/api/notifications", headers=_auth(alice_token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert any(
        n["kind"] == "system" and n["title"] == "账号会话已失效" for n in items
    ), f"缺 system 通知：{items}"

    # kind 筛选白名单放行 system
    r = client.get("/api/notifications?kind=system", headers=_auth(alice_token))
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 1


def test_token_version_persists_and_increments(client):
    from app import db as db_module

    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")

    assert _db_user(db_module, alice["id"])["token_version"] == 0
    _revoke(client, admin_token, alice["id"])
    assert _db_user(db_module, alice["id"])["token_version"] == 1
    _revoke(client, admin_token, alice["id"])
    assert _db_user(db_module, alice["id"])["token_version"] == 2

    # 新登录 token 携带最新版本，仍可用
    alice_token = _login(client, "alice", "pass123456")
    assert client.get("/api/auth/me", headers=_auth(alice_token)).status_code == 200


def test_self_revoke_kicks_own_token(client):
    """管理员踢自己：允许（token 泄露自清场景），自己的旧 token 也立即失效。"""
    admin_token = _login(client)
    admin_id = client.get("/api/auth/me", headers=_auth(admin_token)).json()["id"]

    r = _revoke(client, admin_token, admin_id)
    assert r.status_code == 200, r.text
    assert r.json()["token_version"] == 1

    # 自己的旧 token 立即失效；重新登录恢复
    assert client.get("/api/auth/me", headers=_auth(admin_token)).status_code == 401
    new_token = _login(client)
    assert client.get("/api/auth/me", headers=_auth(new_token)).status_code == 200


def test_revoke_disabled_user_also_kicks(client):
    """对已禁用用户踢人同样递增版本（防其残留 token 恢复后仍有效）。"""
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    alice_token = _login(client, "alice", "pass123456")
    client.patch(
        f"/api/users/{alice['id']}",
        json={"is_active": False},
        headers=_auth(admin_token),
    )

    r = _revoke(client, admin_token, alice["id"])
    assert r.status_code == 200, r.text
    assert r.json()["token_version"] == 1
    # 禁用 + 撤销双保险：旧 token 401
    assert client.get("/api/auth/me", headers=_auth(alice_token)).status_code == 401


# ---------- 旧格式 token 兼容（无 tv claim） ----------

def _legacy_token(user_id: int) -> str:
    """手工签发无 tv claim 的旧格式 JWT（模拟升级前签发的存量 token）。"""
    from app.security import get_jwt_secret

    return jwt.encode(
        {"sub": str(user_id), "username": "alice", "admin": False},
        get_jwt_secret(),
        algorithm="HS256",
    )


def test_legacy_token_without_tv(client):
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    legacy = _legacy_token(alice["id"])

    # 未撤销过（版本 0）：旧格式 token 照常通过
    r = client.get("/api/auth/me", headers=_auth(legacy))
    assert r.status_code == 200, r.text

    # 被踢后（版本 1）：旧格式 token 的 tv=0 与 DB 不一致 → 401
    _revoke(client, admin_token, alice["id"])
    r = client.get("/api/auth/me", headers=_auth(legacy))
    assert r.status_code == 401, r.text


# ---------- 开放端口同口径 ----------

def test_revoked_jwt_rejected_on_open_endpoint(client):
    """被踢用户的 JWT 调开放端口（/api/open）同样 401（resolve_open_caller 同口径）。"""
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice")
    alice_token = _login(client, "alice", "pass123456")

    r = client.post(
        "/api/open/1/v1",
        json={},
        headers={**_auth(alice_token), "X-API-Key": ""},
    )
    # 流程不存在时鉴权先行：未撤销前为 401（API Key 无效或登录已过期）或 404（若先查流程）
    assert r.status_code in (401, 404), r.text

    _revoke(client, admin_token, alice["id"])
    r = client.post(
        "/api/open/1/v1",
        json={},
        headers={**_auth(alice_token), "X-API-Key": ""},
    )
    # 撤销后必须 401（版本校验拒绝），不能再落到 404
    assert r.status_code == 401, r.text
