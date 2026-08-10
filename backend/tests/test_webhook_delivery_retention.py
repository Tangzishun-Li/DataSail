"""T2 Webhook 投递日志保留：每日一次自动清理（created_at 早于保留窗口即删）。

覆盖（方案 A，与 Q2 flow_run/flow_share 保留逻辑同构、分区）：
- 窗口外删除 / 窗口内保留（created_at 边界正确，audit 落删除数量）；
- audit 落 retention 记录（action="retention"，resource_type="webhook_delivery"，
  即使 count=0 也落——「今天已跑」判重标记依赖它）；
- 每日一次幂等（同一天第二次调用不重复删，也不新增 audit）；
- 配置 0 不清理（DATASAIL_WEBHOOK_DELIVERY_RETENTION_DAYS=0，跳过且不落 audit）；
- tick 集成：清理异常不阻断本 tick 其它任务（try/except 只记日志）。

与 Q2 的 test_retention.py 分区：本文件只测 webhook_deliveries，Q2 文件只测
flow_run/flow_share，各自用独立 meta_db，互不干扰。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.models import AuditLog
from app.scheduler import (
    WEBHOOK_DELIVERY_AUDIT_ACTION,
    WEBHOOK_DELIVERY_AUDIT_RESOURCE,
    _webhook_delivery_retention_ran_today,
    maybe_run_webhook_delivery_cleanup,
    run_webhook_delivery_cleanup,
    tick_due_schedules,
)

UTC = timezone.utc


def _now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture()
def meta_db(tmp_path):
    """临时 SQLite 元数据库（db 模块已 configure 到该库）。"""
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
    """每个测试结束恢复默认保留窗口（测试内用属性覆盖）。"""
    yield
    settings.webhook_delivery_retention_days = 30


# ---------- 造数辅助（直接写 ORM 行，created_at 显式控制） ----------

def _add_flow(db, name: str = "投递保留测试流程") -> int:
    from app.models import Flow

    f = Flow(name=name, description="", dsl={"nodes": [], "edges": []})
    db.add(f)
    db.flush()
    return f.id


def _add_webhook(db, flow_id: int) -> int:
    from app.models import FlowWebhook

    w = FlowWebhook(
        flow_id=flow_id,
        token_hash="t" * 64,  # 测试内唯一即可（token_hash 有 unique 约束）
        token_prefix="tst",
        enabled=True,
    )
    db.add(w)
    db.flush()
    return w.id


def _add_delivery(db, webhook_id: int, created_at: datetime) -> int:
    from app.models import WebhookDelivery

    d = WebhookDelivery(
        webhook_id=webhook_id,
        status="success",
        attempts=1,
        latency_ms=0,
        response_status=200,
        response_snippet="",
        created_at=created_at,
    )
    db.add(d)
    db.flush()
    return d.id


def _delivery_audits(db) -> list[dict]:
    return [
        {"resource_type": a.resource_type, "count": (a.detail or {}).get("count")}
        for a in db.query(AuditLog)
        .filter(AuditLog.action == WEBHOOK_DELIVERY_AUDIT_ACTION)
        .all()
    ]


# ---------- 用例 ----------

def test_webhook_delivery_retention_deletes_beyond_window_keeps_within(meta_db):
    """窗口外删除 / 窗口内保留：100 天前的投递日志删除，10 天前的保留；audit 数量正确。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    settings.webhook_delivery_retention_days = 30
    with db_module.SessionLocal() as db:
        fid = _add_flow(db)
        wid = _add_webhook(db, fid)
        old_id = _add_delivery(db, wid, _now_naive() - timedelta(days=100))
        recent_id = _add_delivery(db, wid, _now_naive() - timedelta(days=10))
        db.commit()

    with db_module.SessionLocal() as db:
        result = maybe_run_webhook_delivery_cleanup(db)

    assert result == {"webhook_deliveries_deleted": 1}
    with db_module.SessionLocal() as db:
        assert db.get(WebhookDelivery, old_id) is None
        assert db.get(WebhookDelivery, recent_id) is not None
        audits = _delivery_audits(db)
        assert {"resource_type": "webhook_delivery", "count": 1} in audits


