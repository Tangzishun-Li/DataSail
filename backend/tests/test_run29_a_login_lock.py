"""Run29-A 登录失败锁定验收测试（连续失败锁定 + 审计留痕 + 阈值可配置）。

覆盖（验收清单逐条）：
- 连续失败锁定：5 次失败后账号锁定，第 6 次正确密码也 423（body 带 retry_after_seconds）；
- 锁定期内正确密码也拒绝；到期自动解锁（计数清零 + login_unlocked 审计）；
- 成功登录清零失败计数；
- 管理员配置读写：GET/PUT /api/settings/security（默认 5/10、白名单校验、
  非法值回退不落库、部分更新、持久化、改后立即生效、审计留痕）；
- 越权 404：普通用户 GET/PUT /api/settings/security 均 404（不泄露端点存在性）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


def _login(client, username: str, password: str):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    r = _login(client, "admin", "admin123")
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _create_user(client, admin_token: str, username: str, password: str = "pass123456") -> int:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _fail_times(client, username: str, n: int, password: str = "wrong"):
    """连续 n 次失败登录，断言全部 401。"""
    for _ in range(n):
        r = _login(client, username, password)
        assert r.status_code == 401, r.text


def _expire_lock(username: str) -> None:
    """把账号的锁定置为已过期（模拟锁定期满）。"""
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == username).first()
        assert u is not None
        u.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()


# ============ 连续失败锁定 / 锁定期内正确密码也拒绝 / 到期解锁 / 成功清零 ============

def test_continuous_failures_lock_and_reject_correct(client):
    """5 次失败 → 第 6 次正确密码 423 + retry_after_seconds（≈600s）+ 锁定提示。"""
    _fail_times(client, "admin", 5)
    r = _login(client, "admin", "admin123")
    assert r.status_code == 423, r.text
    body = r.json()
    assert "已锁定" in body["detail"]
    assert isinstance(body["retry_after_seconds"], int)
    assert 570 <= body["retry_after_seconds"] <= 600, body
    # 计数与锁定已落库（users 行）
    from app import db as db_module
    from app.models import User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.failed_login_count == 5
        assert u.locked_until is not None
    # 审计：login_locked（触发锁定）+ login_failed reason=locked（被拦截）
    with db_module.SessionLocal() as db:
        from app.models import AuditLog

        acts = [(a.action, (a.detail or {}).get("reason")) for a in db.query(AuditLog).all()]
    assert ("login_locked", None) in acts, acts
    assert ("login_failed", "locked") in acts, acts


def test_lock_expiry_auto_unlock(client):
    """锁定期满自动解锁：解除留痕（login_unlocked）+ 计数清零 + 正确密码恢复登录。"""
    _fail_times(client, "admin", 5)
    assert _login(client, "admin", "admin123").status_code == 423
    _expire_lock("admin")
    r = _login(client, "admin", "admin123")
    assert r.status_code == 200, r.text
    from app import db as db_module
    from app.models import AuditLog, User

    with db_module.SessionLocal() as db:
        u = db.query(User).filter(User.username == "admin").first()
        assert u.failed_login_count == 0
        assert u.locked_until is None
        acts = [(a.action, (a.detail or {}).get("reason")) for a in db.query(AuditLog).all()]
    assert ("login_unlocked", "expired") in acts, acts


def test_success_login_resets_count(client):
    """成功登录清零失败计数：清零后需重新累积 5 次才锁。"""
    _fail_times(client, "admin", 3)
    assert _login(client, "admin", "admin123").status_code == 200
    _fail_times(client, "admin", 5)
    assert _login(client, "admin", "admin123").status_code == 423


def test_lock_independent_per_username(client):
    """锁定只作用于该用户名：其他账号（含不存在的）不受影响。"""
    admin_token = _admin_token(client)
    _create_user(client, admin_token, "alice")
    _fail_times(client, "alice", 5)
    assert _login(client, "alice", "pass123456").status_code == 423  # alice 已锁
    assert _login(client, "admin", "admin123").status_code == 200  # admin 不受影响


# ============ 管理员配置读写（GET/PUT /api/settings/security） ============

def test_defaults_5_10(client):
    """未配置时：GET 返回默认 {login_fail_limit: 5, login_lock_minutes: 10, require_2fa: False}，DB 无键。"""
    token = _admin_token(client)
    r = client.get("/api/settings/security", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"login_fail_limit": 5, "login_lock_minutes": 10, "require_2fa": False, "password_min_length": 8, "password_require_complex": False}
    from app import db as db_module
    from app.models import AppSetting

    with db_module.SessionLocal() as db:
        assert db.get(AppSetting, "login_fail_limit") is None
        assert db.get(AppSetting, "login_lock_minutes") is None


def test_admin_put_get_roundtrip(client):
    """PUT 阈值 → 200 返回全量最新值；GET 与 DB 均持久化；改后立即生效。"""
    token = _admin_token(client)
    r = client.put(
        "/api/settings/security",
        json={"login_fail_limit": 3, "login_lock_minutes": 1},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"login_fail_limit": 3, "login_lock_minutes": 1, "require_2fa": False, "password_min_length": 8, "password_require_complex": False}
    r = client.get("/api/settings/security", headers=_auth(token))
    assert r.json() == {"login_fail_limit": 3, "login_lock_minutes": 1, "require_2fa": False, "password_min_length": 8, "password_require_complex": False}
    # 落库
    from app import db as db_module
    from app.models import AppSetting

    with db_module.SessionLocal() as db:
        assert db.get(AppSetting, "login_fail_limit").value == "3"
        assert db.get(AppSetting, "login_lock_minutes").value == "1"
    # 改后立即生效：3 次失败 → 第 4 次正确密码 423，retry_after≈60s
    _fail_times(client, "admin", 3)
    r = _login(client, "admin", "admin123")
    assert r.status_code == 423, r.text
    body = r.json()
    assert 50 <= body["retry_after_seconds"] <= 60, body
    assert "1 分钟" in body["detail"], body


def test_illegal_value_falls_back(client):
    """白名单外值（7 / 99）→ 200 回退当前生效值，不落库；0 → 422。"""
    token = _admin_token(client)
    client.put(
        "/api/settings/security",
        json={"login_fail_limit": 3, "login_lock_minutes": 1},
        headers=_auth(token),
    )
    r = client.put(
        "/api/settings/security",
        json={"login_fail_limit": 7, "login_lock_minutes": 99},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"login_fail_limit": 3, "login_lock_minutes": 1, "require_2fa": False, "password_min_length": 8, "password_require_complex": False}
    from app import db as db_module
    from app.models import AppSetting

    with db_module.SessionLocal() as db:
        assert db.get(AppSetting, "login_fail_limit").value == "3"
        assert db.get(AppSetting, "login_lock_minutes").value == "1"
    # 非正数由 schema 拦截
    assert client.put(
        "/api/settings/security", json={"login_fail_limit": 0}, headers=_auth(token)
    ).status_code == 422
    assert client.put(
        "/api/settings/security", json={"login_lock_minutes": -1}, headers=_auth(token)
    ).status_code == 422


def test_partial_update_keeps_other_key(client):
    """部分更新：只 PUT 一个键，另一个保持原值。"""
    token = _admin_token(client)
    client.put("/api/settings/security", json={"login_fail_limit": 8}, headers=_auth(token))
    r = client.put("/api/settings/security", json={"login_lock_minutes": 30}, headers=_auth(token))
    assert r.json() == {"login_fail_limit": 8, "login_lock_minutes": 30, "require_2fa": False, "password_min_length": 8, "password_require_complex": False}


def test_persists_across_sessions(client):
    """PUT 后重新开 session（模拟重启）读 DB 仍生效。"""
    token = _admin_token(client)
    client.put(
        "/api/settings/security",
        json={"login_fail_limit": 10, "login_lock_minutes": 60},
        headers=_auth(token),
    )
    from app import db as db_module
    from app.settings_store import get_login_lock_settings

    with db_module.SessionLocal() as db:
        assert get_login_lock_settings(db) == {
            "login_fail_limit": 10, "login_lock_minutes": 60, "require_2fa": False,
            "password_min_length": 8, "password_require_complex": False,
        }
    r = client.get("/api/settings/security", headers=_auth(token))
    assert r.json() == {"login_fail_limit": 10, "login_lock_minutes": 60, "require_2fa": False, "password_min_length": 8, "password_require_complex": False}


def test_config_put_audit_trail(client):
    """PUT 写审计留痕：update/setting，detail 含 key=security 与生效值。"""
    token = _admin_token(client)
    client.put(
        "/api/settings/security",
        json={"login_fail_limit": 3, "login_lock_minutes": 5},
        headers=_auth(token),
    )
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = [r for r in db.query(AuditLog).all() if r.action == "update" and r.resource_type == "setting"]
    assert any(
        r.detail.get("key") == "security"
        and r.detail.get("values") == {
            "login_fail_limit": 3, "login_lock_minutes": 5, "require_2fa": False,
            "password_min_length": 8, "password_require_complex": False,
        }
        for r in rows
    ), f"审计缺失：{rows}"


# ============ 越权 404 ============

def test_requires_admin_404(client):
    """普通用户 GET/PUT /api/settings/security 均 404（不泄露端点存在性）。"""
    admin_token = _admin_token(client)
    _create_user(client, admin_token, "bob")
    r = _login(client, "bob", "pass123456")
    assert r.status_code == 200, r.text
    bob_token = r.json()["access_token"]
    assert client.get("/api/settings/security", headers=_auth(bob_token)).status_code == 404
    assert client.put(
        "/api/settings/security", json={"login_fail_limit": 3}, headers=_auth(bob_token)
    ).status_code == 404
    # 未登录 401（与 404 区分：认证缺失 vs 权限不足）
    assert client.get("/api/settings/security").status_code == 401
