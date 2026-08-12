"""Run48-C 改密/管理员重置后强制失效其他会话（旧 JWT 安全闭环）集成测试。

覆盖验收点：
- 本人改密（POST /api/me/password）成功后：其他设备会话 token 立即 401
  （sid 查行失败），当前会话 token 仍 200（保留当前会话行，改密不掉线）；
- 改密后旧密码登录 401 / 新密码登录 200，重新登录的新 token 正常，
  「我的活跃会话」只剩当前会话一行；
- 审计：change_password detail 带 revoked_sessions 计数（多会话=其他行数、
  单会话=0）；旧密码错误不产生任何撤销副作用；
- 管理员重置密码（PATCH /api/users/{id} password）后：目标用户全部会话
  token 401（token_version+1 与 revoke-sessions 同语义），新密码登录 200，
  审计 detail 带 revoked_sessions 计数；重置不清 must_change_password（O4）；
- 管理员重置自己密码：自己的旧 token 同样立即失效（自清场景），
  重新登录恢复；
- 无 sid 旧格式 token 兼容：本人改密后仍可用（不查会话表）；管理员重置后
  因 tv 不一致同样 401（全失效兜底语义）。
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


def _login(client, username: str = "admin", password: str = "admin123") -> dict:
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


def _change_password(client, token: str, old: str, new: str):
    return client.post(
        "/api/me/password",
        json={"old_password": old, "new_password": new},
        headers=_auth(token),
    )


def _audit_rows(client, token: str, action: str, resource: str = "user") -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource={resource}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 本人改密：其他会话 401 / 当前会话保留 ----------

def test_change_password_revokes_other_sessions_keeps_current(client):
    """改密后：其他设备 token 401（sid 查行失败），当前请求的 token 仍 200。"""
    admin_token = _login(client)["access_token"]
    alice = _create_user(client, admin_token, "alice")
    token1 = _login(client, "alice", "pass123456")["access_token"]
    token2 = _login(client, "alice", "pass123456")["access_token"]  # 第二台设备

    # 改密前两个 token 都可用
    assert client.get("/api/auth/me", headers=_auth(token1)).status_code == 200
    assert client.get("/api/auth/me", headers=_auth(token2)).status_code == 200

    r = _change_password(client, token1, "pass123456", "newpass123")
    assert r.status_code == 200, r.text

    # 其他设备 token 立即 401（会话行已删）
    r2 = client.get("/api/auth/me", headers=_auth(token2))
    assert r2.status_code == 401, r2.text
    assert "会话" in r2.json()["detail"]

    # 当前设备 token 仍可用（保留当前会话行，改密不掉线）
    r1 = client.get("/api/auth/me", headers=_auth(token1))
    assert r1.status_code == 200, r1.text
    assert r1.json()["username"] == "alice"


def test_change_password_relogin_and_single_session_left(client):
    """改密后旧密码 401 / 新密码登录 200；活跃会话只剩当前一行。"""
    admin_token = _login(client)["access_token"]
    _create_user(client, admin_token, "alice")
    token1 = _login(client, "alice", "pass123456")["access_token"]
    token2 = _login(client, "alice", "pass123456")["access_token"]

    r = _change_password(client, token1, "pass123456", "newpass123")
    assert r.status_code == 200, r.text

    # 旧密码登录失败、新密码登录成功
    assert client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"}).status_code == 401
    body = _login(client, "alice", "newpass123")
    assert body["access_token"]

    # 新登录 token 正常（tv/sid 均匹配）
    new_tok = body["access_token"]
    assert client.get("/api/auth/me", headers=_auth(new_tok)).status_code == 200

    # 会话行：改密删掉了其它设备行（token2 的会话消失），当前会话行保留 +
    # 新登录各占一行 → 共 2 行；旧「其它设备」会话已不存在
    rows = client.get("/api/auth/sessions", headers=_auth(new_tok)).json()
    assert len(rows) == 2, rows
    assert rows[0]["current"] is True
    old_other_ids = {1}  # token2 的会话行 id（首个创建的会话）
    assert not any(r["id"] in old_other_ids for r in rows), rows


def test_change_password_audit_revoked_sessions_count(client):
    """审计：change_password detail 带 revoked_sessions 计数（多会话=其它行数）。"""
    admin_token = _login(client)["access_token"]
    alice = _create_user(client, admin_token, "alice")
    token1 = _login(client, "alice", "pass123456")["access_token"]
    _login(client, "alice", "pass123456")  # 第二台设备

    r = _change_password(client, token1, "pass123456", "newpass123")
    assert r.status_code == 200, r.text

    rows = _audit_rows(client, admin_token, "change_password")
    assert len(rows) == 1
    assert rows[0]["detail"]["username"] == "alice"
    assert rows[0]["detail"]["revoked_sessions"] == 1  # 只删了另一台设备
    assert rows[0]["resource_id"] == alice["id"]


def test_change_password_single_session_revokes_zero_and_failure_noop(client):
    """边界：单会话改密 revoked_sessions=0；旧密码错误不撤销任何会话。"""
    admin_token = _login(client)["access_token"]
    alice = _create_user(client, admin_token, "alice")
    token1 = _login(client, "alice", "pass123456")["access_token"]

    # 旧密码错误：400 且不撤销（会话行仍在，token 继续可用）
    r_bad = _change_password(client, token1, "wrong-old", "newpass123")
    assert r_bad.status_code == 400
    assert client.get("/api/auth/me", headers=_auth(token1)).status_code == 200

    # 单会话改密：只保留当前行，撤销计数为 0
    r = _change_password(client, token1, "pass123456", "newpass123")
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=_auth(token1)).status_code == 200

    rows = _audit_rows(client, admin_token, "change_password")
    assert len(rows) == 1
    assert rows[0]["detail"]["revoked_sessions"] == 0


# ---------- 管理员重置密码：全部会话失效 ----------

def test_admin_reset_password_revokes_all_sessions(client):
    """管理员重置后目标用户全部会话 token 401（tv+1 同 revoke-sessions 语义）。"""
    admin_token = _login(client)["access_token"]
    alice = _create_user(client, admin_token, "alice")
    token1 = _login(client, "alice", "pass123456")["access_token"]
    token2 = _login(client, "alice", "pass123456")["access_token"]

    # 人为置位 must_change_password=True（模拟 alice 处于 O4 待改密状态，
    # 验证管理员重置【不】清该标志）
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        row = db.query(User).filter(User.username == "alice").first()
        row.must_change_password = True
        db.commit()

    r = client.patch(
        f"/api/users/{alice['id']}",
        json={"password": "reset123456"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    # 全部旧 token 立即 401（tv 与 DB 版本不一致，未过期也失效）
    for tok in (token1, token2):
        r = client.get("/api/auth/me", headers=_auth(tok))
        assert r.status_code == 401, r.text
        assert "强制下线" in r.json()["detail"]

    # 新密码登录成功；O4：重置不清 must_change_password 标志
    body = _login(client, "alice", "reset123456")
    assert body["must_change_password"] is True
    assert client.get("/api/auth/me", headers=_auth(body["access_token"])).status_code == 200

    # 审计：update/user detail 带 changed=[password] 与 revoked_sessions=2
    rows = _audit_rows(client, admin_token, "update")
    hit = next(r for r in rows if r["resource_id"] == alice["id"] and "password" in r["detail"].get("changed", []))
    assert hit["detail"]["revoked_sessions"] == 2, hit["detail"]


def test_admin_reset_self_kicks_own_session(client):
    """管理员重置自己密码：自己的旧 token 也立即失效（自清场景），重新登录恢复。"""
    admin_token = _login(client)["access_token"]
    admin_id = client.get("/api/auth/me", headers=_auth(admin_token)).json()["id"]

    r = client.patch(
        f"/api/users/{admin_id}",
        json={"password": "admin456789"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    # 自己的旧 token 立即失效
    r = client.get("/api/auth/me", headers=_auth(admin_token))
    assert r.status_code == 401, r.text

    # 新密码重新登录恢复
    body = _login(client, "admin", "admin456789")
    assert client.get("/api/auth/me", headers=_auth(body["access_token"])).status_code == 200


# ---------- 无 sid 旧格式 token 兼容 ----------

def _legacy_token(user_id: int, username: str = "alice") -> str:
    """手工签发无 tv/sid claim 的旧格式 JWT（模拟升级前签发的存量 token）。"""
    from app.security import get_jwt_secret

    return jwt.encode(
        {"sub": str(user_id), "username": username, "admin": False},
        get_jwt_secret(),
        algorithm="HS256",
    )


def test_legacy_token_after_change_password_and_admin_reset(client):
    """无 sid 旧 token：本人改密后仍可用（不查会话表兼容）；管理员重置后 tv 不一致 401。"""
    admin_token = _login(client)["access_token"]
    alice = _create_user(client, admin_token, "alice")
    legacy = _legacy_token(alice["id"])
    assert client.get("/api/auth/me", headers=_auth(legacy)).status_code == 200

    # 本人改密（用带 sid 的正式 token 调）：删其它会话行，但无 sid 旧 token 不查表 → 仍可用
    cur = _login(client, "alice", "pass123456")["access_token"]
    r = _change_password(client, cur, "pass123456", "newpass123")
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=_auth(legacy)).status_code == 200

    # 管理员重置：tv+1 → 无 sid 旧 token 的 tv=0 与 DB 不一致 → 401（全失效兜底）
    client.patch(
        f"/api/users/{alice['id']}",
        json={"password": "reset123456"},
        headers=_auth(admin_token),
    )
    r = client.get("/api/auth/me", headers=_auth(legacy))
    assert r.status_code == 401, r.text
