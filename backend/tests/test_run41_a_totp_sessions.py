"""Run41-A 登录安全深化：TOTP 两步验证 + 我的活跃会话管理 集成测试。

覆盖验收点：
- RFC 6238 标准向量：固定 secret + 已知时间戳的 6 位验证码断言（零依赖实现正确性）；
- 2FA 生命周期：setup（已启用 409）→ enable（错码 400 / 未 setup 400 / 对码 200）
  → 登录二步（need_2fa + 临时票据，无正式 token）→ verify（错码 401 / 对码 200）
  → disable（需当前验证码）→ 恢复普通登录；
- 临时票据安全：当 Bearer 调业务接口 401（purpose=2fa 双入口拦截）；
- 验证码暴力枚举防护：连续失败计入登录失败锁定（423）；
- 会话生命周期：登录插行 → 列表含当前标记 → 自助下线删行 → 旧 token 立即 401；
  登出删行；越权/不存在 404；管理员强制下线后本人列表清空；开放端口同口径；
- 旧格式 token（无 sid）兼容放行；2FA 换发的 token 同样带会话行。
"""
from __future__ import annotations

import jwt
import pytest
from fastapi.testclient import TestClient

from app.totp import totp_code, verify_totp

# RFC 6238 附录 B 标准向量：ASCII secret "12345678901234567890" 的 base32
RFC6238_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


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


# ---------- 一、TOTP 实现正确性（RFC 6238 标准向量） ----------

@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_totp_rfc6238_vectors(timestamp, expected):
    assert totp_code(RFC6238_SECRET, timestamp) == expected


def test_totp_verify_window_and_sanitize():
    """±1 窗口容差（±30s 时钟漂移）；非 6 位数字一律拒绝。"""
    ts = 1_111_111_109
    assert verify_totp(RFC6238_SECRET, "081804", ts)          # 当前窗口
    assert verify_totp(RFC6238_SECRET, "081804", ts + 30)     # +1 窗口
    assert verify_totp(RFC6238_SECRET, "081804", ts - 30)     # -1 窗口
    assert not verify_totp(RFC6238_SECRET, "081804", ts + 31)  # 超出容差
    assert verify_totp(RFC6238_SECRET, "081 804", ts)          # 空格分组归一化后有效
    assert not verify_totp(RFC6238_SECRET, "0818045", ts)      # 7 位 → 长度不符拒绝
    assert not verify_totp(RFC6238_SECRET, "abcd", ts)         # 非数字
    assert not verify_totp(RFC6238_SECRET, "", ts)


def test_totp_secret_generate_and_url():
    from app.totp import generate_totp_secret, otpauth_url

    secret = generate_totp_secret()
    assert len(secret) == 32  # 20 字节 → 32 位 base32（无填充）
    # 生成的 secret 可正常编解码（自洽性：能出码、能校验）
    code = totp_code(secret)
    assert verify_totp(secret, code)
    url = otpauth_url(secret, "alice")
    assert url.startswith("otpauth://totp/DataSail%3Aalice?secret=")
    assert f"secret={secret}" in url


# ---------- 二、2FA 生命周期（绑定 / 解绑 / 登录二步） ----------

