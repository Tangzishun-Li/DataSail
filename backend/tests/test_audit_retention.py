"""U1 审计日志保留清理：audit_logs 只增不减 → scheduler tick 按保留天数删除旧记录。

覆盖：
- 仅删除 retention 天数前的记录，近期保留（含 tick 全链路挂接）；
- audit_retention_days=0 时不清理（默认 90，env 可覆盖）；
- 实际删除时写一条 self-audit（trigger/deleted/retention_days），
  空清理（deleted=0）不写——避免每 30s tick 空转把审计表越清越多；
- 幂等：重复清理 deleted=0，自审不重复落；
- 异常不阻断：自审写库抛错时 cleanup 吞掉异常、tick 可继续 commit。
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


def _make_flow(client, token: str, name: str = "U1 流程") -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": _constant_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _constant_dsl() -> dict:
    """无需数据源的常量 DSL（建流程即可，不执行）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _backdate_audit(meta_db, days: int) -> None:
    """把所有现有审计记录拨到 N 天前（UTC naive，与 DB 列口径一致）。"""
    conn = sqlite3.connect(meta_db)
    dt = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn.execute("UPDATE audit_logs SET created_at = ?", (dt,))
    conn.commit()
    conn.close()


def _audit_rows() -> list:
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        return db.query(AuditLog).order_by(AuditLog.id).all()


def _audit_count() -> int:
    return len(_audit_rows())


# ============ 清理语义 ============

def test_cleanup_deletes_only_expired(client, tmp_path, monkeypatch):
    """30 天前的旧记录被删、近期记录保留，且删除动作自身落一条自审。"""
    from app import db as db_module
    from app.config import settings
    from app.scheduler import audit_cleanup

    monkeypatch.setattr(settings, "audit_retention_days", 7)
    meta_db = tmp_path / "meta.db"

    # 旧记录：admin 首次登录留痕 → 拨到 30 天前
    token = _admin_token(client)
    _backdate_audit(meta_db, days=30)

    # 近期记录：再次登录 + 建流程
    _admin_token(client)
    _make_flow(client, token, "近期流程")

    with db_module.SessionLocal() as db:
        result = audit_cleanup(db)
        db.commit()

    assert result["deleted"] == 1  # 仅 30 天前那条登录记录
    rows = _audit_rows()
    actions = [(r.action, r.resource_type) for r in rows]
    assert ("login", "auth") in actions  # 近期的登录保留
    assert ("create", "flow") in actions  # 近期的建流程保留
    cleanup_rows = [r for r in rows if r.action == "cleanup"]
    assert len(cleanup_rows) == 1
    # 自审内容：谁触发 / 删了多少 / 保留天数 / 截止时间；系统行为（user_id 空 + username=system）
    d = cleanup_rows[0].detail
    assert d["trigger"] == "scheduler"
    assert d["deleted"] == 1
    assert d["retention_days"] == 7
    assert d["username"] == "system"
    assert cleanup_rows[0].user_id is None
    # 自审本身是最近写入的（不会被自己这轮删掉）
    assert cleanup_rows[0].id == max(r.id for r in rows)


def test_cleanup_retention_zero_disabled(client, tmp_path, monkeypatch):
    """audit_retention_days=0 → 不清理、不写自审。"""
    from app import db as db_module
    from app.config import settings
    from app.scheduler import audit_cleanup

    monkeypatch.setattr(settings, "audit_retention_days", 0)
    meta_db = tmp_path / "meta.db"

    token = _admin_token(client)
    _backdate_audit(meta_db, days=30)
    _make_flow(client, token, "近期流程")

    with db_module.SessionLocal() as db:
        result = audit_cleanup(db)
        db.commit()

    assert result["skipped"] is True
    rows = _audit_rows()
    assert len(rows) == 2  # 一条未删
    assert all(r.action != "cleanup" for r in rows)


def test_cleanup_idempotent_no_audit_spam(client, tmp_path, monkeypatch):
    """重复清理 deleted=0，且空清理不写自审（防每 30s tick 把审计表越清越多）。"""
    from app import db as db_module
    from app.config import settings
    from app.scheduler import audit_cleanup

    monkeypatch.setattr(settings, "audit_retention_days", 7)
    meta_db = tmp_path / "meta.db"

    _admin_token(client)
    _backdate_audit(meta_db, days=30)

    with db_module.SessionLocal() as db:
        first = audit_cleanup(db)
        db.commit()
        second = audit_cleanup(db)
        db.commit()

    assert first["deleted"] == 1
    assert second["deleted"] == 0
    cleanup_rows = [r for r in _audit_rows() if r.action == "cleanup"]
    assert len(cleanup_rows) == 1  # 只有首次实际删除时写了一条


def test_cleanup_via_scheduler_tick(client, tmp_path, monkeypatch):
    """tick_due_schedules 全链路：无到期任务时清理挂接照常生效。"""
    from app.config import settings
    from app.scheduler import tick_due_schedules

    monkeypatch.setattr(settings, "audit_retention_days", 7)
    meta_db = tmp_path / "meta.db"

    token = _admin_token(client)
    _backdate_audit(meta_db, days=30)
    _make_flow(client, token, "近期流程")

    result = tick_due_schedules()
    assert result["count"] == 0  # 无到期定时任务

    rows = _audit_rows()
    actions = [(r.action, r.resource_type) for r in rows]
    # 唯一一条 30 天前的登录记录被删；近期建流程记录保留
    assert ("login", "auth") not in actions
    assert ("create", "flow") in actions
    cleanup_rows = [r for r in rows if r.action == "cleanup"]
    assert len(cleanup_rows) == 1
    assert cleanup_rows[0].detail["deleted"] == 1


def test_cleanup_exception_not_blocking(client, tmp_path, monkeypatch):
    """自审写库抛错 → 吞掉异常返回 error，tick 仍可 commit（异常不阻断）。"""
    import app.audit as audit_mod
    from app import db as db_module
    from app.config import settings
    from app.scheduler import audit_cleanup

    monkeypatch.setattr(settings, "audit_retention_days", 7)
    meta_db = tmp_path / "meta.db"

    _admin_token(client)
    _backdate_audit(meta_db, days=30)

    def _boom(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(audit_mod, "write_audit", _boom)

    with db_module.SessionLocal() as db:
        result = audit_cleanup(db)
        db.commit()  # 异常已被吞掉，调用方（tick）可正常 commit

    assert result["error"] == "audit write failed"
    assert _audit_count() == 0  # 旧记录已删；自审失败所以没有新记录


# ============ 配置 ============

def test_audit_retention_config_default_and_env(monkeypatch):
    """默认 90 天；DATASAIL_AUDIT_RETENTION_DAYS 环境变量可覆盖（含 0 = 不清理）。"""
    from app.config import Settings, settings

    assert settings.audit_retention_days == 90

    monkeypatch.setenv("DATASAIL_AUDIT_RETENTION_DAYS", "0")
    assert Settings().audit_retention_days == 0

    monkeypatch.setenv("DATASAIL_AUDIT_RETENTION_DAYS", "30")
    assert Settings().audit_retention_days == 30
