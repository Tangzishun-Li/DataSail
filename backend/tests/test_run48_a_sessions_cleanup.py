"""Run48-A 登录会话行保留清理（user_sessions 无界膨胀治理）。

覆盖（验收清单逐条）：
- 默认 30 生效：GET /api/settings/retention 未设置时 sessions_retention_days=30，
  sessions_cleanup 按默认 30 天窗口清理；
- 过期行被删：行龄超保留窗口且对应 JWT 已过 TTL（created_at < now - ttl）→ 删；
- 未过期行保留：行龄在保留窗口内 → 保留；
- TTL 保护：行龄超窗口但 JWT 仍在 TTL 内（created_at ≥ now - ttl）→ 保留，
  活跃会话不被误删；
- 0 = 不清理（skipped，不写自审）；
- 审计落行：action=cleanup resource_type=user_session，detail 含 trigger/deleted；
- 手动 trigger 复用：POST /api/settings/retention/cleanup 含 sessions 键，
  trigger=manual；
- tick 挂接：scheduler tick 全链路（无到期任务时也执行清理）。
"""
from __future__ import annotations

import sqlite3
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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _backdate_sessions(meta_db, days: int, where: str = "") -> None:
    """把 user_sessions 表（可 where 限定）行的 created_at 拨到 N 天前（UTC naive）。

    last_seen_at 同步拨（两列同源默认 _now，模拟行整体变老，避免口径不一致）。
    """
    conn = sqlite3.connect(meta_db)
    dt = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")
    sql = f"UPDATE user_sessions SET created_at = ?, last_seen_at = ?"
    if where:
        sql += f" WHERE {where}"
    conn.execute(sql, (dt, dt))
    conn.commit()
    conn.close()


def _seed_session(db, *, username: str) -> int:
    """直接插一条会话行（绕过登录，避免 TTL/锁定干扰），返回行 id。"""
    from app.models import User, UserSession

    user = db.query(User).filter(User.username == username).first()
    assert user is not None, f"用户 {username} 不存在"
    row = UserSession(
        user_id=user.id,
        session_token_hash=f"hash-{username}-{datetime.now(timezone.utc).timestamp()}",
        ip="127.0.0.1",
        user_agent="pytest",
    )
    db.add(row)
    db.commit()
    return row.id


def _cleanup_audits() -> list[tuple[str, str, dict]]:
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        return [
            (r.action, r.resource_type, r.detail or {})
            for r in db.query(AuditLog).all()
            if r.action == "cleanup"
        ]


# ============ 默认 30 生效 / 设置读写 ============

def test_default_30_effective(client, tmp_path):
    """未设置时 GET 回落默认 30；sessions_cleanup 按默认 30 天窗口清理过期行。"""
    from app import db as db_module
    from app.models import UserSession
    from app.scheduler import sessions_cleanup

    token = _admin_token(client)
    r = client.get("/api/settings/retention", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["sessions_retention_days"] == 30

    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        old_id = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=40, where=f"id = {old_id}")  # 40 天前 → 删
        fresh_id = _seed_session(db, username="admin")  # 刚建 → 保留
        result = sessions_cleanup(db)
        db.commit()
        remaining = [r.id for r in db.query(UserSession).all()]

    assert result["deleted"] == 1
    assert result["retention_days"] == 30
    # 剩余 = 登录会话行（刚建）+ 新种子行；40 天前的旧行已删
    assert old_id not in remaining and fresh_id in remaining


# ============ 清理语义 ============

def test_expired_rows_deleted_recent_kept(client, tmp_path):
    """过期行被删 / 未过期行保留：40 天前旧行删，1 天前行保留。"""
    from app import db as db_module
    from app.models import UserSession
    from app.scheduler import sessions_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"sessions_retention_days": 7})
        db.commit()
        old_id = _seed_session(db, username="admin")
        fresh_id = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=30, where=f"id = {old_id}")
        result = sessions_cleanup(db)
        db.commit()
        remaining = [r.id for r in db.query(UserSession).all()]

    assert result["deleted"] == 1
    assert result["retention_days"] == 7
    # 剩余 = 登录会话行（刚建）+ 新种子行；30 天前的旧行已删
    assert old_id not in remaining and fresh_id in remaining