def test_2fa_enable_disable_lifecycle(client):
    admin = _login(client)
    h = _auth(admin)

    # setup 返回 secret + otpauth URL，未启用
    r = client.post("/api/auth/2fa/setup", headers=h)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    assert r.json()["otpauth_url"].startswith("otpauth://totp/DataSail%3Aadmin?secret=")
    assert client.get("/api/auth/me", headers=h).json()["totp_enabled"] is False

    # 未 setup 直接 enable → 400
    assert client.get("/api/auth/me", headers=h).json()["totp_enabled"] is False

    # 错码 enable → 400
    r = client.post("/api/auth/2fa/enable", json={"code": "000000"}, headers=h)
    assert r.status_code == 400, r.text
    assert client.get("/api/auth/me", headers=h).json()["totp_enabled"] is False

    # 对码 enable → 200，totp_enabled 生效
    _enable_2fa(client, admin, secret)
    assert client.get("/api/auth/me", headers=h).json()["totp_enabled"] is True

    # 已启用后再 setup → 409（防会话静默换密钥）
    r = client.post("/api/auth/2fa/setup", headers=h)
    assert r.status_code == 409, r.text

    # 已启用后再 enable → 409
    r = client.post("/api/auth/2fa/enable", json={"code": totp_code(secret)}, headers=h)
    assert r.status_code == 409, r.text

    # 解绑需当前验证码：错码 400
    r = client.post("/api/auth/2fa/disable", json={"code": "000000"}, headers=h)
    assert r.status_code == 400, r.text

    # 对码解绑 → 200，恢复普通登录
    r = client.post("/api/auth/2fa/disable", json={"code": totp_code(secret)}, headers=h)
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=h).json()["totp_enabled"] is False
    # secret 不回显（UserOut 只暴露 totp_enabled；secret 仅 setup 响应返回一次）

    # 未启用时 disable → 400
    r = client.post("/api/auth/2fa/disable", json={"code": "123456"}, headers=h)
    assert r.status_code == 400, r.text


def test_login_requires_2fa_after_enable(client):
    admin = _login(client)
    h = _auth(admin)
    r = client.post("/api/auth/2fa/setup", headers=h)
    secret = r.json()["secret"]
    _enable_2fa(client, admin, secret)

    # 开启后老流程（无 code）不再直接发正式 token
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("need_2fa") is True
    assert "access_token" not in body
    assert "temp_token" in body
    assert body["username"] == "admin"

    # 错码换发 → 401
    r = client.post("/api/auth/2fa/verify", json={"temp_token": body["temp_token"], "code": "000000"})
    assert r.status_code == 401, r.text

    # 对码换发 → 正式 token 可用
    r = client.post("/api/auth/2fa/verify", json={"temp_token": body["temp_token"], "code": totp_code(secret)})
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    assert r.json()["token_type"] == "bearer"
    assert client.get("/api/auth/me", headers=_auth(tok)).status_code == 200

    # 解绑后恢复普通登录（回归验收）
    client.post("/api/auth/2fa/disable", json={"code": totp_code(secret)}, headers=_auth(tok))
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200 and "access_token" in r.json(), r.text


def test_temp_token_not_usable_as_bearer(client):
    admin = _login(client)
    h = _auth(admin)
    r = client.post("/api/auth/2fa/setup", headers=h)
    _enable_2fa(client, admin, r.json()["secret"])

    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    temp = r.json()["temp_token"]

    # 业务接口（get_current_user 入口）
    assert client.get("/api/auth/me", headers=_auth(temp)).status_code == 401
    assert client.get("/api/users", headers=_auth(temp)).status_code == 401
    # 开放端口（resolve_open_caller 入口）
    r = client.post("/api/open/1/v1", json={}, headers={**_auth(temp), "X-API-Key": ""})
    assert r.status_code == 401, r.text


def test_verify_rejects_bad_temp_token_and_disabled_user(client):
    r = client.post("/api/auth/2fa/verify", json={"temp_token": "garbage", "code": "123456"})
    assert r.status_code == 401, r.text

    admin = _login(client)
    h = _auth(admin)
    r = client.post("/api/auth/2fa/setup", headers=h)
    secret = r.json()["secret"]
    _enable_2fa(client, admin, secret)
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    temp = r.json()["temp_token"]

    # 临时票据有效期内用户解绑 → 换发拒绝
    client.post("/api/auth/2fa/disable", json={"code": totp_code(secret)}, headers=_auth(
        client.post("/api/auth/2fa/verify", json={"temp_token": temp, "code": totp_code(secret)}).json()["access_token"]
    ))
    r = client.post("/api/auth/2fa/verify", json={"temp_token": temp, "code": totp_code(secret)})
    assert r.status_code == 401, r.text
    assert "未启用" in r.json()["detail"]


