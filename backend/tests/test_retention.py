"""Q2 数据保留：每日一次自动清理（运行历史 / 过期分享）+ 可配置 retention_days。

覆盖：
- 窗口内不删（运行历史 + 未过期分享）；
- 窗口外删运行历史（早于保留窗口即删，keep_recent 手动语义不叠加）；
- 过期分享删除（expires_at < now 过期即可删；无过期时间的以窗口兜底）；
- audit 落 retention 记录（action="retention"，flow_run / flow_share，数量）；
- 每日一次幂等（同一天第二次调用不重复删，audit 判重）；
- 配置 0 不清理（DATASAIL_DATA_RETENTION_DAYS=0）；
- 清理异常不阻断 tick 其它任务（try/except 只记日志）。
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.models import AuditLog
from app.scheduler import (
    RETENTION_AUDIT_ACTION,
    _retention_ran_today,
    maybe_run_retention,
    run_retention_cleanup,
    tick_due_schedules,
)

UTC = timezone.utc


def _now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture()
def meta_db(tmp_path):
    """临时 SQLite 元数据库，返回其路径（db 模块已 configure 到该库）。"""
    db_path = tmp_path / "meta.db"
    from app import db as db_module

    db_module.configure(f"sqlite:///{db_path}")
    db_module.init_db()
    return db_path


@pytest.fixture()
def client(meta_db, monkeypatch):
    """API 测试客户端（与 meta_db 同库）。"""
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")
    from app.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_retention_days():
    """每个测试结束恢复 retention_days 默认值（测试内用 monkeypatch.setattr 覆盖）。"""
    yield
    settings.data_retention_days = 90


# ---------- 造数辅助（直接写 ORM 行，created_at/expires_at 显式控制） ----------

def _add_flow(db, name: str = "保留测试流程") -> int:
    from app.models import Flow

    f = Flow(name=name, description="", dsl={"nodes": [], "edges": []})
    db.add(f)
    db.flush()
    return f.id


def _add_run(db, created_at: datetime, flow_id: int | None = None) -> int:
    from app.models import FlowRun

    r = FlowRun(flow_id=flow_id, version="v1", source="open", status="ok", created_at=created_at)
    db.add(r)
    db.flush()
    return r.id


def _add_share(db, flow_id: int, expires_at: datetime | None, created_at: datetime | None = None) -> int:
    from app.models import FlowShare

    s = FlowShare(
        flow_id=flow_id,
        token_hash=uuid.uuid4().hex,
        token_prefix="tst",
        expires_at=expires_at,
        created_at=created_at or _now_naive(),
    )
    db.add(s)
    db.flush()
    return s.id


def _count(db, model) -> int:
    return db.query(model).count()


def _retention_audits(db) -> list[dict]:
    from app.models import AuditLog

    return [
        {"resource_type": a.resource_type, "count": (a.detail or {}).get("count")}
        for a in db.query(AuditLog).filter(AuditLog.action == RETENTION_AUDIT_ACTION).all()
    ]


# ---------- 用例 ----------

def test_retention_keeps_runs_within_window(meta_db):
    """窗口内不删：30 天窗口内 20 天前的运行 + 未过期分享都保留。"""
    from app import db as db_module
    from app.models import FlowRun, FlowShare

    settings.data_retention_days = 30
    with db_module.SessionLocal() as db:
        fid = _add_flow(db)
        rid = _add_run(db, _now_naive() - timedelta(days=20), fid)
        sid = _add_share(db, fid, _now_naive() + timedelta(days=5))
        db.commit()

    with db_module.SessionLocal() as db:
        result = maybe_run_retention(db)

    assert result == {"flow_runs_deleted": 0, "flow_shares_deleted": 0}
    with db_module.SessionLocal() as db:
        assert db.get(FlowRun, rid) is not None
        assert db.get(FlowShare, sid) is not None


def test_retention_deletes_runs_beyond_window(meta_db):
    """窗口外删运行历史：100 天前的删除，10 天前的保留；audit 数量正确。"""
    from app import db as db_module
    from app.models import FlowRun

    settings.data_retention_days = 30
    with db_module.SessionLocal() as db:
        old_id = _add_run(db, _now_naive() - timedelta(days=100))
        recent_id = _add_run(db, _now_naive() - timedelta(days=10))
        db.commit()

    with db_module.SessionLocal() as db:
        result = maybe_run_retention(db)

    assert result["flow_runs_deleted"] == 1
    with db_module.SessionLocal() as db:
        assert db.get(FlowRun, old_id) is None
        assert db.get(FlowRun, recent_id) is not None
        audits = _retention_audits(db)
        assert {"resource_type": "flow_run", "count": 1} in audits


def test_retention_deletes_expired_shares(meta_db):
    """过期分享删除：过期即可删；未过期保留；无过期时间（NULL）的以保留窗口兜底。"""
    from app import db as db_module
    from app.models import FlowShare

    settings.data_retention_days = 30
    now = _now_naive()
    with db_module.SessionLocal() as db:
        fid = _add_flow(db)
        expired_id = _add_share(db, fid, now - timedelta(days=1))          # 过期 → 删
        valid_id = _add_share(db, fid, now + timedelta(days=5))            # 未过期 → 留
        null_old_id = _add_share(db, fid, None, created_at=now - timedelta(days=100))  # 无过期+超窗 → 删
        null_new_id = _add_share(db, fid, None, created_at=now - timedelta(days=5))    # 无过期+窗内 → 留
        db.commit()

    with db_module.SessionLocal() as db:
        result = maybe_run_retention(db)

    assert result["flow_shares_deleted"] == 2
    with db_module.SessionLocal() as db:
        assert db.get(FlowShare, expired_id) is None
        assert db.get(FlowShare, valid_id) is not None
        assert db.get(FlowShare, null_old_id) is None
        assert db.get(FlowShare, null_new_id) is not None
        assert {"resource_type": "flow_share", "count": 2} in _retention_audits(db)


def test_retention_writes_audit_even_when_nothing_deleted(meta_db):
    """audit 落 retention 记录：即使 count=0 也落（「今天已跑」标记依赖它）。"""
    from app import db as db_module

    settings.data_retention_days = 30
    with db_module.SessionLocal() as db:
        result = run_retention_cleanup(db)

    assert result == {"flow_runs_deleted": 0, "flow_shares_deleted": 0}
    with db_module.SessionLocal() as db:
        audits = _retention_audits(db)
        assert len(audits) == 2
        assert {"resource_type": "flow_run", "count": 0} in audits
        assert {"resource_type": "flow_share", "count": 0} in audits


def test_retention_daily_once_idempotent(meta_db):
    """每日一次幂等：同一天第二次调用直接跳过，不重复删，也不新增 audit。"""
    from app import db as db_module
    from app.models import FlowRun

    settings.data_retention_days = 30
    with db_module.SessionLocal() as db:
        fid_old = _add_flow(db)
        fid_late = _add_flow(db)
        _add_run(db, _now_naive() - timedelta(days=100), fid_old)
        db.commit()

    with db_module.SessionLocal() as db:
        first = maybe_run_retention(db)
        assert first["flow_runs_deleted"] == 1
        audit_count_after_first = _count(db, AuditLog)
        assert db.query(FlowRun).count() == 0  # 窗口外数据确实被物理删除

    # 第一次清理后又产生一条窗口外数据——当天第二次 tick 不应再删（判重跳过）。
    # 注：SQLite 无 AUTOINCREMENT 时删行后 id 会被复用，行身份一律用 flow_id 区分。
    with db_module.SessionLocal() as db:
        late_old_id = _add_run(db, _now_naive() - timedelta(days=100), fid_late)
        db.commit()

    with db_module.SessionLocal() as db:
        second = maybe_run_retention(db)
        assert second == {"skipped": "already_ran_today"}
        assert db.get(FlowRun, late_old_id) is not None  # 未被删
        rows = db.query(FlowRun).all()
        assert len(rows) == 1 and rows[0].flow_id == fid_late  # 唯一幸存者是晚到数据
        assert _count(db, AuditLog) == audit_count_after_first

    # 判重标记本身可查
    with db_module.SessionLocal() as db:
        assert _retention_ran_today(db) is True


def test_retention_disabled_when_zero(meta_db):
    """配置 0 不清理：跳过清理，窗口外数据与过期分享都保留，不落 audit。"""
    from app import db as db_module
    from app.models import FlowRun, FlowShare

    settings.data_retention_days = 0
    with db_module.SessionLocal() as db:
        rid = _add_run(db, _now_naive() - timedelta(days=365))
        fid = _add_flow(db)
        sid = _add_share(db, fid, _now_naive() - timedelta(days=10))
        db.commit()

    with db_module.SessionLocal() as db:
        result = maybe_run_retention(db)

    assert result == {"skipped": "disabled"}
    with db_module.SessionLocal() as db:
        assert db.get(FlowRun, rid) is not None
        assert db.get(FlowShare, sid) is not None
        assert _retention_audits(db) == []


def test_retention_exception_does_not_block_tick(client, external_db, monkeypatch):
    """清理异常不阻断其它任务：tick 内 retention 抛错仅记日志，到期任务照常执行。"""
    from app import db as db_module
    from app.models import FlowSchedule
    from app.scheduler import maybe_run_retention

    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, cron="*/5 * * * *")
    sid = r.json()["id"]
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = _now_naive() - timedelta(minutes=10)
        db.commit()

    def _boom(db):
        raise RuntimeError("retention 炸了")

    monkeypatch.setattr("app.scheduler.maybe_run_retention", _boom)
    result = tick_due_schedules()  # 不应抛出
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "ok"


# ---------- 以下辅助复用 test_schedules.py 的既有模式 ----------

@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
        """
    )
    conn.commit()
    conn.close()
    return db_path


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _setup_published_flow(client, token, external_db) -> tuple[int, str]:
    r = client.post(
        "/api/datasources",
        json={"name": "示例库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post(
        "/api/flows",
        json={"name": "城市客户查询", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow_id, "v1"


def _make_schedule(client, token, flow_id, cron="0 9 * * *"):
    return client.post(
        "/api/schedules",
        json={
            "name": "每日汇总",
            "flow_id": flow_id,
            "version": "v1",
            "cron": cron,
            "params": {"city": "Beijing"},
            "enabled": True,
        },
        headers=_auth(token),
    )