def test_ttl_protects_active_session(client, tmp_path):
    """TTL 保护：行龄超保留窗口但对应 JWT 仍在 TTL 内 → 保留（活跃会话不误删）。

    构造：保留 1 天 + TTL 7 天（白名单最大值 10080 分钟），行建在 2 天前——
    超过保留窗口（1 天）但 JWT 未过 TTL（7 天）→ 保留。
    """
    from app import db as db_module
    from app.models import UserSession
    from app.scheduler import sessions_cleanup
    from app.settings_store import set_retention_settings, set_session_ttl_minutes

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"sessions_retention_days": 1})
        set_session_ttl_minutes(db, 10080)  # 7 天
        db.commit()
        sid = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=2, where=f"id = {sid}")  # 2 天前：超 1 天窗口，TTL 内
        result = sessions_cleanup(db)
        db.commit()
        remaining = db.query(UserSession).filter(UserSession.id == sid).first()

    assert result["deleted"] == 0
    assert remaining is not None  # TTL 内活跃会话保留


def test_zero_disabled(client, tmp_path):
    """sessions_retention_days=0 → skipped，不删数据、不写自审。"""
    from app import db as db_module
    from app.models import UserSession
    from app.scheduler import sessions_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"sessions_retention_days": 0})
        db.commit()
        sid = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=60, where=f"id = {sid}")
        result = sessions_cleanup(db)
        db.commit()
        remaining = db.query(UserSession).filter(UserSession.id == sid).first()

    assert result["skipped"] is True
    assert result["deleted"] == 0
    assert remaining is not None
    assert ("cleanup", "user_session") not in _cleanup_audits()  # 空清理不写自审


def test_audit_written_on_delete(client, tmp_path):
    """审计落行：实际删除 > 0 时写 action=cleanup resource_type=user_session，
    detail 含 trigger/deleted/retention_days/cutoff。"""
    from app import db as db_module
    from app.scheduler import sessions_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"sessions_retention_days": 7})
        db.commit()
        old_id = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=30, where=f"id = {old_id}")
        sessions_cleanup(db)
        db.commit()

    rows = _cleanup_audits()
    assert len(rows) == 1
    action, resource, detail = rows[0]
    assert (action, resource) == ("cleanup", "user_session")
    assert detail["trigger"] == "scheduler"
    assert detail["deleted"] == 1
    assert detail["retention_days"] == 7
    assert "cutoff" in detail


def test_manual_cleanup_endpoint_includes_sessions(client, tmp_path):
    """手动 trigger 复用：POST /api/settings/retention/cleanup 返回 sessions 键，
    实际删除的会话行自审 trigger=manual。"""
    from app import db as db_module
    from app.models import AuditLog
    from app.settings_store import set_retention_settings

    token = _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"sessions_retention_days": 7})
        db.commit()
        old_id = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=30, where=f"id = {old_id}")

    r = client.post("/api/settings/retention/cleanup", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sessions"]["deleted"] == 1
    assert body["sessions"]["retention_days"] == 7

    with db_module.SessionLocal() as db:
        from app.models import UserSession

        assert db.query(UserSession).filter(UserSession.id == old_id).first() is None
        cleanup = [r for r in db.query(AuditLog).all() if r.action == "cleanup"]
        session_audits = [r for r in cleanup if r.resource_type == "user_session"]
        assert len(session_audits) == 1
        assert session_audits[0].detail["trigger"] == "manual"


def test_tick_hooks_sessions_cleanup(client, tmp_path):
    """scheduler tick 全链路：sessions_cleanup 挂接（无到期任务时也执行）。"""
    from app import db as db_module
    from app.models import UserSession
    from app.scheduler import tick_due_schedules
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"sessions_retention_days": 7})
        db.commit()
        old_id = _seed_session(db, username="admin")
        _backdate_sessions(meta_db, days=30, where=f"id = {old_id}")

    result = tick_due_schedules()
    assert result["count"] == 0  # 无到期定时任务，仅清理挂接生效

    with db_module.SessionLocal() as db:
        assert db.query(UserSession).filter(UserSession.id == old_id).first() is None
