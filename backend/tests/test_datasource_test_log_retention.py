"""Run48-B 数据源测试日志保留：DB 键值表覆盖 + 按 created_at 清理（只增不删治理）。

覆盖（验收清单逐条）：
- 未设置回落 config 默认 90（GET /api/settings/retention 回显）；
- PUT 写 datasource_test_log_retention_days 落 DB 持久化（新 session 仍生效）；
- 清理按保留天数删：created_at 早于 cutoff 的日志删除、窗口内保留（默认 90
  与显式配置 7 两条路径）；
- 0 = 不清理（skipped，不写自审）；
- 实际删除落 audit（action=cleanup，resource_type=datasource_test_log，
  trigger=scheduler/manual，detail 含删除数）；空清理不刷审计。

风格照 test_retention_settings.py：隔离 meta 库 + TestClient + sqlite 直改
created_at 拨时间。与 test_datasource_test_log.py（Run42-D 功能测试）分区：
本文件只测保留清理。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

RETENTION_KEY = "datasource_test_log_retention_days"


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


def _seed_datasource_and_logs(db, *, days_list: list[int], meta_db) -> int:
    """造一个数据源 + 若干条测试日志（created_at 拨到指定天数前），返回数据源 id。"""
    from app.models import DataSource, DataSourceTestLog

    ds = DataSource(name="Run48B 保留测试源", db_type="sqlite")
    db.add(ds)
    db.commit()
    ds_id = ds.id
    for i, days in enumerate(days_list):
        log = DataSourceTestLog(datasource_id=ds_id, ok=True, detail="", ip="127.0.0.1")
        db.add(log)
        db.commit()
        _backdate("datasource_test_log", meta_db, days, f"id = {log.id}")
    return ds_id


def _audit_cleanup_rows() -> list[tuple[str, str]]:
    """(action, resource_type) 列表，仅 cleanup 动作。"""
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        return [
            (r.action, r.resource_type)
            for r in db.query(AuditLog).filter(AuditLog.action == "cleanup").all()
        ]


# ============ 设置读写与回落 ============

def test_get_retention_defaults_90(client):
    """未设置时：datasource_test_log=90（config 默认），其余键保持既有默认。"""
    token = _admin_token(client)
    r = client.get("/api/settings/retention", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body[RETENTION_KEY] == 90
    # 既有键不回退：audit=90 / webhook=30 / runs、notifications=0
    assert body["audit_retention_days"] == 90
    assert body["webhook_deliveries_retention_days"] == 30
    assert body["runs_retention_days"] == 0
    assert body["notifications_retention_days"] == 0


def test_put_persists_across_sessions(client, tmp_path):
    """PUT 写新键 → GET 回显；新 session（模拟重启）仍生效；未提交键保持回落。"""
    token = _admin_token(client)
    r = client.put(
        "/api/settings/retention",
        json={RETENTION_KEY: 7},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()[RETENTION_KEY] == 7
    assert r.json()["audit_retention_days"] == 90  # 未提交的键保持回落默认

    from app import db as db_module
    from app.settings_store import get_retention_settings

    with db_module.SessionLocal() as db:
        assert get_retention_settings(db)[RETENTION_KEY] == 7

    # 审计留痕：update/setting
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        assert (
            db.query(AuditLog)
            .filter(AuditLog.action == "update", AuditLog.resource_type == "setting")
            .count()
            >= 1
        )


def test_put_negative_rejected(client):
    token = _admin_token(client)
    r = client.put("/api/settings/retention", json={RETENTION_KEY: -1}, headers=_auth(token))
    assert r.status_code == 422


# ============ 清理语义 ============

def test_cleanup_default_90_deletes_expired_keeps_fresh(client, tmp_path):
    """默认 90 天生效（不设 DB 键）：120 天前日志删、10 天前日志留。"""
    from app import db as db_module
    from app.models import DataSourceTestLog
    from app.scheduler import datasource_test_log_cleanup

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        _seed_datasource_and_logs(db, days_list=[120, 10], meta_db=meta_db)
        result = datasource_test_log_cleanup(db)  # 未设键 → 回落 config 默认 90
        db.commit()
        remaining = db.query(DataSourceTestLog).count()

    assert result == {"deleted": 1, "retention_days": 90}
    assert remaining == 1
    assert ("cleanup", "datasource_test_log") in _audit_cleanup_rows()


def test_cleanup_by_days_configured_and_audit(client, tmp_path):
    """配置 7 天：30 天前删 / 1 天前留；audit 落行（action=cleanup，detail 含删除数与 trigger）。"""
    from app import db as db_module
    from app.models import AuditLog, DataSourceTestLog
    from app.scheduler import datasource_test_log_cleanup
    from app.settings_store import set_retention_settings

    token = _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {RETENTION_KEY: 7})
        db.commit()
        _seed_datasource_and_logs(db, days_list=[30, 1], meta_db=meta_db)
        result = datasource_test_log_cleanup(db, trigger="manual")
        db.commit()
        remaining = db.query(DataSourceTestLog).count()

    assert result["deleted"] == 1
    assert result["retention_days"] == 7
    assert remaining == 1

    with db_module.SessionLocal() as db:
        rows = [
            r
            for r in db.query(AuditLog).filter(
                AuditLog.action == "cleanup", AuditLog.resource_type == "datasource_test_log"
            ).all()
        ]
    assert len(rows) == 1
    assert rows[0].detail["trigger"] == "manual"
    assert rows[0].detail["deleted"] == 1
    assert rows[0].detail["retention_days"] == 7


def test_cleanup_zero_disabled_no_audit(client, tmp_path):
    """保留天数 0 → skipped 不删任何日志，也不写自审。"""
    from app import db as db_module
    from app.models import DataSourceTestLog
    from app.scheduler import datasource_test_log_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {RETENTION_KEY: 0})
        db.commit()
        _seed_datasource_and_logs(db, days_list=[200], meta_db=meta_db)
        result = datasource_test_log_cleanup(db)
        db.commit()
        remaining = db.query(DataSourceTestLog).count()

    assert result["skipped"] is True
    assert remaining == 1
    assert ("cleanup", "datasource_test_log") not in _audit_cleanup_rows()


def test_cleanup_empty_no_audit(client, tmp_path):
    """无超期日志 → deleted=0，不刷审计（空清理不污染审计日志）。"""
    from app import db as db_module
    from app.scheduler import datasource_test_log_cleanup
    from app.settings_store import set_retention_settings

    _admin_token(client)
    meta_db = tmp_path / "meta.db"
    with db_module.SessionLocal() as db:
        set_retention_settings(db, {RETENTION_KEY: 7})
        db.commit()
        _seed_datasource_and_logs(db, days_list=[1], meta_db=meta_db)
        result = datasource_test_log_cleanup(db)
        db.commit()

    assert result == {"deleted": 0, "retention_days": 7}
    assert ("cleanup", "datasource_test_log") not in _audit_cleanup_rows()