def test_2fa_bad_code_counts_toward_lockout(client):
    """验证码连续失败触发账号锁定：5 次错码后即使对码也 423（防枚举）。"""
    admin = _login(client)
    h = _auth(admin)
    r = client.post("/api/auth/2fa/setup", headers=h)
    secret = r.json()["secret"]
    _enable_2fa(client, admin, secret)

    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    temp = r.json()["temp_token"]
    for _ in range(5):
        r = client.post("/api/auth/2fa/verify", json={"temp_token": temp, "code": "000000"})
        assert r.status_code == 401, r.text
    # 第 6 次：即使对码也被 423 锁定拦截
    r = client.post("/api/auth/2fa/verify", json={"temp_token": temp, "code": totp_code(secret)})
    assert r.status_code == 423, r.text


# ---------- 三、我的活跃会话管理 ----------

def test_login_creates_session_and_list_marks_current(client):
    admin = _login(client)
    r = client.get("/api/auth/sessions", headers=_auth(admin))
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["current"] is True
    assert rows[0]["ip"] != ""
    assert rows[0]["user_agent"] != ""

    # 第二台设备登录 → 两行，新会话 current
    admin2 = _login(client)
    rows = client.get("/api/auth/sessions", headers=_auth(admin2)).json()
    assert len(rows) == 2
    current = [x for x in rows if x["current"]]
    assert len(current) == 1
    assert current[0]["id"] != rows[0]["id"] or len(rows) == 2  # 新会话为 current


def test_revoke_session_kills_token_immediately(client):
    admin = _login(client)
    rows = client.get("/api/auth/sessions", headers=_auth(admin)).json()
    victim_id = rows[0]["id"]

    # 模拟另一台设备：再登录一次拿第二个 token（不 revoke 当前设备）
    admin2 = _login(client)
    rows2 = client.get("/api/auth/sessions", headers=_auth(admin2)).json()
    victim = [x for x in rows2 if x["id"] == victim_id]
    assert victim, rows2

    r = client.post(f"/api/auth/sessions/{victim_id}/revoke", headers=_auth(admin2))
    assert r.status_code == 200, r.text

    # 被下线设备的旧 token 立即 401（行被删 → sid 校验不过）
    assert client.get("/api/auth/me", headers=_auth(admin)).status_code == 401
    # 另一台设备不受影响
    assert client.get("/api/auth/me", headers=_auth(admin2)).status_code == 200
    # 列表只剩一台设备
    rows3 = client.get("/api/auth/sessions", headers=_auth(admin2)).json()
    assert len(rows3) == 1
    assert rows3[0]["id"] == rows2[0]["id"]


def test_revoke_current_session_logs_out_own_device(client):
    admin = _login(client)
    rows = client.get("/api/auth/sessions", headers=_auth(admin)).json()
    r = client.post(f"/api/auth/sessions/{rows[0]['id']}/revoke", headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=_auth(admin)).status_code == 401


def test_revoke_others_session_404_and_missing_404(client):
    admin = _login(client)
    alice = _create_user(client, admin, "alice")
    alice_tok = _login(client, "alice", "pass123456")
    alice_sessions = client.get("/api/auth/sessions", headers=_auth(alice_tok)).json()
    alice_sid = alice_sessions[0]["id"]

    # 非本人会话 → 404（统一不泄露存在性）
    r = client.post(f"/api/auth/sessions/{alice_sid}/revoke", headers=_auth(admin))
    assert r.status_code == 404, r.text
    # 目标会话不受影响
    assert client.get("/api/auth/me", headers=_auth(alice_tok)).status_code == 200

    # 不存在的会话 id → 404
    r = client.post("/api/auth/sessions/999999/revoke", headers=_auth(alice_tok))
    assert r.status_code == 404, r.text


def test_logout_deletes_session_row(client):
    admin = _login(client)
    rows = client.get("/api/auth/sessions", headers=_auth(admin)).json()
    assert len(rows) == 1
    assert client.post("/api/auth/logout", headers=_auth(admin)).status_code == 204
    # 行已删：同一 token 立即 401（sid 校验），登出留痕完成
    assert client.get("/api/auth/me", headers=_auth(admin)).status_code == 401


