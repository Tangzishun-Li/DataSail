"""Run45-D 强制 2FA 安全策略（管理员开关 + 未开启用户登录引导）集成测试。

覆盖验收点：
- 策略读写权限：默认 require_2fa=false（GET /api/settings/security 回显）；
  管理员 PUT 开/关持久化；普通用户 GET/PUT 均 404；未登录 401；
- 开策略后未绑定用户登录 → 403 专用语义（detail=2fa_required + code +
  绑定临时票据，无正式 token）；临时票据不能当 Bearer 用（deps 拦截）；
- 绑定后登录恢复：绑定临时票据 → /2fa/setup + /2fa/enable → 重新登录
  need_2fa → 验证码换发成功；
- 已绑定用户不受影响：登录走正常 need_2fa 两步流程（非 403）；
- 关闭策略回退：未绑定用户登录恢复直接发正式 token（行为与引入前一致）；
- 审计：策略开关 PUT 写 update/setting（values 含 require_2fa）；
  拦截登录写 action=login_2fa_required（带用户名与 reason）。

隔离库：tmp_path 临时 SQLite（不落 /tmp 固定路径，随测试临时目录清理）。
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


def _login(client, username: str = "admin", password: str = "admin123"):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    r = _login(client)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _create_user(client, token: str, username: str, is_admin: bool = False) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _set_policy(client, token: str, value: bool) -> dict:
    r = client.put("/api/settings/security", json={"require_2fa": value}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


# ============ 一、策略读写权限（默认关闭 / 管理员可写 / 越权 404） ============

def test_policy_defaults_off_and_admin_roundtrip(client):
    """未配置时 GET 回显 require_2fa=false；管理员 PUT true → 持久化 → GET 仍 true。"""
    token = _admin_token(client)
    r = client.get("/api/settings/security", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["require_2fa"] is False, body
    # 与既有锁定阈值键共存（部分更新语义不受影响）
    assert body["login_fail_limit"] == 5 and body["login_lock_minutes"] == 10, body

    r = client.put("/api/settings/security", json={"require_2fa": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["require_2fa"] is True, r.text
    # 落库 + 重新 GET 仍生效（DB 键值表持久化）
    r = client.get("/api/settings/security", headers=_auth(token))
    assert r.json()["require_2fa"] is True, r.text

    # 关闭回退默认（False 行为逐字符不变）
    body = _set_policy(client, token, False)
    assert body["require_2fa"] is False, body
    r = client.get("/api/settings/security", headers=_auth(token))
    assert r.json()["require_2fa"] is False, r.text


def test_policy_write_requires_admin(client):
    """普通用户 GET/PUT /api/settings/security 均 404（不泄露端点存在性）；未登录 401。"""
    admin = _admin_token(client)
    bob = _create_user(client, admin, "bob")
    r = _login(client, "bob", "pass123456")
    assert r.status_code == 200, r.text
    bob_tok = r.json()["access_token"]
    assert bob["is_admin"] is False

    assert client.get("/api/settings/security", headers=_auth(bob_tok)).status_code == 404
    assert client.put(
        "/api/settings/security", json={"require_2fa": True}, headers=_auth(bob_tok)
    ).status_code == 404
    assert client.get("/api/settings/security").status_code == 401
    assert client.put("/api/settings/security", json={"require_2fa": True}).status_code == 401


# ============ 二、开策略后未绑定用户登录被拦截（403 专用语义） ============

def test_policy_blocks_unbound_login_with_2fa_required(client):
    """require_2fa=true：未绑定用户密码正确 → 403 detail=2fa_required + 绑定临时票据，无正式 token。"""
    admin = _admin_token(client)
    bob = _create_user(client, admin, "bob")
    _set_policy(client, admin, True)

    r = _login(client, "bob", "pass123456")
    assert r.status_code == 403, r.text
    body = r.json()
    assert body["detail"] == "2fa_required", body
    assert body["code"] == "2fa_required", body
    assert body["username"] == "bob", body
    assert body.get("temp_token"), body
    assert "access_token" not in body, body

    # 绑定临时票据不能当正式 token 用：/me 与 /users 一律 401（deps 拦截）
    assert client.get("/api/auth/me", headers=_auth(body["temp_token"])).status_code == 401
    assert client.get("/api/users", headers=_auth(body["temp_token"])).status_code == 401


def test_temp_token_cannot_enable_without_setup_secret(client):
    """绑定临时票据无 secret 时 enable 400（setup 前置校验不受影响）。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    _set_policy(client, admin, True)
    r = _login(client, "bob", "pass123456")
    temp = r.json()["temp_token"]

    r = client.post("/api/auth/2fa/enable", json={"code": "123456"}, headers=_auth(temp))
    assert r.status_code == 400, r.text
    assert "绑定密钥" in r.json()["detail"], r.text


