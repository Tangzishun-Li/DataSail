"""T2 Webhook 投递日志保留：每日一次自动清理（created_at 早于保留窗口即删）。

Run40-F 升级：保留天数由 env 只读配置（DATASAIL_WEBHOOK_DELIVERY_RETENTION_DAYS）
改为 DB 键值表 webhook_deliveries_retention_days（settings_store，设置页可调，
未设置回落 config 默认 30，0 = 不清理——Run47-C 对齐 audit 口径）。本文件用例
既有走 DB 覆盖值，也有走「未设置回落默认」路径。

覆盖（方案 A，与 Q2 flow_run/flow_share 保留逻辑同构、分区）：
- 设置保存/读取：PUT /api/settings/retention 写 webhook_deliveries_retention_days →
  GET 回显；新 session 仍生效（模拟重启持久化）；未设置回落 0；负值 422；
- 窗口外删除 / 窗口内保留（created_at 边界正确，audit 落删除数量）；
- audit 落 retention 记录（action="retention"，resource_type="webhook_delivery"，
  即使 count=0 也落——「今天已跑」判重标记依赖它）；
- 每日一次幂等（同一天第二次调用不重复删，也不新增 audit）；
- 配置 0 不清理（DB 值 = 0，跳过且不落 audit）；
- tick 集成：清理异常不阻断本 tick 其它任务（try/except 只记日志）；
- 级联删除：撤销/删除 webhook 时其投递记录同步删除（models 层
  cascade="all, delete-orphan"，webhooks.py 走 db.delete(flow.webhook) 即触发）。

与 Q2 的 test_retention.py 分区：本文件只测 webhook_deliveries，Q2 文件只测
flow_run/flow_share，各自用独立 meta_db，互不干扰。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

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
def _reset_retention_days(meta_db):
    """每个测试结束清掉 DB 覆盖值（恢复回落 config 默认 30 = 部署默认清理窗口）。"""
    yield
    from app import db as db_module
    from app.models import AppSetting

    with db_module.SessionLocal() as db:
        row = db.get(AppSetting, "webhook_deliveries_retention_days")
        if row is not None:
            db.delete(row)
            db.commit()


# ---------- 造数辅助（直接写 ORM 行，created_at 显式控制） ----------

def _set_days(db, days: int) -> None:
    """写入 DB 键值表覆盖值（与设置页 PUT 同一入口）。"""
    from app.settings_store import set_retention_settings

    set_retention_settings(db, {"webhook_deliveries_retention_days": days})
    db.commit()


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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------- 设置保存 / 读取 ----------

def test_retention_api_save_read_webhook_key(client, meta_db):
    """PUT /api/settings/retention 写 webhook_deliveries_retention_days → GET 回显；
    新 session 仍生效（模拟重启持久化）；未设置的键保持回落默认。"""
    token = _login(client)

    # 未设置：回落 config 默认 30（Run47-C 对齐 audit 口径；0 需显式写库才生效）
    r = client.get("/api/settings/retention", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["webhook_deliveries_retention_days"] == 30

    # PUT 部分更新（与既有三项共存，不影响其它键）
    r = client.put(
        "/api/settings/retention",
        json={"webhook_deliveries_retention_days": 7},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["webhook_deliveries_retention_days"] == 7
    assert body["audit_retention_days"] == 90  # 未提交的键保持回落默认

    # 新 session（模拟进程重启）读 DB 键值表
    from app import db as db_module
    from app.settings_store import get_retention_settings

    with db_module.SessionLocal() as db:
        assert get_retention_settings(db)["webhook_deliveries_retention_days"] == 7

    # 审计留痕：update/setting 且含最终值
    with db_module.SessionLocal() as db:
        rows = [
            a for a in db.query(AuditLog).all()
            if a.action == "update" and a.resource_type == "setting"
        ]
    assert rows and rows[-1].detail["values"]["webhook_deliveries_retention_days"] == 7


def test_retention_api_negative_rejected(client):
    """负值 422（防手滑把历史全删，与既有三项同校验）。"""
    token = _login(client)
    r = client.put(
        "/api/settings/retention",
        json={"webhook_deliveries_retention_days": -1},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_retention_settings_reads_db_value_in_cleanup(meta_db):
    """清理按 DB 键值表覆盖值执行（非 env 只读配置）。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    with db_module.SessionLocal() as db:
        _set_days(db, 30)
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
        assert {"resource_type": "webhook_delivery", "count": 1} in _delivery_audits(db)


# ---------- 清理语义 ----------

def test_webhook_delivery_retention_deletes_beyond_window_keeps_within(meta_db):
    """窗口外删除 / 窗口内保留：100 天前的投递日志删除，10 天前的保留；audit 数量正确。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    with db_module.SessionLocal() as db:
        _set_days(db, 30)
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

    with db_module.SessionLocal() as db:
        _set_days(db, 30)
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

    with db_module.SessionLocal() as db:
        _set_days(db, 30)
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
    """DB 覆盖值 0 不清理：跳过清理，窗口外数据保留，不落 audit。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    with db_module.SessionLocal() as db:
        _set_days(db, 0)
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


def test_webhook_delivery_retention_default_30_when_unset(meta_db):
    """未设置 DB 键时回落 config 默认 30：100 天前投递被清、10 天前保留（Run47-C 对齐 audit 口径）。"""
    from app import db as db_module
    from app.models import WebhookDelivery

    with db_module.SessionLocal() as db:
        # 不写 webhook_deliveries_retention_days（保持未设置 → config 默认 30）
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
        assert {"resource_type": "webhook_delivery", "count": 1} in _delivery_audits(db)