def test_webhook_delivery_retention_writes_audit_even_when_nothing_deleted(meta_db):
    """audit 落 retention 记录：即使 count=0 也落（「今天已跑」判重标记依赖它）。"""
    from app import db as db_module

    settings.webhook_delivery_retention_days = 30
    with db_module.SessionLocal() as db:
        result = run_webhook_delivery_cleanup(db)

    assert result == {"webhook_deliveries_deleted": 0}
    with db_module.SessionLocal() as db:
        audits = _delivery_audits(db)
        assert len(audits) == 1
        assert audits[0] == {"resource_type": "webhook_delivery", "count": 0}
        assert _webhook_delivery_retention_ran_today(db) is True


def test_webhook_delivery_retention_daily_once_idempotent(meta_db):
    """每日一次幂等：同一天第二次调用直接跳过，不重复删，也不新增 audit。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    settings.webhook_delivery_retention_days = 30
    with db_module.SessionLocal() as db:
        fid = _add_flow(db)
        wid = _add_webhook(db, fid)
        old_id = _add_delivery(db, wid, _now_naive() - timedelta(days=100))
        db.commit()

    with db_module.SessionLocal() as db:
        first = maybe_run_webhook_delivery_cleanup(db)
        assert first == {"webhook_deliveries_deleted": 1}
        audit_count_after_first = db.query(AuditLog).count()

    # 第一次清理后旧行已被删除（独立会话验证落库）
    with db_module.SessionLocal() as db:
        assert db.get(WebhookDelivery, old_id) is None

    # 第一次清理后又产生一条窗口外数据——当天第二次 tick 不应再删（判重跳过）。
    # 注意：SQLite 复用已删除行的自增 id，late_id 可能与 old_id 相同，
    # 因此「未被删」断言用 late_id（该行此刻确实存在）而非比较 id 不同。
    with db_module.SessionLocal() as db:
        late_id = _add_delivery(db, wid, _now_naive() - timedelta(days=100))
        db.commit()

    with db_module.SessionLocal() as db:
        second = maybe_run_webhook_delivery_cleanup(db)
        assert second == {"skipped": "already_ran_today"}
        assert db.get(WebhookDelivery, late_id) is not None  # 未被删
        assert db.query(AuditLog).count() == audit_count_after_first

    # 判重标记本身可查
    with db_module.SessionLocal() as db:
        assert _webhook_delivery_retention_ran_today(db) is True


def test_webhook_delivery_retention_disabled_when_zero(meta_db):
    """配置 0 不清理：跳过清理，窗口外数据保留，不落 audit。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    settings.webhook_delivery_retention_days = 0
    with db_module.SessionLocal() as db:
        fid = _add_flow(db)
        wid = _add_webhook(db, fid)
        old_id = _add_delivery(db, wid, _now_naive() - timedelta(days=365))
        db.commit()

    with db_module.SessionLocal() as db:
        result = maybe_run_webhook_delivery_cleanup(db)

    assert result == {"skipped": "disabled"}
    with db_module.SessionLocal() as db:
        assert db.get(WebhookDelivery, old_id) is not None
        assert _delivery_audits(db) == []
        assert _webhook_delivery_retention_ran_today(db) is False


def test_webhook_delivery_retention_exception_does_not_block_tick(client, monkeypatch):
    """清理异常不阻断其它任务：tick 内投递日志保留抛错仅记日志，不抛出。"""
    from app import db as db_module
    from app.scheduler import maybe_run_webhook_delivery_cleanup as real_maybe

    settings.webhook_delivery_retention_days = 30

    def _boom(db):
        raise RuntimeError("投递日志保留炸了")

    monkeypatch.setattr("app.scheduler.maybe_run_webhook_delivery_cleanup", _boom)
    result = tick_due_schedules()  # 不应抛出
    assert result == {"executed": [], "count": 0}

    # 真实入口本身仍可用（monkeypatch 只影响 tick 内部调用点）
    monkeypatch.undo()
    with db_module.SessionLocal() as db:
        assert real_maybe(db) == {"webhook_deliveries_deleted": 0}
