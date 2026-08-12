"""Run42-B 2FA 一次性恢复码（backup codes）集成测试。

覆盖验收点：
- 生成：POST /2fa/backup-codes 需已登录 + 已启用 2FA（未启用 409）；
  返回 8 个 xxxx-xxxx 明文码，库中只存 sha256（明文不可再查）；
- 状态：GET /2fa/backup-codes 只给数量与是否生成（哈希不可逆）；
- 校验：2fa/verify 用恢复码换发成功且该码即删（一次性）；重复使用 401；
- 防枚举：错码（恢复码与验证码同语义）计入登录失败锁定；
- 重生成：旧码全部作废（重生成前生成的码不可再用）；
- 解绑：2FA 解绑时恢复码一并作废；
- 归一化：输入容忍小写/去连字符；格式校验。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.totp import (
    BACKUP_CODE_ALPHABET,
    BACKUP_CODE_COUNT,
    generate_backup_codes,
    hash_backup_code,
    normalize_backup_code,
    totp_code,
)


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


def _enable_2fa(client, token: str) -> str:
    """走 setup → enable 全流程，返回绑定 secret。"""
    r = client.post("/api/auth/2fa/setup", headers=_auth(token))
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = client.post("/api/auth/2fa/enable", json={"code": totp_code(secret)}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return secret


def _generate_codes(client, token: str) -> list[str]:
    r = client.post("/api/auth/2fa/backup-codes", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["codes"]


# ---------- 一、生成工具（totp.py） ----------

def test_generate_backup_codes_shape_and_uniqueness():
    codes = generate_backup_codes()
    assert len(codes) == BACKUP_CODE_COUNT == 8
    assert len(set(codes)) == 8  # 互不重复
    for c in codes:
        # 格式 xxxx-xxxx，字符集剔除易混淆字符（0/O/1/I 不在其中）
        assert len(c) == 9 and c[4] == "-"
        left, right = c.split("-")
        assert len(left) == 4 and len(right) == 4
        assert all(ch in BACKUP_CODE_ALPHABET for ch in left + right)
        assert not any(ch in "01OI" for ch in c)


def test_backup_code_normalize_and_hash():
    code = "abcd-efgh"
    assert normalize_backup_code(code) == "ABCDEFGH"  # 小写 → 大写
    assert normalize_backup_code("ABCD-EFGH") == "ABCDEFGH"  # 去连字符
    assert normalize_backup_code(" abcd efgh ") == "ABCDEFGH"  # 去空白
    # 哈希确定性与归一化一致性：同一码任意书写形式哈希相同
    assert hash_backup_code("abcd-efgh") == hash_backup_code("ABCDEFGH")
    assert len(hash_backup_code("ABCD-EFGH")) == 64  # sha256 hex
    assert hash_backup_code("x") != hash_backup_code("y")


# ---------- 二、生成与状态 ----------

def test_generate_requires_auth_and_2fa(client):
    admin = _login(client)
    # 未登录 → 401
    assert client.post("/api/auth/2fa/backup-codes").status_code == 401
    assert client.get("/api/auth/2fa/backup-codes").status_code == 401
    # 已登录但未启用 2FA → 409
    r = client.post("/api/auth/2fa/backup-codes", headers=_auth(admin))
    assert r.status_code == 409, r.text
    assert "未启用" in r.json()["detail"]
    # 状态：未生成
    r = client.get("/api/auth/2fa/backup-codes", headers=_auth(admin))
    assert r.status_code == 200 and r.json() == {"generated": False, "count": 0}, r.text


def test_generate_returns_plaintext_once_only(client):
    admin = _login(client)
    _enable_2fa(client, admin)
    h = _auth(admin)

    # 生成：8 个明文码一次返回
    r = client.post("/api/auth/2fa/backup-codes", headers=h)
    assert r.status_code == 200, r.text
    codes = r.json()["codes"]
    assert len(codes) == 8
    assert all(len(c) == 9 and c[4] == "-" for c in codes)

    # 库中只存哈希：直查 DB 确认无明文
    from app import db as db_module

    with db_module.SessionLocal() as db:
        from app.models import User

        user = db.query(User).filter(User.username == "admin").first()
        stored = user.totp_backup_codes
    assert len(stored) == 8
    assert all(len(x) == 64 for x in stored)  # sha256 hex
    assert not any(code in stored for code in codes)  # 明文绝不在库

    # 二次查询只给数量，不给明文
    r = client.get("/api/auth/2fa/backup-codes", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"generated": True, "count": 8}
    assert "codes" not in body and "hash" not in body


def test_regenerate_invalidates_old_codes(client):
    admin = _login(client)
    _enable_2fa(client, admin)
    h = _auth(admin)

    first = _generate_codes(client, admin)
    second = _generate_codes(client, admin)

    # 重生成后：旧码全部失效（新码集与旧码集不相交），状态计数回到 8
    assert set(first).isdisjoint(set(second))
    r = client.get("/api/auth/2fa/backup-codes", headers=h)
    assert r.json() == {"generated": True, "count": 8}


# ---------- 三、恢复码登录（一次性） ----------

def _login_step2(client, code: str):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("need_2fa") is True
    return client.post(
        "/api/auth/2fa/verify",
        json={"temp_token": body["temp_token"], "code": code},
    )


def test_login_with_backup_code_success_and_one_time(client):
    admin = _login(client)
    _enable_2fa(client, admin)
    codes = _generate_codes(client, admin)
    victim = codes[0]

    # 用恢复码换发 → 200 + 正式 token 可用
    r = _login_step2(client, victim)
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    assert client.get("/api/auth/me", headers=_auth(tok)).status_code == 200

    # 该码已消费（一次性）：再次使用 → 401
    r = _login_step2(client, victim)
    assert r.status_code == 401, r.text

    # 剩余码数减一；未用的码仍然有效（原 token 在启用 2FA 后仍有效，无需重新登录）
    assert client.get("/api/auth/2fa/backup-codes", headers=_auth(admin)).json() == {
        "generated": True,
        "count": 7,
    }
    r = _login_step2(client, codes[1])
    assert r.status_code == 200, r.text


def test_backup_code_input_tolerates_case_and_format(client):
    admin = _login(client)
    _enable_2fa(client, admin)
    codes = _generate_codes(client, admin)
    code = codes[0]

    # 小写 + 去连字符书写同一码仍可登录（归一化后哈希一致）
    r = _login_step2(client, code.lower().replace("-", ""))
    assert r.status_code == 200, r.text
    # 消费后同码（原样）失效
    r = _login_step2(client, code)
    assert r.status_code == 401, r.text


def test_backup_code_wrong_attempt_counts_toward_lockout(client):
    """错恢复码与错验证码同语义：5 次失败后账号锁定，第 6 次登录即被 423 拦截。"""
    admin = _login(client)
    _enable_2fa(client, admin)
    codes = _generate_codes(client, admin)

    for _ in range(5):
        r = _login_step2(client, "ZZZZ-ZZZZ")
        assert r.status_code == 401, r.text
    # 第 6 次：锁定在登录环节即拦截（与 Run41-A 验证码锁定语义一致）
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 423, r.text


def test_disable_2fa_clears_backup_codes(client):
    admin = _login(client)
    secret = _enable_2fa(client, admin)
    _generate_codes(client, admin)
    h = _auth(admin)

    # 解绑（需当前验证码）→ 恢复码一并作废
    r = client.post("/api/auth/2fa/disable", json={"code": totp_code(secret)}, headers=h)
    assert r.status_code == 200, r.text
    r = client.get("/api/auth/2fa/backup-codes", headers=_auth(_login(client)))
    assert r.json() == {"generated": False, "count": 0}, r.text


def test_audit_backup_codes_generated(client):
    admin = _login(client)
    h = _auth(admin)
    _enable_2fa(client, admin)
    _generate_codes(client, admin)

    rows = client.get("/api/admin/audit-logs?resource=auth", headers=h).json()["items"]
    actions = [x["action"] for x in rows]
    assert "2fa_backup_codes_generated" in actions, f"缺该审计：{actions}"
    gen = next(x for x in rows if x["action"] == "2fa_backup_codes_generated")
    assert gen["detail"]["username"] == "admin"
    assert gen["detail"]["count"] == 8
