"""Run28-D 登录会话时长可配置：DB 键值表覆盖 JWT 签发 TTL。

覆盖（验收清单逐条）：
- 默认 24h 兜底：未设置时 GET /api/settings/session=1440，登录 token exp≈24h；
- set 后新签发 token 的 exp 变化：PUT 15 → 新登录 token exp≈15min；旧 token 仍有效
  （exp 按签发时定格，自然过期，不踢人）；
- 非法值回退：PUT 白名单外值（如 999）→ 200 且生效值不变（不落库）；
- 白名单校验：store 层白名单外值拒绝落库；DB 脏数据（非法值）读回退 1440；
  config/env 兜底值不在白名单时终保 1440；
- 越权 403：普通用户 GET/PUT /api/settings/session 均 403；
- 持久化：PUT 后重新开 session 读 DB 仍生效；审计留痕 update/setting。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _token_exp_minutes(token: str) -> float:
    """解码 token 的 exp 距现在还有多少分钟（不校验过期，只读 exp）。"""
    from app.security import get_jwt_secret

    payload = jwt.decode(
        token, get_jwt_secret(), algorithms=["HS256"], options={"verify_exp": False}
    )
    exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
    return (exp - datetime.now(timezone.utc)).total_seconds() / 60


# ============ 默认与回落 ============

def test_default_24h_fallback(client):
    """未设置时：GET=1440（24h），登录签发的 token exp≈1440 分钟。"""
    token = _admin_token(client)
    r = client.get("/api/settings/session", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"session_ttl_minutes": 1440}

    # 登录（不传 db 的旧路径以外，生产登录带 db → 动态值）签发 exp≈24h
    exp = _token_exp_minutes(token)
    assert 1439 <= exp <= 1441, f"exp 距现在 {exp:.1f} 分钟，应为 ~1440"


def test_env_fallback_when_valid(client, monkeypatch):
    """config/env 兜底：未设置 DB 值且 config 在白名单内 → 按 config 签发。"""
    from app.config import settings

    monkeypatch.setattr(settings, "jwt_expire_minutes", 60)
    token = _admin_token(client)
    exp = _token_exp_minutes(token)
    assert 59 <= exp <= 61, f"exp 距现在 {exp:.1f} 分钟，应为 ~60"
    r = client.get("/api/settings/session", headers=_auth(token))
    assert r.json() == {"session_ttl_minutes": 60}


def test_config_not_in_whitelist_falls_back_1440(client, monkeypatch):
    """config 兜底值本身非法（不在白名单）→ 终保默认 1440。"""
    from app.config import settings

    monkeypatch.setattr(settings, "jwt_expire_minutes", 999)
    token = _admin_token(client)
    exp = _token_exp_minutes(token)
    assert 1439 <= exp <= 1441, f"非法 config 应回退 1440，实际 {exp:.1f}"
    r = client.get("/api/settings/session", headers=_auth(token))
    assert r.json() == {"session_ttl_minutes": 1440}


# ============ set 后新签发 token 的 exp 变化 ============

def test_set_changes_new_token_exp_keeps_old(client):
    """PUT 15 → 新登录 token exp≈15min；改动前签发的旧 token 仍有效（不踢人）。"""
    admin_token = _admin_token(client)
    old_exp = _token_exp_minutes(admin_token)
    assert old_exp > 1000  # 旧 token 是 24h 档

    r = client.put(
        "/api/settings/session", json={"session_ttl_minutes": 15}, headers=_auth(admin_token)
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"session_ttl_minutes": 15}

    new_token = _login(client, "admin", "admin123")
    new_exp = _token_exp_minutes(new_token)
    assert 14 <= new_exp <= 16, f"新 token exp 距现在 {new_exp:.1f} 分钟，应为 ~15"

    # 旧 token 仍可解码且未过期（decoded exp 仍是 ~24h，不会因为改设置而失效）
    from app.security import decode_token

    assert decode_token(admin_token) is not None
    assert _token_exp_minutes(admin_token) > 1000


def test_put_audit_trail(client):
    """PUT 写审计留痕：update/setting 且 detail 含生效值。"""
    from app import db as db_module
    from app.models import AuditLog

    token = _admin_token(client)
    client.put(
        "/api/settings/session", json={"session_ttl_minutes": 480}, headers=_auth(token)
    )
    with db_module.SessionLocal() as db:
        rows = [r for r in db.query(AuditLog).all() if r.action == "update" and r.resource_type == "setting"]
    assert any(
        r.detail.get("key") == "session_ttl_minutes" and r.detail.get("value") == 480
        for r in rows
    ), f"审计缺失：{rows}"


# ============ 非法值回退 ============

def test_illegal_value_falls_back(client):
    """PUT 白名单外值（999）→ 200 回退当前生效值（1440），不落库。"""
    token = _admin_token(client)
    r = client.put(
        "/api/settings/session", json={"session_ttl_minutes": 999}, headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"session_ttl_minutes": 1440}

    r = client.get("/api/settings/session", headers=_auth(token))
    assert r.json() == {"session_ttl_minutes": 1440}

    # 未落库：DB 无该键
    from app import db as db_module
    from app.models import AppSetting

    with db_module.SessionLocal() as db:
        assert db.get(AppSetting, "session_ttl_minutes") is None


def test_illegal_value_after_set_keeps_previous(client):
    """已设 15 后再 PUT 非法值 → 保持 15（回退当前生效值，不覆盖已有配置）。"""
    token = _admin_token(client)
    client.put(
        "/api/settings/session", json={"session_ttl_minutes": 15}, headers=_auth(token)
    )
    r = client.put(
        "/api/settings/session", json={"session_ttl_minutes": 10080 + 1}, headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"session_ttl_minutes": 15}
    assert client.get("/api/settings/session", headers=_auth(token)).json() == {
        "session_ttl_minutes": 15
    }


# ============ 白名单校验（store 层） ============

def test_whitelist_store_roundtrip(client):
    """store 层：白名单全部值可写入并回读；白名单外值拒绝落库。"""
    from app import db as db_module
    from app.models import AppSetting
    from app.settings_store import (
        SESSION_TTL_WHITELIST,
        get_session_ttl_minutes,
        set_session_ttl_minutes,
    )

    _admin_token(client)
    for value in SESSION_TTL_WHITELIST:
        with db_module.SessionLocal() as db:
            assert set_session_ttl_minutes(db, value) == value
            db.commit()
        with db_module.SessionLocal() as db:
            assert get_session_ttl_minutes(db) == value

    # 白名单外（如 30 / 240）拒绝落库：返回当前生效值，DB 行保持上次白名单值
    with db_module.SessionLocal() as db:
        assert set_session_ttl_minutes(db, 30) == SESSION_TTL_WHITELIST[-1]
        db.rollback()
        assert db.get(AppSetting, "session_ttl_minutes").value == str(SESSION_TTL_WHITELIST[-1])


def test_dirty_db_value_falls_back(client):
    """DB 脏数据（绕过 PUT 直写非法值）→ 读回退 1440。"""
    from app import db as db_module
    from app.models import AppSetting

    _admin_token(client)
    with db_module.SessionLocal() as db:
        db.add(AppSetting(key="session_ttl_minutes", value="30"))  # 白名单外
        db.commit()
    from app.settings_store import get_session_ttl_minutes

    with db_module.SessionLocal() as db:
        assert get_session_ttl_minutes(db) == 1440


# ============ 越权 ============

def test_requires_admin(client):
    """非管理员 GET/PUT /api/settings/session 均 403。"""
    admin_token = _admin_token(client)
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alice123"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    token = _login(client, "alice", "alice123")
    assert client.get("/api/settings/session", headers=_auth(token)).status_code == 403
    assert client.put(
        "/api/settings/session", json={"session_ttl_minutes": 15}, headers=_auth(token)
    ).status_code == 403


# ============ 持久化 ============

def test_persists_across_sessions(client):
    """PUT 后重新开 session（模拟重启）读 DB 仍生效；GET 返回持久化值。"""
    token = _admin_token(client)
    client.put(
        "/api/settings/session", json={"session_ttl_minutes": 10080}, headers=_auth(token)
    )
    from app import db as db_module
    from app.settings_store import get_session_ttl_minutes

    with db_module.SessionLocal() as db:
        assert get_session_ttl_minutes(db) == 10080

    r = client.get("/api/settings/session", headers=_auth(token))
    assert r.json() == {"session_ttl_minutes": 10080}


def test_put_negative_rejected_422(client):
    """0/-1 等非正数由 schema 拦截 422（白名单外的正值才走回退语义）。"""
    token = _admin_token(client)
    r = client.put(
        "/api/settings/session", json={"session_ttl_minutes": 0}, headers=_auth(token)
    )
    assert r.status_code == 422
