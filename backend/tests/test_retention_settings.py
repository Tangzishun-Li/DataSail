"""Run22-B 数据保留策略：DB 键值表覆盖 + 三类清理（runs/notifications/audit）。

覆盖（验收清单逐条）：
- 设置读写：GET 未设置回落到默认（audit=90 config 默认 / runs=0 / notifications=0）；
  PUT 部分更新落 DB，重新开 session 仍生效（模拟重启持久化）；负值 422；非管理员 403；
- 清理按天数删：flow_runs 只删终态（running 在飞保留）、notifications 按创建时间删；
- 0 = 不清理（skipped，不写自审）；
- 清理端点（手动触发 trigger=manual）与 scheduler tick 全链路挂接；
- DB 覆盖优先于 env（audit env=90 但 DB 设 7 → 按 7 清理）。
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


def _backdate(table: str, meta_db, days: int, where: str = "") -> None:
    """把指定表所有（或 where 限定）行的 created_at 拨到 N 天前（UTC naive）。"""
    conn = sqlite3.connect(meta_db)
    dt = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")
    sql = f"UPDATE {table} SET created_at = ?"
    if where:
        sql += f" WHERE {where}"
    conn.execute(sql, (dt,))
    conn.commit()
    conn.close()


def _seed_run(db, *, status: str, days: int, meta_db, flow_id: int | None = None) -> int:
    """直接插一条 flow_runs（避免 record_run 的 SSE 发布副作用），再拨时间。"""
    from app.models import FlowRun

    run = FlowRun(
        flow_id=flow_id,
        version="draft",
        source="debug",
        status=status,
        duration_ms=0,
        error="",
        row_count=0,
        params_keys=[],
    )
    db.add(run)
    db.commit()
    run_id = run.id
    _backdate("flow_runs", meta_db, days, f"id = {run_id}")
    return run_id


def _seed_notification(db, *, kind: str, days: int, meta_db) -> int:
    from app.models import Notification, User

    admin = db.query(User).filter(User.is_admin.is_(True)).first()
    n = Notification(user_id=admin.id, kind=kind, title=f"测试通知-{kind}", body="")
    db.add(n)
    db.commit()
    n_id = n.id
    _backdate("notifications", meta_db, days, f"id = {n_id}")
    return n_id


def _audit_actions() -> list[tuple[str, str]]:
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        return [(r.action, r.resource_type) for r in db.query(AuditLog).all()]


# ============ 设置读写与回落 ============

def test_get_retention_falls_back_to_defaults(client):
    """未设置时：audit=90（config/env 默认），webhook=30（config/env 默认），
    sessions=30（Run48-A 默认），datasource_test_log=90（Run48-B config/env 默认），
    runs/notifications=0（不清理）。"""
    token = _admin_token(client)
    r = client.get("/api/settings/retention", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "runs_retention_days": 0,
        "notifications_retention_days": 0,
        "audit_retention_days": 90,
        # Run40-F：webhook 投递记录保留（Run47-C：未设置回落 config 默认 30，0 = 不清理）
        "webhook_deliveries_retention_days": 30,
        # Run48-A：登录会话行保留（未设置默认 30，0 = 不清理）
        "sessions_retention_days": 30,
        # Run48-B：数据源测试日志保留（未设置回落 config 默认 90，0 = 不清理）
        "datasource_test_log_retention_days": 90,
    }


def test_put_update_and_persist_across_sessions(client, tmp_path):
    """PUT 部分更新 → GET 反映；重新开 session（模拟重启）仍生效。"""
    token = _admin_token(client)
    r = client.put(
        "/api/settings/retention",
        json={"runs_retention_days": 30, "notifications_retention_days": 7},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["runs_retention_days"] == 30
    assert r.json()["notifications_retention_days"] == 7
    assert r.json()["audit_retention_days"] == 90  # 未提交的键保持回落默认

    # 新 session（模拟进程重启）读 DB 键值表
    from app import db as db_module
    from app.settings_store import get_retention_settings

    with db_module.SessionLocal() as db:
        assert get_retention_settings(db)["runs_retention_days"] == 30

    # 审计留痕：update/setting 且含最终值
    assert ("update", "setting") in _audit_actions()


def test_put_partial_update_only_touches_submitted(client):
    token = _admin_token(client)
    client.put("/api/settings/retention", json={"audit_retention_days": 180}, headers=_auth(token))
    r = client.put("/api/settings/retention", json={"runs_retention_days": 15}, headers=_auth(token))
    body = r.json()
    assert body["runs_retention_days"] == 15
    assert body["audit_retention_days"] == 180  # 未被覆盖
    assert body["notifications_retention_days"] == 0


def test_put_negative_rejected(client):
    token = _admin_token(client)
    r = client.put(
        "/api/settings/retention",
        json={"runs_retention_days": -1},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_retention_requires_admin(client):
    """非管理员 403（系统级数据策略，同审计日志口径）。"""
    admin_token = _admin_token(client)
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alice123"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    token = _login(client, "alice", "alice123")
    assert client.get("/api/settings/retention", headers=_auth(token)).status_code == 403
    assert client.put(
        "/api/settings/retention", json={"runs_retention_days": 1}, headers=_auth(token)
    ).status_code == 403
    assert client.post("/api/settings/retention/cleanup", headers=_auth(token)).status_code == 403


# ============ 清理语义 ============

def test_runs_cleanup_deletes_finished_keeps_running(client, tmp_path):
    """只删终态：running 在飞行即使超期也保留；终态超期删除、近期保留。"""
    from app import db as db_module
    from app.models import FlowRun
    from app.scheduler import runs_cleanup
    from app.settings_store import set_retention_settings

    token = _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"runs_retention_days": 7})
        db.commit()
        _seed_run(db, status="running", days=30, meta_db=meta_db)   # 在飞 30 天前 → 保留
        _seed_run(db, status="ok", days=30, meta_db=meta_db)        # 终态 30 天前 → 删
        _seed_run(db, status="error", days=30, meta_db=meta_db)     # 终态 30 天前 → 删
        _seed_run(db, status="cancelled", days=30, meta_db=meta_db)  # 终态 30 天前 → 删
        _seed_run(db, status="ok", days=1, meta_db=meta_db)         # 近期 → 保留
        result = runs_cleanup(db)
        db.commit()
        remaining = [r.status for r in db.query(FlowRun).all()]

    assert result["deleted"] == 3
    assert result["retention_days"] == 7
    assert sorted(remaining) == ["ok", "running"]  # running 在飞 + 近期 ok
    # 自审：cleanup/flow_run，trigger=scheduler
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = [r for r in db.query(AuditLog).all() if r.action == "cleanup"]
    assert len(rows) == 1
    assert rows[0].resource_type == "flow_run"
    assert rows[0].detail["trigger"] == "scheduler"
    assert rows[0].detail["deleted"] == 3


def test_notifications_cleanup_by_days(client, tmp_path):
    from app import db as db_module
    from app.models import Notification
    from app.scheduler import notifications_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"notifications_retention_days": 7})
        db.commit()
        _seed_notification(db, kind="run_failed", days=30, meta_db=meta_db)
        _seed_notification(db, kind="key_expiring", days=1, meta_db=meta_db)
        result = notifications_cleanup(db)
        db.commit()
        remaining = db.query(Notification).all()

    assert result["deleted"] == 1
    assert [n.kind for n in remaining] == ["key_expiring"]


def test_cleanup_zero_disabled(client, tmp_path):
    """保留天数 0 → 三类全部 skipped，不删任何数据。"""
    from app import db as db_module
    from app.models import FlowRun, Notification
    from app.scheduler import audit_cleanup, notifications_cleanup, runs_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        # 显式设 0（runs/notifications 默认即 0；audit 默认 90 需覆盖为 0 才跳过）
        set_retention_settings(
            db,
            {
                "runs_retention_days": 0,
                "notifications_retention_days": 0,
                "audit_retention_days": 0,
            },
        )
        db.commit()
        _seed_run(db, status="ok", days=30, meta_db=meta_db)
        _seed_notification(db, kind="run_failed", days=30, meta_db=meta_db)

    with db_module.SessionLocal() as db:
        assert runs_cleanup(db)["skipped"] is True
        assert notifications_cleanup(db)["skipped"] is True
        assert audit_cleanup(db)["skipped"] is True
        db.commit()
        run_count = db.query(FlowRun).count()
        notif_count = db.query(Notification).count()

    assert run_count == 1 and notif_count == 1
    assert ("cleanup", "flow_run") not in _audit_actions()  # 空清理不写自审


def test_manual_cleanup_endpoint(client, tmp_path):
    """POST /api/settings/retention/cleanup：按当前策略立即清理，trigger=manual。"""
    from app import db as db_module
    from app.models import AuditLog, FlowRun, Notification
    from app.settings_store import set_retention_settings

    token = _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"runs_retention_days": 7, "notifications_retention_days": 7})
        db.commit()
        _seed_run(db, status="ok", days=30, meta_db=meta_db)
        _seed_run(db, status="running", days=30, meta_db=meta_db)
        _seed_notification(db, kind="run_failed", days=30, meta_db=meta_db)

    r = client.post("/api/settings/retention/cleanup", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["runs"]["deleted"] == 1
    assert body["runs"]["retention_days"] == 7
    assert body["notifications"]["deleted"] == 1
    assert body["audit"]["deleted"] == 0  # 审计无超期（刚写入）

    with db_module.SessionLocal() as db:
        assert db.query(FlowRun).count() == 1  # 只剩 running
        assert db.query(Notification).count() == 0
        cleanup = [r for r in db.query(AuditLog).all() if r.action == "cleanup"]
        triggers = {r.detail.get("trigger") for r in cleanup if r.resource_type == "flow_run"}
        # 手动触发写 trigger=manual；端点本身再补一条 setting 级审计
        assert triggers == {"manual"}
        assert any(r.resource_type == "setting" for r in cleanup)


def test_tick_hooks_all_cleanups(client, tmp_path):
    """scheduler tick 全链路：三类清理全部挂接（无到期任务时也执行）。"""
    from app import db as db_module
    from app.models import FlowRun, Notification
    from app.scheduler import tick_due_schedules
    from app.settings_store import set_retention_settings

    token = _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(
            db,
            {
                "runs_retention_days": 7,
                "notifications_retention_days": 7,
                "audit_retention_days": 7,
            },
        )
        db.commit()
        _seed_run(db, status="ok", days=30, meta_db=meta_db)
        _seed_notification(db, kind="run_failed", days=30, meta_db=meta_db)

    result = tick_due_schedules()
    assert result["count"] == 0  # 无到期定时任务，仅清理挂接生效

    with db_module.SessionLocal() as db:
        assert db.query(FlowRun).count() == 0
        assert db.query(Notification).count() == 0


# ============ DB 覆盖优先于 env ============

def test_db_override_beats_env_for_audit(client, tmp_path, monkeypatch):
    """audit env=90 但 DB 覆盖 7 → 清理按 7 执行（运行时覆盖优先于 env 只读 config）。"""
    from app import db as db_module
    from app.models import AuditLog
    from app.scheduler import audit_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    _backdate("audit_logs", meta_db, days=30)  # 拨 30 天前（仅登录一条）

    with db_module.SessionLocal() as db:
        set_retention_settings(db, {"audit_retention_days": 7})
        db.commit()
        result = audit_cleanup(db)
        db.commit()

    assert result["retention_days"] == 7
    assert result["deleted"] == 1  # env 90 天的话这条 30 天前的不会被删
    with db_module.SessionLocal() as db:
        assert db.query(AuditLog).count() == 1  # 只剩自审（最近写入）