def test_me_reflects_require_2fa_for_logged_in_user(client):
    """/auth/me 回显 require_2fa（普通用户设置页提示条数据源；管理员可读策略端点在
    此之前开策略会拦截该用户登录，故用管理员账号验证策略状态回显）。"""
    admin = _admin_token(client)
    _set_policy(client, admin, True)
    # 管理员已登录（token 签发于开策略前）→ me 应回显 require_2fa=true
    r = client.get("/api/auth/me", headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json()["require_2fa"] is True, r.text
    _set_policy(client, admin, False)
    r = client.get("/api/auth/me", headers=_auth(admin))
    assert r.json()["require_2fa"] is False, r.text


# ============ 三、绑定后登录恢复 ============

def test_bind_via_temp_token_then_login_recovers(client):
    """拦截 → 绑定临时票据走 setup+enable → 再登录 need_2fa → 验证码换发成功。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    _set_policy(client, admin, True)

    r = _login(client, "bob", "pass123456")
    assert r.status_code == 403, r.text
    temp = r.json()["temp_token"]

    # 绑定第一步：setup（绑定临时票据可完成）
    r = client.post("/api/auth/2fa/setup", headers=_auth(temp))
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    # 绑定第二步：对码 enable → totp_enabled=true
    r = client.post("/api/auth/2fa/enable", json={"code": totp_code(secret)}, headers=_auth(temp))
    assert r.status_code == 200, r.text

    # 绑定后重新登录：不再 403，走正常两步（need_2fa → verify）
    r = _login(client, "bob", "pass123456")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("need_2fa") is True and "access_token" not in body, body
    r = client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": body["temp_token"], "code": totp_code(secret)},
    )
    assert r.status_code == 200, r.text
    assert "access_token" in r.json(), r.text

    # 绑定完成后旧绑定临时票据失效（totp_enabled 校验拒绝）
    r = client.post("/api/auth/2fa/setup", headers=_auth(temp))
    assert r.status_code == 401, r.text


def test_already_bound_user_unaffected_by_policy(client):
    """已绑定用户：开策略前后登录均走正常两步（403 拦截只作用于未绑定用户）。"""
    admin = _admin_token(client)
    alice = _create_user(client, admin, "alice")
    # alice 自行绑定 2FA（开策略前，普通登录即可）
    r = _login(client, "alice", "pass123456")
    assert r.status_code == 200, r.text
    alice_tok = r.json()["access_token"]
    r = client.post("/api/auth/2fa/setup", headers=_auth(alice_tok))
    secret = r.json()["secret"]
    r = client.post("/api/auth/2fa/enable", json={"code": totp_code(secret)}, headers=_auth(alice_tok))
    assert r.status_code == 200, r.text

    _set_policy(client, admin, True)
    # 开策略后：仍走 need_2fa（不是 403），对码可换发
    r = _login(client, "alice", "pass123456")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("need_2fa") is True and "access_token" not in body, body
    r = client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": body["temp_token"], "code": totp_code(secret)},
    )
    assert r.status_code == 200 and "access_token" in r.json(), r.text
    assert alice["totp_enabled"] is False  # 列表行默认字段兼容（require_2fa 不随行回显）


def test_policy_off_rolls_back(client):
    """关闭策略后未绑定用户登录恢复直接发正式 token（行为与引入前一致）。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    _set_policy(client, admin, True)

    r = _login(client, "bob", "pass123456")
    assert r.status_code == 403, r.text

    _set_policy(client, admin, False)
    r = _login(client, "bob", "pass123456")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "access_token" in body and body.get("need_2fa") is not True, body
    assert client.get("/api/auth/me", headers=_auth(body["access_token"])).status_code == 200


# ============ 四、审计 ============

def test_policy_toggle_and_block_audited(client):
    """策略开关 PUT 写 update/setting（values 含 require_2fa）；拦截登录写 login_2fa_required。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    _set_policy(client, admin, True)

    # 拦截登录审计：action=login_2fa_required，detail 带用户名 + reason
    _login(client, "bob", "pass123456")
    r = client.get("/api/admin/audit-logs?action=login_2fa_required&resource=auth", headers=_auth(admin))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1, items
    assert items[0]["detail"]["username"] == "bob"
    assert items[0]["detail"]["reason"] == "2fa_required"

    # 策略开关审计：update/setting，values 含 require_2fa=true
    r = client.get("/api/admin/audit-logs?action=update&resource=setting", headers=_auth(admin))
    items = r.json()["items"]
    assert any(
        d.get("key") == "security" and d.get("values", {}).get("require_2fa") is True
        for d in (i["detail"] for i in items)
    ), items