def test_webhook_delivery_retention_config_change_takes_effect(meta_db):
    """配置变更生效：DB 保留天数从 30 改为 7 后，下次清理按新值执行（窗口内数据转超期被清）。

    直接调 run_webhook_delivery_cleanup（绕过每日判重），模拟两个自然日的清理。
    """
    from app import db as db_module
    from app.models import WebhookDelivery

    with db_module.SessionLocal() as db:
        _set_days(db, 30)
        fid = _add_flow(db)
        wid = _add_webhook(db, fid)
        old_id = _add_delivery(db, wid, _now_naive() - timedelta(days=100))
        mid_id = _add_delivery(db, wid, _now_naive() - timedelta(days=15))
        db.commit()

    # 第一天：保留 30 天 → 只清 100 天前的
    with db_module.SessionLocal() as db:
        first = run_webhook_delivery_cleanup(db)
    assert first == {"webhook_deliveries_deleted": 1}
    with db_module.SessionLocal() as db:
        assert db.get(WebhookDelivery, mid_id) is not None

    # 管理员把保留天数改成 7 → 第二天清理按新值：15 天前的记录转超期被清
    with db_module.SessionLocal() as db:
        _set_days(db, 7)
    with db_module.SessionLocal() as db:
        second = run_webhook_delivery_cleanup(db)
    assert second == {"webhook_deliveries_deleted": 1}
    with db_module.SessionLocal() as db:
        assert db.get(WebhookDelivery, mid_id) is None


def test_webhook_delivery_retention_exception_does_not_block_tick(client, monkeypatch):
    """清理异常不阻断其它任务：tick 内投递日志保留抛错仅记日志，不抛出。"""
    from app import db as db_module
    from app.scheduler import maybe_run_webhook_delivery_cleanup as real_maybe

    with db_module.SessionLocal() as db:
        _set_days(db, 30)

    def _boom(db):
        raise RuntimeError("投递日志保留炸了")

    monkeypatch.setattr("app.scheduler.maybe_run_webhook_delivery_cleanup", _boom)
    result = tick_due_schedules()  # 不应抛出
    assert result == {"executed": [], "count": 0}

    # 真实入口本身仍可用（monkeypatch 只影响 tick 内部调用点）
    monkeypatch.undo()
    with db_module.SessionLocal() as db:
        assert real_maybe(db) == {"webhook_deliveries_deleted": 0}


# ---------- 级联删除（Run40-F：撤销 webhook 时投递记录同步删除） ----------

def test_revoke_webhook_cascades_delivery_records(client, meta_db):
    """DELETE /api/flows/{id}/webhook 撤销 webhook → 其投递记录同步删除（防孤儿记录）。

    models 层 FlowWebhook.deliveries 已配 cascade="all, delete-orphan"，
    webhooks.py revoke_webhook 的 db.delete(flow.webhook) 即触发级联。
    """
    from app import db as db_module
    from app.models import Flow, FlowWebhook, User, WebhookDelivery

    token = _login(client)
    with db_module.SessionLocal() as db:
        admin = db.query(User).filter(User.is_admin.is_(True)).first()
        f = Flow(
            name="级联删除测试流程",
            description="",
            dsl={"nodes": [], "edges": []},
            current_version="v1",
            owner_id=admin.id,
        )
        db.add(f)
        db.flush()
        w = FlowWebhook(
            flow_id=f.id,
            token_hash="c" * 64,
            token_prefix="cas",
            enabled=True,
            created_by=admin.id,
        )
        db.add(w)
        db.flush()
        d1 = _add_delivery(db, w.id, _now_naive() - timedelta(days=1))
        d2 = _add_delivery(db, w.id, _now_naive() - timedelta(days=2))
        flow_id = f.id
        db.commit()

    # 撤销（走真实 API 路径：revoke_webhook → db.delete(flow.webhook)）
    r = client.delete(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 204, r.text

    with db_module.SessionLocal() as db:
        assert db.query(FlowWebhook).filter_by(flow_id=flow_id).count() == 0
        assert db.get(WebhookDelivery, d1) is None
        assert db.get(WebhookDelivery, d2) is None
        # 删除 webhook 后其余表不受影响（流程仍在）
        assert db.get(Flow, flow_id) is not None


def test_replace_webhook_cascades_delivery_records(client, meta_db):
    """重新生成 webhook（替换语义，旧 URL 失效）→ 旧 webhook 的投递记录同步删除。"""
    from app import db as db_module
    from app.models import Flow, FlowWebhook, User, WebhookDelivery

    token = _login(client)
    with db_module.SessionLocal() as db:
        admin = db.query(User).filter(User.is_admin.is_(True)).first()
        f = Flow(
            name="替换级联测试流程",
            description="",
            dsl={"nodes": [], "edges": []},
            current_version="v1",
            owner_id=admin.id,
        )
        db.add(f)
        db.flush()
        w = FlowWebhook(
            flow_id=f.id,
            token_hash="r" * 64,
            token_prefix="rep",
            enabled=True,
            created_by=admin.id,
        )
        db.add(w)
        db.flush()
        d_old = _add_delivery(db, w.id, _now_naive() - timedelta(days=1))
        flow_id = f.id
        db.commit()

    # 重新生成（create_webhook 替换语义：db.delete(flow.webhook) 再建新）
    r = client.post(f"/api/flows/{flow_id}/webhook", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text

    with db_module.SessionLocal() as db:
        assert db.query(FlowWebhook).filter_by(flow_id=flow_id).count() == 1  # 只剩新 webhook
        assert db.get(WebhookDelivery, d_old) is None  # 旧投递记录已级联删除