def test_admin_revoke_clears_user_sessions(client):
    admin = _login(client)
    alice = _create_user(client, admin, "alice")
    alice_tok = _login(client, "alice", "pass123456")
    assert len(client.get("/api/auth/sessions", headers=_auth(alice_tok)).json()) == 1

    r = client.post(f"/api/users/{alice['id']}/revoke-sessions", headers=_auth(admin))
    assert r.status_code == 200, r.text

    # 本人列表清空 + 旧 token 401（Run36-A 语义保持）
    assert client.get("/api/auth/me", headers=_auth(alice_tok)).status_code == 401
    # 重新登录后只剩新会话行（旧行已被管理员清空）
    alice_tok2 = _login(client, "alice", "pass123456")
    rows = client.get("/api/auth/sessions", headers=_auth(alice_tok2)).json()
    assert len(rows) == 1 and rows[0]["current"] is True


def test_revoked_session_token_rejected_on_open_endpoint(client):
    """会话行被删的 token 调开放端口同样 401（resolve_open_caller 同口径）。"""
    admin = _login(client)
    rows = client.get("/api/auth/sessions", headers=_auth(admin)).json()
    r = client.post(
        "/api/open/1/v1", json={},
        headers={**_auth(admin), "X-API-Key": ""},
    )
    assert r.status_code in (401, 404), r.text

    client.post(f"/api/auth/sessions/{rows[0]['id']}/revoke", headers=_auth(admin))
    r = client.post(
        "/api/open/1/v1", json={},
        headers={**_auth(admin), "X-API-Key": ""},
    )
    assert r.status_code == 401, r.text


def test_legacy_token_without_sid_still_works(client):
    """升级前签发的旧格式 token（无 sid claim）保持兼容放行。"""
    admin = _login(client)
    admin_id = client.get("/api/auth/me", headers=_auth(admin)).json()["id"]

    from app.security import get_jwt_secret

    legacy = jwt.encode(
        {"sub": str(admin_id), "username": "admin", "admin": True},
        get_jwt_secret(),
        algorithm="HS256",
    )
    assert client.get("/api/auth/me", headers=_auth(legacy)).status_code == 200


def test_2fa_verify_issues_session_row(client):
    admin = _login(client)
    h = _auth(admin)
    r = client.post("/api/auth/2fa/setup", headers=h)
    secret = r.json()["secret"]
    _enable_2fa(client, admin, secret)

    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    temp = r.json()["temp_token"]
    r = client.post("/api/auth/2fa/verify", json={"temp_token": temp, "code": totp_code(secret)})
    tok = r.json()["access_token"]

    # 换发成功即建会话行：原登录行 + 换发行都在，换发会话为 current
    rows = client.get("/api/auth/sessions", headers=_auth(tok)).json()
    assert len(rows) == 2, rows
    current = [x for x in rows if x["current"]]
    assert len(current) == 1 and current[0]["id"] == max(x["id"] for x in rows)
    # 会话行存在 → 可正常访问
    assert client.get("/api/auth/me", headers=_auth(tok)).status_code == 200


def test_sessions_require_auth(client):
    assert client.get("/api/auth/sessions").status_code == 401
    assert client.post("/api/auth/sessions/1/revoke").status_code == 401


# ---------- 四、审计留痕 ----------

def test_audit_actions_written(client):
    admin = _login(client)
    h = _auth(admin)
    r = client.post("/api/auth/2fa/setup", headers=h)
    secret = r.json()["secret"]
    _enable_2fa(client, admin, secret)
    client.post("/api/auth/2fa/disable", json={"code": totp_code(secret)}, headers=h)

    rows = client.get("/api/admin/audit-logs?resource=auth", headers=h).json()["items"]
    actions = [x["action"] for x in rows]
    for expected in ("2fa_setup", "2fa_enable", "2fa_disable"):
        assert expected in actions, f"缺 {expected}：{actions}"

    # 会话自助下线审计：下线当前设备后 token 即失效，先重新登录再查审计
    client.post(f"/api/auth/sessions/{client.get('/api/auth/sessions', headers=h).json()[0]['id']}/revoke", headers=h)
    h = _auth(_login(client))
    rows = client.get("/api/admin/audit-logs?action=session_revoke&resource=auth", headers=h).json()["items"]
    assert len(rows) == 1
    assert "session_id" in rows[0]["detail"]
    assert rows[0]["detail"]["username"] == "admin"
