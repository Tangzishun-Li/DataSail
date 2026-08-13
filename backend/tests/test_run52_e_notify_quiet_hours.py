"""Run52-E 通知免打扰时段——用户级夜间免打扰，失败通知永不静默。

覆盖（对照任务卡验收）：
1) 默认无偏好：成功类与失败类通知全部照常落库（行为不变）；
2) 时段内（覆盖当前时刻）：成功类通知跳过（不落库），失败类通知仍落库；
3) 时段外：成功类通知照常落库（正常行为）；
4) 跨午夜边界 start>end（22:00-07:00）：23:00 / 03:00 在时段内，12:00 在时段外
   （in_quiet_hours 注入固定时刻，两例覆盖）；
5) API：PUT/GET 往返 + 都 null 清除恢复默认；
6) 校验：start==end 422 / 只传一个 422 / 越界 1440 与 -1 422；
7) 越权：未登录 GET/PUT → 401；端点无路径参数，管理员不可代改他人；
8) 审计：update_notify_preferences 只记动作与用户名，detail 不含偏好值。
"""
from __future__ import annotations

from datetime import datetime, timezone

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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(client, admin_token: str, username: str) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": username, "password": "pass123456"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _notify_count(client, token: str, kind: str | None = None) -> int:
    r = client.get("/api/notifications", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    if kind is None:
        return len(items)
    return sum(1 for n in items if n["kind"] == kind)


def _set_prefs(client, token: str, start: int | None, end: int | None) -> dict:
    r = client.put(
        "/api/me/notify-preferences",
        json={"quiet_start_min": start, "quiet_end_min": end},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _session():
    from app.db import SessionLocal

    return SessionLocal()


def _current_local_min() -> int:
    """当前部署时区（Asia/Shanghai）分钟数——与 notify._QUIET_TZ 同口径。"""
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    return now.hour * 60 + now.minute


def _create_notification(db, user_id: int, kind: str) -> None:
    from app.notify import create_notification

    create_notification(db, user_id=user_id, kind=kind, title=f"test-{kind}", body="")
    db.commit()


# ---------- 1. 默认无偏好：全部照常落库 ----------

def test_default_no_prefs_notifications_all_land(client):
    """默认无偏好 = 免打扰关闭：成功类与失败类通知都照常落库（行为不变）。"""
    token = _login(client)
    with _session() as db:
        from app.models import User

        uid = db.query(User).filter(User.username == "admin").first().id
        _create_notification(db, uid, "schedule_succeeded")
        _create_notification(db, uid, "schedule_failed")
    assert _notify_count(client, token, "schedule_succeeded") == 1
    assert _notify_count(client, token, "schedule_failed") == 1


# ---------- 2. 时段内：成功跳过、失败落库 ----------

def test_quiet_hours_success_suppressed_failure_lands(client):
    """免打扰开启且当前时刻在时段内：成功类通知被静默（不落库），失败类仍落库。"""
    token = _login(client)
    now_min = _current_local_min()
    _set_prefs(client, token, (now_min - 30) % 1440, (now_min + 30) % 1440)

    with _session() as db:
        from app.models import User

        uid = db.query(User).filter(User.username == "admin").first().id
        _create_notification(db, uid, "schedule_succeeded")
        _create_notification(db, uid, "schedule_failed")
    assert _notify_count(client, token, "schedule_succeeded") == 0
    assert _notify_count(client, token, "schedule_failed") == 1


# ---------- 3. 时段外：正常 ----------

def test_outside_quiet_hours_normal(client):
    """免打扰开启但当前时刻在时段外：成功类通知照常落库（正常行为）。"""
    token = _login(client)
    now_min = _current_local_min()
    _set_prefs(client, token, (now_min + 60) % 1440, (now_min + 90) % 1440)

    with _session() as db:
        from app.models import User

        uid = db.query(User).filter(User.username == "admin").first().id
        _create_notification(db, uid, "schedule_succeeded")
    assert _notify_count(client, token, "schedule_succeeded") == 1


# ---------- 4. 跨午夜边界 start>end ----------

def test_cross_midnight_quiet_hours(client):
    """22:00-07:00 跨午夜：23:00 与 03:00 均在时段内，12:00 在时段外。"""
    token = _login(client)
    _set_prefs(client, token, 22 * 60, 7 * 60)

    from app.db import SessionLocal
    from app.models import User
    from app.notify import in_quiet_hours

    def _at(hour_utc: int, minute_utc: int = 0) -> datetime:
        return datetime(2026, 8, 13, hour_utc, minute_utc, tzinfo=timezone.utc)

    with SessionLocal() as db:
        uid = db.query(User).filter(User.username == "admin").first().id
        # 23:00 本地 = 15:00 UTC（在 [22:00, 24:00) 段内）
        assert in_quiet_hours(db, uid, now=_at(15)) is True
        # 03:00 本地 = 19:00 UTC（在 [00:00, 07:00) 段内）
        assert in_quiet_hours(db, uid, now=_at(19)) is True
        # 12:00 本地 = 04:00 UTC（两段都不覆盖）
        assert in_quiet_hours(db, uid, now=_at(4)) is False
        # 边界：22:00 本地 = 14:00 UTC（起点含）；07:00 本地 = 23:00 UTC（终点不含）
        assert in_quiet_hours(db, uid, now=_at(14)) is True
        assert in_quiet_hours(db, uid, now=_at(23)) is False


def test_cross_midnight_end_to_start_not_midnight(client):
    """非跨午夜 start<end（09:00-17:00）：12:00 在内、07:00 在外（对照例）。"""
    token = _login(client)
    _set_prefs(client, token, 9 * 60, 17 * 60)

    from app.db import SessionLocal
    from app.models import User
    from app.notify import in_quiet_hours

    with SessionLocal() as db:
        uid = db.query(User).filter(User.username == "admin").first().id
        assert in_quiet_hours(db, uid, now=datetime(2026, 8, 13, 4, tzinfo=timezone.utc)) is True  # 12:00 本地
        assert in_quiet_hours(db, uid, now=datetime(2026, 8, 13, 23, tzinfo=timezone.utc)) is False  # 07:00 本地


# ---------- 5. API 往返 + 清除恢复 ----------

def test_api_put_get_roundtrip_and_clear(client):
    """PUT 保存 → GET 回读一致；都 null = 关闭，清除后 GET 全 null（恢复默认）。"""
    token = _login(client)
    r = client.get("/api/me/notify-preferences", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"quiet_start_min": None, "quiet_end_min": None}

    got = _set_prefs(client, token, 1320, 420)
    assert got == {"quiet_start_min": 1320, "quiet_end_min": 420}
    r = client.get("/api/me/notify-preferences", headers=_auth(token))
    assert r.json() == {"quiet_start_min": 1320, "quiet_end_min": 420}

    got = _set_prefs(client, token, None, None)
    assert got == {"quiet_start_min": None, "quiet_end_min": None}
    r = client.get("/api/me/notify-preferences", headers=_auth(token))
    assert r.json() == {"quiet_start_min": None, "quiet_end_min": None}


# ---------- 6. 校验 422 ----------

def test_api_validation_422(client):
    """start==end 422；只传一个 422；越界（1440 / -1）422。"""
    token = _login(client)
    cases = [
        {"quiet_start_min": 600, "quiet_end_min": 600},  # 起止相同
        {"quiet_start_min": 600},  # 只传起点
        {"quiet_end_min": 600},  # 只传终点
        {"quiet_start_min": 1440, "quiet_end_min": 0},  # 越界上
        {"quiet_start_min": -1, "quiet_end_min": 0},  # 越界下
    ]
    for body in cases:
        r = client.put("/api/me/notify-preferences", json=body, headers=_auth(token))
        assert r.status_code == 422, (body, r.text)
    # 校验失败不落库：偏好保持未设置
    r = client.get("/api/me/notify-preferences", headers=_auth(token))
    assert r.json() == {"quiet_start_min": None, "quiet_end_min": None}


# ---------- 7. 越权 401 ----------

def test_api_requires_auth(client):
    """未登录：GET / PUT /api/me/notify-preferences → 401。"""
    assert client.get("/api/me/notify-preferences").status_code == 401
    r = client.put(
        "/api/me/notify-preferences",
        json={"quiet_start_min": 1320, "quiet_end_min": 420},
    )
    assert r.status_code == 401


def test_admin_cannot_change_others(client):
    """仅本人可写：端点无路径参数，管理员也无法代改他人偏好（bob 的偏好不受 admin 影响）。"""
    admin_token = _login(client)
    bob_token = _create_user(client, admin_token, "bob52e")
    _set_prefs(client, bob_token, 1320, 420)

    # admin 的 PUT 只作用于 admin 自己
    _set_prefs(client, admin_token, 540, 1020)
    r = client.get("/api/me/notify-preferences", headers=_auth(bob_token))
    assert r.json() == {"quiet_start_min": 1320, "quiet_end_min": 420}


# ---------- 8. 审计不记偏好值 ----------

def test_audit_no_preference_values(client):
    """审计 update_notify_preferences：detail 只含用户名，不落偏好值。"""
    token = _login(client)
    _set_prefs(client, token, 1320, 420)

    r = client.get(
        "/api/admin/audit-logs?action=update_notify_preferences",
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    rows = r.json()["items"]
    assert len(rows) == 1
    d = rows[0]["detail"]
    assert d["username"] == "admin"
    assert "quiet_start_min" not in d
    assert "quiet_end_min" not in d


# ---------- 9. 存量库迁移：补列 + 旧行 NULL + 幂等 ----------

def test_migration_adds_quiet_columns(tmp_path, monkeypatch):
    """旧 schema 库（无 quiet_* 列）→ _migrate_columns 补列，旧行 NULL = 免打扰关闭。"""
    import sqlite3

    from app import db as db_module

    meta_db = tmp_path / "old.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username VARCHAR(64) NOT NULL,
            password_hash VARCHAR(256) NOT NULL,
            is_admin BOOLEAN NOT NULL DEFAULT 0,
            is_active BOOLEAN NOT NULL DEFAULT 1,
            created_at DATETIME
        );
        INSERT INTO users (username, password_hash) VALUES ('old_admin', 'x');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    db_module.configure(f"sqlite:///{meta_db}")
    db_module._migrate_columns()
    db_module._migrate_columns()  # 幂等：第二次执行不报错

    conn = sqlite3.connect(meta_db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert "quiet_start_min" in cols, cols
    assert "quiet_end_min" in cols, cols
    row = conn.execute("SELECT quiet_start_min, quiet_end_min FROM users WHERE id = 1").fetchone()
    assert row == (None, None)  # 旧行 NULL = 免打扰关闭（行为不变）
    conn.close()
