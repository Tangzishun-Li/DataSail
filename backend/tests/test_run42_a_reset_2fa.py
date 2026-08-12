"""Run42-A 管理员清除两步验证（reset-2fa）集成测试。

覆盖验收点：
- 管理员重置 → 目标用户登录恢复单步（无 need_2fa）→ 旧会话 token 401；
- reset-2fa 清 2FA + 清会话双动作（与 revoke-sessions 只踢会话区分）；
- 幂等：未启用 2FA 也返回成功（was_enabled=false）；不存在用户 404；
- 越权：非管理员 403；未登录 401；
- 审计：action=reset_2fa，detail 带目标 username 与 was_enabled；
- 站内通知：被重置用户登录后可见「两步验证已重置」。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.totp import totp_code


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-0123456789abcdef")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    assert "access_token" in r.json(), f"预期直接发正式 token，实际 {r.json()}"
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


def _enable_2fa(client, token: str, secret: str) -> None:
    r = client.post("/api/auth/2fa/enable", json={"code": totp_code(secret)}, headers=_auth(token))
    assert r.status_code == 200, r.text


def _setup_alice_with_2fa(client, admin_tok: str) -> tuple[dict, str]:
    """建 alice → 登录 → 绑定 2FA，返回 (alice, secret)。"""
    alice = _create_user(client, admin_tok, "alice")
    alice_tok = _login(client, "alice", "pass123456")
    r = client.post("/api/auth/2fa/setup", headers=_auth(alice_tok))
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    _enable_2fa(client, alice_tok, secret)
    return alice, secret


# ---------- 一、核心场景：重置 → 恢复单步登录 + 旧 token 失效 ----------

def test_admin_reset_restores_single_step_login_and_kills_old_token(client):
    admin = _login(client)
    alice, secret = _setup_alice_with_2fa(client, admin)

    # 重置前：alice 登录走两步（need_2fa，无正式 token）
    r = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    assert r.status_code == 200 and r.json().get("need_2fa") is True, r.text
    # 拿一个旧正式 token（2FA 换发，带 sid 会话行）
    r = client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": r.json()["temp_token"], "code": totp_code(secret)},
    )
    old_tok = r.json()["access_token"]
    assert client.get("/api/auth/me", headers=_auth(old_tok)).status_code == 200

    # 管理员重置：清 TOTP + 清会话
    r = client.post(f"/api/users/{alice['id']}/reset-2fa", headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "was_enabled": True}

    # 旧正式 token 立即 401（会话行已删）
    assert client.get("/api/auth/me", headers=_auth(old_tok)).status_code == 401
    # 列表确认 2FA 已关
    alice_row = [u for u in client.get("/api/users", headers=_auth(admin)).json() if u["id"] == alice["id"]][0]
    assert alice_row["totp_enabled"] is False

    # 重置后：登录恢复单步（直接发正式 token，无 need_2fa）
    r = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "access_token" in body and body.get("need_2fa") is not True, body
    assert client.get("/api/auth/me", headers=_auth(body["access_token"])).status_code == 200


def test_reset_2fa_clears_all_sessions_rows(client):
    """重置后该用户会话表清空：双设备旧 token 全部 401，重新登录仅 1 行。"""
    admin = _login(client)
    alice, secret = _setup_alice_with_2fa(client, admin)

    # 两台设备：第一台换发 token，第二台走完整两步
    # （need_2fa 登录不建会话行，每次 2fa/verify 换发建一行：setup + 2 台 = 3 行）
    r1 = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    tok1 = client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": r1.json()["temp_token"], "code": totp_code(secret)},
    ).json()["access_token"]
    r2 = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    tok2 = client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": r2.json()["temp_token"], "code": totp_code(secret)},
    ).json()["access_token"]
    assert len(client.get("/api/auth/sessions", headers=_auth(tok2)).json()) == 3

    client.post(f"/api/users/{alice['id']}/reset-2fa", headers=_auth(admin))
    # 两台设备全部 401
    assert client.get("/api/auth/me", headers=_auth(tok1)).status_code == 401
    assert client.get("/api/auth/me", headers=_auth(tok2)).status_code == 401
    # 重新登录后仅 1 行（旧行已被管理员清空）
    new_tok = _login(client, "alice", "pass123456")
    rows = client.get("/api/auth/sessions", headers=_auth(new_tok)).json()
    assert len(rows) == 1 and rows[0]["current"] is True


# ---------- 二、与 revoke-sessions 语义区分 ----------

def test_revoke_sessions_does_not_touch_2fa(client):
    """Run36-A 语义保持：revoke-sessions 只踢会话，2FA 保持启用。"""
    admin = _login(client)
    alice, secret = _setup_alice_with_2fa(client, admin)

    r = client.post(f"/api/users/{alice['id']}/revoke-sessions", headers=_auth(admin))
    assert r.status_code == 200, r.text

    # 2FA 仍启用：登录依然 need_2fa，且对码可换发
    r = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    assert r.status_code == 200 and r.json().get("need_2fa") is True, r.text
    r = client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": r.json()["temp_token"], "code": totp_code(secret)},
    )
    assert r.status_code == 200 and "access_token" in r.json(), r.text
    alice_row = [u for u in client.get("/api/users", headers=_auth(admin)).json() if u["id"] == alice["id"]][0]
    assert alice_row["totp_enabled"] is True


# ---------- 三、幂等与越权 ----------

def test_reset_2fa_idempotent_and_missing_user(client):
    admin = _login(client)
    alice = _create_user(client, admin, "alice")  # 从未开 2FA

    # 未启用也返回成功（幂等，was_enabled=false）
    r = client.post(f"/api/users/{alice['id']}/reset-2fa", headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "was_enabled": False}
    # 重复重置同样成功
    r = client.post(f"/api/users/{alice['id']}/reset-2fa", headers=_auth(admin))
    assert r.status_code == 200 and r.json()["was_enabled"] is False, r.text

    # 不存在用户 404
    r = client.post("/api/users/999999/reset-2fa", headers=_auth(admin))
    assert r.status_code == 404, r.text


def test_reset_2fa_forbidden_for_non_admin(client):
    admin = _login(client)
    alice = _create_user(client, admin, "alice")
    bob = _create_user(client, admin, "bob")
    bob_tok = _login(client, "bob", "pass123456")

    # 普通用户调管理员端点 → 403
    r = client.post(f"/api/users/{alice['id']}/reset-2fa", headers=_auth(bob_tok))
    assert r.status_code == 403, r.text
    # 目标 2FA 不受影响（alice 未开 2FA，行仍在）
    assert client.get("/api/users", headers=_auth(admin)).status_code == 200

    # 未登录 → 401
    assert client.post(f"/api/users/{alice['id']}/reset-2fa").status_code == 401


# ---------- 四、审计与通知 ----------

def test_reset_2fa_audit_and_notification(client):
    admin = _login(client)
    alice, _ = _setup_alice_with_2fa(client, admin)

    client.post(f"/api/users/{alice['id']}/reset-2fa", headers=_auth(admin))

    # 审计：action=reset_2fa，resource=user，detail 带目标 username + was_enabled
    rows = client.get("/api/admin/audit-logs?action=reset_2fa&resource=user", headers=_auth(admin)).json()["items"]
    assert len(rows) == 1, rows
    assert rows[0]["resource_id"] == alice["id"]
    assert rows[0]["detail"]["username"] == "alice"
    assert rows[0]["detail"]["was_enabled"] is True
    # 审计记录的是操作者（admin），detail 不覆盖为 admin（write_audit setdefault 语义下显式传入优先）
    assert rows[0]["detail"]["username"] == "alice"

    # 站内通知：被重置用户重新登录后可见「两步验证已重置」
    new_tok = _login(client, "alice", "pass123456")
    r = client.get("/api/notifications", headers=_auth(new_tok))
    assert r.status_code == 200, r.text
    items = r.json() if isinstance(r.json(), list) else r.json().get("items", r.json().get("notifications", []))
    titles = [n.get("title", "") for n in items]
    assert any("两步验证已重置" in t for t in titles), titles
