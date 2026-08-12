"""F7 站内通知：API 列表/未读数/已读 + 越权隔离 + 写入去重 + Key 预警扫描 + 失败埋点集成。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        """
    )
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_api 同款）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _db():
    from app import db as db_module

    return db_module.SessionLocal()


def _make_flow_dsl() -> dict:
    return {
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
            {
                "id": "n2",
                "type": "transform",
                "label": "过滤",
                "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _setup_published_flow(client, token) -> int:
    """数据源 + 流程 + 发布 v1。返回 flow_id。"""
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": "ignored"}},
        headers=_auth(token),
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=_auth(token))
    flow_id = r.json()["id"]
    assert client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token)).status_code == 200
    return flow_id


# ---------------- API：列表 / 未读数 / 已读 ----------------

def test_notification_list_unread_read(client):
    """列表新→旧 + unread_only + 未读数 + 单条已读（幂等）+ 全部已读。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="schedule_failed", title="T1", body="B1", schedule_id=1)
        notify.create_notification(db, user_id=admin.id, kind="key_expiring", title="T2", body="B2")
        db.commit()

    rows = client.get("/api/notifications", headers=headers).json()["items"]
    assert [r["title"] for r in rows] == ["T2", "T1"]  # 新 → 旧
    assert rows[0]["kind"] == "key_expiring" and rows[0]["read"] is False
    assert rows[1]["schedule_id"] == 1

    assert client.get("/api/notifications?unread_only=1", headers=headers).json()["items"] == rows
    assert client.get("/api/notifications?limit=1", headers=headers).json()["items"] == [rows[0]]
    assert client.get("/api/notifications", headers=headers).json()["has_more"] is False
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 2}

    nid = rows[1]["id"]
    assert client.post(f"/api/notifications/{nid}/read", headers=headers).json() == {"ok": True}
    assert client.post(f"/api/notifications/{nid}/read", headers=headers).json() == {"ok": True}  # 幂等
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 1}
    assert client.get("/api/notifications?unread_only=1", headers=headers).json()["items"][0]["id"] == rows[0]["id"]

    assert client.post("/api/notifications/read-all", headers=headers).json() == {"updated": 1}
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 0}
    assert client.post("/api/notifications/read-all", headers=headers).json() == {"updated": 0}


def test_notification_ownership_isolation(client):
    """越权：他人通知不可见、不可标记；管理员也只看到自己的。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="A的通知", body="")
        db.commit()

    # 建普通用户 B
    r = client.post("/api/users", json={"username": "bob", "password": "bob12345"}, headers=headers)
    assert r.status_code == 201, r.text
    b_token = client.post("/api/auth/login", json={"username": "bob", "password": "bob12345"}).json()["access_token"]
    b_headers = _auth(b_token)

    # B 看不到 A 的通知
    assert client.get("/api/notifications", headers=b_headers).json()["items"] == []
    assert client.get("/api/notifications/unread-count", headers=b_headers).json() == {"count": 0}

    # B 标记 A 的通知 → 404（不泄露存在性）
    nid = client.get("/api/notifications", headers=headers).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{nid}/read", headers=b_headers).status_code == 404
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 1}  # 未被 B 改动

    # B 的 read-all 不影响 A
    assert client.post("/api/notifications/read-all", headers=b_headers).json() == {"updated": 0}
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 1}

    # 管理员同样只看到自己的（不做全局可见）
    assert [r["title"] for r in client.get("/api/notifications", headers=headers).json()["items"]] == ["A的通知"]


def test_notification_list_cursor_pagination(client):
    """游标分页：造 60 条 → limit 50 首屏 has_more=true → before_id 翻页得剩余 10 条 has_more=false。

    不传 before_id 与旧行为一致（最新 50 条、新→旧、行结构不变）；has_more 仅在
    limit+1 判截断为 true 时为 true；翻到最后一页后为 false。
    """
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        for i in range(60):
            notify.create_notification(db, user_id=admin.id, kind="run_failed", title=f"N{i:02d}", body="")
        db.commit()

    # 首屏：不传 before_id → 最新 50 条 + has_more=true（还有更早记录）
    first = client.get("/api/notifications?limit=50", headers=headers).json()
    assert len(first["items"]) == 50
    assert first["has_more"] is True
    assert [n["title"] for n in first["items"]] == [f"N{i:02d}" for i in range(59, 9, -1)]  # 新 → 旧

    # 翻页：before_id=当前页最后一条 id → 剩余 10 条，无更早记录
    last_id = first["items"][-1]["id"]
    second = client.get(f"/api/notifications?limit=50&before_id={last_id}", headers=headers).json()
    assert len(second["items"]) == 10
    assert second["has_more"] is False
    assert [n["title"] for n in second["items"]] == [f"N{i:02d}" for i in range(9, -1, -1)]
    assert all(n["id"] < last_id for n in second["items"])

    # 边界：恰好 50 条时 has_more=false；before_id 无更早记录时 items 为空
    exact = client.get("/api/notifications?limit=50&before_id={}".format(second["items"][0]["id"]), headers=headers).json()
    assert len(exact["items"]) == 9 and exact["has_more"] is False
    empty = client.get("/api/notifications?limit=50&before_id={}".format(second["items"][-1]["id"]), headers=headers).json()
    assert empty["items"] == [] and empty["has_more"] is False

    # 不传 before_id 与旧行为一致（重复请求结果稳定；行结构不变）
    again = client.get("/api/notifications?limit=50", headers=headers).json()
    assert again == first


# ---------------- Run24-B：按类型筛选（kind 参数） ----------------

def test_notification_list_kind_filter(client):
    """列表按 kind 筛选：只返回该类型；与 unread_only 叠加按「未读且该类型」过滤；
    kind + 游标分页组合翻页只在该类型内；未读数接口支持按类型计数。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        for i in range(3):
            notify.create_notification(db, user_id=admin.id, kind="schedule_failed", title=f"SF{i}", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="RF0", body="")
        notify.create_notification(db, user_id=admin.id, kind="key_expiring", title="KE0", body="")
        db.commit()

    # kind 筛选：仅该类型，新 → 旧；其他类型互不影响
    r = client.get("/api/notifications?kind=schedule_failed", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["SF2", "SF1", "SF0"]
    assert r["has_more"] is False
    assert all(n["kind"] == "schedule_failed" for n in r["items"])
    assert [n["title"] for n in client.get("/api/notifications?kind=run_failed", headers=headers).json()["items"]] == ["RF0"]
    assert [n["title"] for n in client.get("/api/notifications?kind=key_expiring", headers=headers).json()["items"]] == ["KE0"]
    # 不传 kind = 全部（兼容旧行为）
    assert len(client.get("/api/notifications", headers=headers).json()["items"]) == 5

    # 未读数按类型计数
    assert client.get("/api/notifications/unread-count", headers=headers).json()["count"] == 5
    assert client.get("/api/notifications/unread-count?kind=schedule_failed", headers=headers).json()["count"] == 3
    assert client.get("/api/notifications/unread-count?kind=key_expiring", headers=headers).json()["count"] == 1

    # 类型 + 未读叠加：标 KE0 已读后，「key_expiring 且未读」为空，其他类型不受影响
    ke0 = client.get("/api/notifications?kind=key_expiring", headers=headers).json()["items"][0]
    assert client.post(f"/api/notifications/{ke0['id']}/read", headers=headers).status_code == 200
    assert client.get("/api/notifications?kind=key_expiring&unread_only=1", headers=headers).json()["items"] == []
    assert len(client.get("/api/notifications?kind=schedule_failed&unread_only=1", headers=headers).json()["items"]) == 3
    assert client.get("/api/notifications/unread-count?kind=key_expiring", headers=headers).json()["count"] == 0
    assert client.get("/api/notifications/unread-count", headers=headers).json()["count"] == 4

    # kind + 游标分页：RF0 + 61 条 = 62 条 run_failed → 首屏 50 + has_more，翻页剩余 12 条全为该类型
    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        for i in range(61):
            notify.create_notification(db, user_id=admin.id, kind="run_failed", title=f"RFB{i:02d}", body="")
        db.commit()
    first = client.get("/api/notifications?kind=run_failed&limit=50", headers=headers).json()
    assert len(first["items"]) == 50 and first["has_more"] is True
    last_id = first["items"][-1]["id"]
    second = client.get(f"/api/notifications?kind=run_failed&limit=50&before_id={last_id}", headers=headers).json()
    assert len(second["items"]) == 12 and second["has_more"] is False
    assert all(n["kind"] == "run_failed" for n in second["items"])
    assert all(n["id"] < last_id for n in second["items"])


def test_notification_list_invalid_kind_400(client):
    """非法 kind → 400（列表与未读数接口都校验，不落查询）。"""
    token = _login(client)
    headers = _auth(token)
    r = client.get("/api/notifications?kind=bogus", headers=headers)
    assert r.status_code == 400
    assert "未知通知类型" in r.json()["detail"]
    r = client.get("/api/notifications?kind=run_failed&unread_only=1&kind=xx", headers=headers)
    # FastAPI 重复参数取最后值 → 仍非法 → 400
    assert r.status_code == 400
    r = client.get("/api/notifications/unread-count?kind=schedule_failedx", headers=headers)
    assert r.status_code == 400
    # 合法 kind 不受影响
    assert client.get("/api/notifications?kind=run_failed", headers=headers).status_code == 200


# ---------------- 写入去重 ----------------

def test_notify_schedule_failed_dedupe_and_owner_skip(client):
    """同任务 1 小时内去重；不同任务各自一条；无归属（存量）任务不打扰。"""
    from app import notify
    from app.models import Flow, FlowSchedule, User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        flow = Flow(name="F", dsl={"nodes": [], "edges": []}, owner_id=admin.id)
        db.add(flow)
        db.flush()
        s1 = FlowSchedule(name="S1", flow_id=flow.id, version="v1", cron="0 9 * * *", owner_id=admin.id)
        s2 = FlowSchedule(name="S2", flow_id=flow.id, version="v1", cron="0 9 * * *", owner_id=admin.id)
        s_legacy = FlowSchedule(name="S3", flow_id=flow.id, version="v1", cron="0 9 * * *", owner_id=None)
        db.add_all([s1, s2, s_legacy])
        db.commit()

        notify.notify_schedule_failed(db, s1, "boom")
        notify.notify_schedule_failed(db, s1, "boom again")  # 1 小时内去重
        notify.notify_schedule_failed(db, s2, "boom2")
        notify.notify_schedule_failed(db, s_legacy, "boom3")  # 无归属 → 跳过
        db.commit()

    from app.models import Notification

    with _db() as db:
        rows = db.query(Notification).filter(Notification.kind == "schedule_failed").all()
        assert len(rows) == 2
        by_sid = {r.schedule_id: r for r in rows}
        assert by_sid[s1.id].title == "定时任务「S1」执行失败"
        assert by_sid[s1.id].flow_id == flow.id
        assert "boom" in by_sid[s1.id].body
        assert by_sid[s2.id].title == "定时任务「S2」执行失败"


def test_notify_run_failed_dedupe_and_archived_skip(client):
    """同流程 1 小时内去重；已归档流程不通知；无归属流程不通知。"""
    from app import notify
    from app.models import Flow, User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        f1 = Flow(name="F1", dsl={"nodes": [], "edges": []}, owner_id=admin.id)
        f_arch = Flow(name="F2", dsl={"nodes": [], "edges": []}, owner_id=admin.id, archived=True)
        f_noowner = Flow(name="F3", dsl={"nodes": [], "edges": []}, owner_id=None)
        db.add_all([f1, f_arch, f_noowner])
        db.commit()

        notify.notify_run_failed(db, f1, version="v1", error="err")
        notify.notify_run_failed(db, f1, version="v1", error="err2")  # 去重
        notify.notify_run_failed(db, f_arch, version="v1", error="err")
        notify.notify_run_failed(db, f_noowner, version="v1", error="err")
        db.commit()

    from app.models import Notification

    with _db() as db:
        rows = db.query(Notification).filter(Notification.kind == "run_failed").all()
        assert len(rows) == 1
        assert rows[0].flow_id == f1.id
        assert rows[0].title == "流程「F1」开放端口运行失败"
        assert "v1" in rows[0].body


# ---------------- Key 预警扫描 ----------------

def test_scan_key_warnings(client):
    """7 天内过期 / 已过期 / 用量≥80% 各写一条；二次扫描去重；禁用与无归属 Key 跳过。"""
    from datetime import datetime, timedelta, timezone

    from app import notify
    from app.models import ApiKey, FlowRun, User

    now = datetime.now(timezone.utc)
    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        k_soon = ApiKey(name="快到期", key_hash="h1", key_prefix="ds_soon", expires_at=now + timedelta(days=5), owner_id=admin.id)
        k_expired = ApiKey(name="已过期", key_hash="h2", key_prefix="ds_exp", expires_at=now - timedelta(days=1), owner_id=admin.id)
        k_disabled = ApiKey(name="禁用", key_hash="h3", key_prefix="ds_dis", expires_at=now + timedelta(days=2), enabled=False, owner_id=admin.id)
        k_noowner = ApiKey(name="无主", key_hash="h4", key_prefix="ds_non", expires_at=now + timedelta(days=2), owner_id=None)
        # 用量：限流 1 次/分钟 → 日容量 1440，80% = 1152 次
        k_busy = ApiKey(name="高用量", key_hash="h5", key_prefix="ds_bus", rate_limit_per_minute=1, owner_id=admin.id)
        db.add_all([k_soon, k_expired, k_disabled, k_noowner, k_busy])
        db.flush()
        db.add_all(
            [
                FlowRun(flow_id=None, source="open", status="ok", api_key_id=k_busy.id,
                        created_at=now - timedelta(hours=1))
                for _ in range(1152)
            ]
        )
        db.commit()

        created = notify.scan_key_warnings(db)
        db.commit()

    assert {c["reason"] for c in created} == {"expiring", "expired", "usage"}

    from app.models import Notification

    with _db() as db:
        rows = db.query(Notification).filter(Notification.kind == "key_expiring").all()
        assert len(rows) == 3
        titles = {r.title for r in rows}
        assert any("即将过期" in t and "ds_soon" in t for t in titles)
        assert any("已过期" in t and "ds_exp" in t for t in titles)
        assert any("调用量接近限流上限" in t and "ds_bus" in t for t in titles)

        # 二次扫描：全部去重（状态类通知 7 天内不重复）
        assert notify.scan_key_warnings(db) == []
        db.commit()
        assert db.query(Notification).filter(Notification.kind == "key_expiring").count() == 3


def test_scan_key_warnings_auto_disables_expired(client):
    """Run47-B：过期且启用中的 Key 一次扫描即自动禁用 + 审计落行 + 通知文案含自动禁用。

    二次扫描不重复（enabled 已 false 天然跳过）；手动重新启用后再次自动禁用（治理闭环）；
    未过期 Key 不误杀；通知去重窗口内（7 天）重复禁用不重复发通知但仍落审计。
    """
    from datetime import datetime, timedelta, timezone

    from app import notify
    from app.models import ApiKey, AuditLog, Notification, User

    now = datetime.now(timezone.utc)
    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        k_expired = ApiKey(name="过期Key", key_hash="h1", key_prefix="ds_exp",
                           expires_at=now - timedelta(days=1), owner_id=admin.id)
        k_valid = ApiKey(name="有效Key", key_hash="h2", key_prefix="ds_val",
                         expires_at=now + timedelta(days=30), owner_id=admin.id)
        db.add_all([k_expired, k_valid])
        db.commit()

        created = notify.scan_key_warnings(db)
        db.commit()

        # 过期 Key：一次扫描即自动停用；未过期 Key 不受影响
        db.refresh(k_expired)
        assert k_expired.enabled is False
        db.refresh(k_valid)
        assert k_valid.enabled is True

        # 审计：action=disable（与 apikeys.py 启停语义对齐）+ reason=expired_auto_disable，
        # 系统行为（无用户）可追溯
        audits = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "api_key", AuditLog.resource_id == k_expired.id)
            .all()
        )
        assert len(audits) == 1
        assert audits[0].action == "disable"
        assert audits[0].detail.get("reason") == "expired_auto_disable"
        assert audits[0].user_id is None
        assert db.query(AuditLog).filter(
            AuditLog.resource_type == "api_key", AuditLog.resource_id == k_valid.id
        ).count() == 0

        # 通知：标题含「已过期自动禁用」，body 说明续期需重新启用
        assert {c["reason"] for c in created} == {"expired"}
        rows = db.query(Notification).filter(Notification.kind == "key_expiring").all()
        assert len(rows) == 1
        assert "已过期自动禁用" in rows[0].title
        assert "重新启用" in rows[0].body

        # 二次扫描：不重复写审计/通知（已禁用 Key 不再进查询）
        assert notify.scan_key_warnings(db) == []
        db.commit()
        assert db.query(AuditLog).filter(
            AuditLog.resource_type == "api_key", AuditLog.resource_id == k_expired.id
        ).count() == 1
        assert db.query(Notification).filter(Notification.kind == "key_expiring").count() == 1

        # 治理闭环：手动重新启用 → 下次扫描再次自动禁用并再落一条审计（通知 7 天去重）
        k_expired.enabled = True
        db.commit()
        assert notify.scan_key_warnings(db) == []
        db.commit()
        db.refresh(k_expired)
        assert k_expired.enabled is False
        assert db.query(AuditLog).filter(
            AuditLog.resource_type == "api_key", AuditLog.resource_id == k_expired.id
        ).count() == 2


# ---------------- P2 清理（cleanup）：清空已读 / 清理 N 天前 ----------------

def _mk_notification(db, user_id, title="N", *, age_days=0, read=False, kind="run_failed"):
    """造一条通知并直接改写 created_at / read_at（时间戳/已读态由测试控制）。"""
    from app import notify

    n = notify.create_notification(db, user_id=user_id, kind=kind, title=title, body="")
    n.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=age_days)
    if read:
        n.read_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return n


def test_cleanup_only_read_clears_read_keeps_unread(client):
    """only_read=true：清掉全部已读，未读一条不动；返回 deleted/remaining。"""
    token = _login(client)
    headers = _auth(token)
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "已读1", read=True)
        _mk_notification(db, admin.id, "已读2", age_days=90, read=True)
        _mk_notification(db, admin.id, "未读1", age_days=90)  # 老未读也不动
        _mk_notification(db, admin.id, "未读2")

    r = client.post("/api/notifications/cleanup", json={"only_read": True}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "remaining": 2}

    titles = [n["title"] for n in client.get("/api/notifications", headers=headers).json()["items"]]
    assert sorted(titles) == ["未读1", "未读2"]
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 2}


def test_cleanup_keep_days_window_and_cutoff(client):
    """only_read=false（keep_days=30）：30 天内已读保留，早于 cutoff 的已读删除。"""
    token = _login(client)
    headers = _auth(token)
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "近5天已读", age_days=5, read=True)
        _mk_notification(db, admin.id, "近29天已读", age_days=29, read=True)  # 窗口内边缘
        _mk_notification(db, admin.id, "31天已读", age_days=31, read=True)  # 窗口外边缘
        _mk_notification(db, admin.id, "90天已读", age_days=90, read=True)

    r = client.post(
        "/api/notifications/cleanup", json={"keep_days": 30, "only_read": False}, headers=headers
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "remaining": 2}

    titles = [n["title"] for n in client.get("/api/notifications", headers=headers).json()["items"]]
    assert sorted(titles) == ["近29天已读", "近5天已读"]


def test_cleanup_keep_days_never_deletes_unread(client):
    """keep_days 模式下未读一律不删——无论多老（未读是用户待办信号）。"""
    token = _login(client)
    headers = _auth(token)
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "老未读", age_days=400)
        _mk_notification(db, admin.id, "老已读", age_days=400, read=True)

    r = client.post(
        "/api/notifications/cleanup", json={"keep_days": 30, "only_read": False}, headers=headers
    )
    assert r.json() == {"deleted": 1, "remaining": 1}
    rows = client.get("/api/notifications", headers=headers).json()["items"]
    assert [n["title"] for n in rows] == ["老未读"]


def test_cleanup_ownership_isolation(client):
    """越权隔离：A 的清理只动 A 自己的通知，B 不受影响（管理员同样不越界）。"""
    token = _login(client)
    headers = _auth(token)
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "A已读", read=True)
        _mk_notification(db, admin.id, "A未读")

    # 建普通用户 B，两条通知（一读一未读）
    assert client.post("/api/users", json={"username": "bob", "password": "bob12345"}, headers=headers).status_code == 201
    b_token = client.post("/api/auth/login", json={"username": "bob", "password": "bob12345"}).json()["access_token"]
    b_headers = _auth(b_token)
    with _db() as db:
        bob = db.query(User).filter(User.username == "bob").one()
        _mk_notification(db, bob.id, "B已读", read=True)
        _mk_notification(db, bob.id, "B未读")

    # B 清理 only_read=true → 只删 B 自己的已读
    r = client.post("/api/notifications/cleanup", json={"only_read": True}, headers=b_headers)
    assert r.json() == {"deleted": 1, "remaining": 1}
    assert [n["title"] for n in client.get("/api/notifications", headers=b_headers).json()["items"]] == ["B未读"]
    # A 的列表毫发无损
    a_titles = [n["title"] for n in client.get("/api/notifications", headers=headers).json()["items"]]
    assert sorted(a_titles) == ["A已读", "A未读"]

    # 反过来：管理员 A 清理（keep_days 极长窗口）也不碰 B
    r = client.post("/api/notifications/cleanup", json={"only_read": True}, headers=headers)
    assert r.json() == {"deleted": 1, "remaining": 1}
    assert [n["title"] for n in client.get("/api/notifications", headers=b_headers).json()["items"]] == ["B未读"]


def test_cleanup_writes_audit(client):
    """审计落 cleanup/notification 记录，detail 含删除数与策略参数。"""
    token = _login(client)
    headers = _auth(token)
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "已读", age_days=31, read=True)  # 30 天窗口外，会被删

    client.post(
        "/api/notifications/cleanup", json={"keep_days": 30, "only_read": False}, headers=headers
    )

    with _db() as db:
        from app.models import AuditLog

        log = db.query(AuditLog).filter(AuditLog.action == "cleanup").one()
        assert log.resource_type == "notification"
        assert log.user_id is not None
        assert log.detail["count"] == 1
        assert log.detail["remaining"] == 0
        assert log.detail["only_read"] is False
        assert log.detail["keep_days"] == 30


def test_cleanup_param_validation(client):
    """参数校验：keep_days 负数 / 0 → 422；未登录 → 401。"""
    token = _login(client)
    headers = _auth(token)
    assert client.post("/api/notifications/cleanup", json={"keep_days": -1}, headers=headers).status_code == 422
    assert client.post("/api/notifications/cleanup", json={"keep_days": 0}, headers=headers).status_code == 422
    assert client.post("/api/notifications/cleanup", json={"keep_days": 30}).status_code == 401
    # 空 body 用默认值（keep_days=30, only_read=false）也能跑
    with _db() as db:
        from app.models import User

        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "老已读", age_days=100, read=True)
    r = client.post("/api/notifications/cleanup", json={}, headers=headers)
    assert r.status_code == 200 and r.json() == {"deleted": 1, "remaining": 0}


def test_cleanup_idempotent_and_all_admin_only(client):
    """重复清理 deleted=0；all=true 仅管理员可用（普通用户 403），管理员可全局清理。"""
    token = _login(client)
    headers = _auth(token)
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        _mk_notification(db, admin.id, "A已读", read=True)
    assert client.post("/api/notifications/cleanup", json={"only_read": True}, headers=headers).json() == {
        "deleted": 1, "remaining": 0
    }
    # 幂等：再清一次 0 条
    assert client.post("/api/notifications/cleanup", json={"only_read": True}, headers=headers).json() == {
        "deleted": 0, "remaining": 0
    }

    # 普通用户 all=true → 403
    assert client.post("/api/users", json={"username": "bob", "password": "bob12345"}, headers=headers).status_code == 201
    b_token = client.post("/api/auth/login", json={"username": "bob", "password": "bob12345"}).json()["access_token"]
    b_headers = _auth(b_token)
    with _db() as db:
        bob = db.query(User).filter(User.username == "bob").one()
        _mk_notification(db, bob.id, "B已读", read=True)
    assert client.post("/api/notifications/cleanup", json={"all": True}, headers=b_headers).status_code == 403

    # 管理员 all=true：全局清理（B 的已读也被删）
    r = client.post("/api/notifications/cleanup", json={"only_read": True, "all": True}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "remaining": 0}
    assert client.get("/api/notifications", headers=b_headers).json()["items"] == []


# ---------------- 失败埋点集成 ----------------

def test_schedule_failure_writes_notification_after_retries_exhausted(client, external_db):
    """定时任务失败：未配置重试立即通知；配置重试时重试中不通知、耗尽后通知。"""
    token = _login(client)
    headers = _auth(token)
    # 先建好数据源与流程（发布 v1），再删表让执行必败
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).status_code == 200
    conn = sqlite3.connect(external_db)
    conn.execute("DROP TABLE customers")
    conn.commit()
    conn.close()

    from app.models import FlowSchedule, Notification

    # 未配置重试 → 立即通知
    r = client.post(
        "/api/schedules",
        json={"name": "S0", "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *",
              "params": {"city": "Beijing"}, "enabled": True, "max_retries": 0},
        headers=headers,
    )
    sid = r.json()["id"]
    r = client.post(f"/api/schedules/{sid}/run", headers=headers)
    assert r.status_code == 200 and r.json()["ok"] is False
    with _db() as db:
        n = db.query(Notification).filter(Notification.kind == "schedule_failed").one()
        assert n.schedule_id == sid and n.flow_id == flow_id

    # 配置重试=1：第一次失败 → 重试中，不通知
    r = client.post(
        "/api/schedules",
        json={"name": "S1", "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *",
              "params": {"city": "Beijing"}, "enabled": True, "max_retries": 1, "retry_delay_minutes": 5},
        headers=headers,
    )
    sid1 = r.json()["id"]
    r = client.post(f"/api/schedules/{sid1}/run", headers=headers)
    assert r.json()["ok"] is False and r.json()["retrying"] is True
    with _db() as db:
        assert db.query(Notification).filter(Notification.schedule_id == sid1).count() == 0

    # 重试额度耗尽（retries_used 已满）→ 通知
    with _db() as db:
        s = db.get(FlowSchedule, sid1)
        assert s is not None
        s.retries_used = 1
        db.commit()
    r = client.post(f"/api/schedules/{sid1}/run", headers=headers)
    assert r.json()["ok"] is False and r.json()["retrying"] is False
    with _db() as db:
        n = db.query(Notification).filter(Notification.schedule_id == sid1).one()
        assert n.kind == "schedule_failed"


def test_open_failure_writes_notification_and_dedupes(client, external_db):
    """开放端口调用失败 → run_failed 通知（仅已发布流程）；重复失败 1 小时内去重。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).status_code == 200
    r = client.post(
        "/api/apikeys",
        json={"name": "k", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]
    conn = sqlite3.connect(external_db)
    conn.execute("DROP TABLE customers")
    conn.commit()
    conn.close()

    h = {"Authorization": f"Bearer {raw_key}"}
    r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
    assert r.status_code == 400
    assert client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h).status_code == 400

    from app.models import Notification

    with _db() as db:
        rows = db.query(Notification).filter(Notification.kind == "run_failed").all()
        assert len(rows) == 1  # 1 小时内去重
        assert rows[0].flow_id == flow_id
        assert rows[0].title == "流程「F」开放端口运行失败"


# ---------------- Run26-A：单条删除（DELETE /api/notifications/{id}） ----------------

def test_notification_delete_own(client):
    """删自己的通知成功：返回 {"deleted": true}，列表与未读数联动，写审计。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="要删的", body="")
        notify.create_notification(db, user_id=admin.id, kind="key_expiring", title="保留的", body="")
        db.commit()

    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 2}

    nid = next(n["id"] for n in client.get("/api/notifications", headers=headers).json()["items"] if n["title"] == "要删的")
    r = client.delete(f"/api/notifications/{nid}", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": True}

    rows = client.get("/api/notifications", headers=headers).json()["items"]
    assert [n["title"] for n in rows] == ["保留的"]
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 1}

    # 重复删除同一条 → 404（幂等删除语义：不存在即 404）
    assert client.delete(f"/api/notifications/{nid}", headers=headers).status_code == 404

    # 审计落 delete/notification 记录，detail 含标题
    with _db() as db:
        from app.models import AuditLog

        log = db.query(AuditLog).filter(AuditLog.action == "delete", AuditLog.resource_type == "notification").one()
        assert log.detail["title"] == "要删的"


def test_notification_delete_ownership_and_missing_404(client):
    """越权/不存在统一 404：删他人通知 404（不泄露存在性），删不存在 404；未读数不受影响。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="A的", body="")
        db.commit()

    # 建普通用户 B，自己的通知
    assert client.post("/api/users", json={"username": "bob", "password": "bob12345"}, headers=headers).status_code == 201
    b_token = client.post("/api/auth/login", json={"username": "bob", "password": "bob12345"}).json()["access_token"]
    b_headers = _auth(b_token)
    with _db() as db:
        bob = db.query(User).filter(User.username == "bob").one()
        notify.create_notification(db, user_id=bob.id, kind="key_expiring", title="B的", body="")
        db.commit()

    a_nid = client.get("/api/notifications", headers=headers).json()["items"][0]["id"]
    b_nid = client.get("/api/notifications", headers=b_headers).json()["items"][0]["id"]

    # B 删 A 的通知 → 404；A 的通知仍在（未被 B 改动）
    assert client.delete(f"/api/notifications/{a_nid}", headers=b_headers).status_code == 404
    assert [n["title"] for n in client.get("/api/notifications", headers=headers).json()["items"]] == ["A的"]
    assert client.get("/api/notifications/unread-count", headers=headers).json() == {"count": 1}

    # A 删 B 的通知 → 404；B 的列表不受影响
    assert client.delete(f"/api/notifications/{b_nid}", headers=headers).status_code == 404
    assert [n["title"] for n in client.get("/api/notifications", headers=b_headers).json()["items"]] == ["B的"]
    assert client.get("/api/notifications/unread-count", headers=b_headers).json() == {"count": 1}

    # 不存在 id → 404（谁删都 404）
    assert client.delete("/api/notifications/99999", headers=headers).status_code == 404
    assert client.delete("/api/notifications/99999", headers=b_headers).status_code == 404

    # 未登录 → 401
    assert client.delete(f"/api/notifications/{a_nid}").status_code == 401


# ---------------- Run36-C：关键词搜索（keyword 参数） ----------------

def test_notification_list_keyword_match(client):
    """keyword 对 title/body 做 LIKE 子串匹配：命中标题、命中正文、中文/英文均可；空串等同不过滤。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="流程「数据同步」开放端口运行失败", body="错误信息：connection refused")
        notify.create_notification(db, user_id=admin.id, kind="key_expiring", title="API Key「prod-key」即将过期", body="还有 3 天过期")
        notify.create_notification(db, user_id=admin.id, kind="schedule_failed", title="定时任务「清洗」执行失败", body="SQL 执行超时")
        db.commit()

    # 命中标题（中文子串）
    r = client.get("/api/notifications?keyword=失败", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["定时任务「清洗」执行失败", "流程「数据同步」开放端口运行失败"]
    # 命中正文（正文子串，标题不含）
    r = client.get("/api/notifications?keyword=connection", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["流程「数据同步」开放端口运行失败"]
    # 命中英文子串（大小写不敏感：LIKE 对 ASCII 默认忽略大小写）
    r = client.get("/api/notifications?keyword=api key", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["API Key「prod-key」即将过期"]
    # 空白关键词 = 不过滤（兼容不传行为）
    full = client.get("/api/notifications", headers=headers).json()
    assert client.get("/api/notifications?keyword=%20%20", headers=headers).json() == full
    # 无命中 → 空列表 + has_more=false
    r = client.get("/api/notifications?keyword=不存在的东西", headers=headers).json()
    assert r == {"items": [], "has_more": False}


def test_notification_list_keyword_escape(client):
    """%/_/\\ 按字面匹配：搜「100%」只命中含字面 % 的条目，不退化成全表；_ 同理。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="完成率 100%", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="完成率 100 分", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="A_B", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="AB", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="路径 C:\\tmp", body="")
        db.commit()

    # % 按字面：只命中含 % 的一条（若未转义会命中全部 5 条）
    r = client.get("/api/notifications?keyword=%25", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["完成率 100%"]
    # 搜索「100%」整体：转义后仍是子串匹配字面 %（%25 是 URL 编码的 %）
    r = client.get("/api/notifications?keyword=100%25", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["完成率 100%"]
    # _ 按字面：只命中含下划线的一条（若未转义会命中 A_B/AB 两条）
    r = client.get("/api/notifications?keyword=A_B", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["A_B"]
    # 反斜杠按字面：命中含 \ 的条目（%5C 是 URL 编码的单个反斜杠）
    r = client.get("/api/notifications?keyword=C%3A%5Ctmp", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["路径 C:\\tmp"]


def test_notification_list_keyword_stack_with_unread_and_kind(client):
    """keyword 与 unread_only + kind 可叠加：未读且该类型且命中关键词。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        notify.create_notification(db, user_id=admin.id, kind="schedule_failed", title="定时任务「A」执行失败", body="")
        notify.create_notification(db, user_id=admin.id, kind="schedule_failed", title="定时任务「A」执行成功", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="流程「A」运行失败", body="")
        db.commit()

    # keyword + kind 叠加：schedule_failed 且含「失败」→ 1 条（run_failed 的「A」被 kind 挡掉）
    r = client.get("/api/notifications?keyword=失败&kind=schedule_failed", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["定时任务「A」执行失败"]
    # keyword + unread_only 叠加
    r = client.get("/api/notifications?keyword=执行成功&unread_only=1", headers=headers).json()
    assert [n["title"] for n in r["items"]] == ["定时任务「A」执行成功"]
    # 三参数叠加：标已读后「未读 + kind + keyword」为空，其余组合不受影响
    sid = client.get("/api/notifications?keyword=执行成功", headers=headers).json()["items"][0]["id"]
    assert client.post(f"/api/notifications/{sid}/read", headers=headers).status_code == 200
    assert client.get("/api/notifications?keyword=执行成功&unread_only=1", headers=headers).json()["items"] == []
    assert len(client.get("/api/notifications?keyword=执行成功", headers=headers).json()["items"]) == 1
    assert len(client.get("/api/notifications?keyword=失败&kind=schedule_failed&unread_only=1", headers=headers).json()["items"]) == 1


def test_notification_list_keyword_pagination(client):
    """keyword + 游标分页：60 条命中 → 首屏 50 + has_more → before_id 翻页剩余 10 条全命中。"""
    token = _login(client)
    headers = _auth(token)
    from app import notify
    from app.models import User

    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        for i in range(60):
            notify.create_notification(db, user_id=admin.id, kind="run_failed", title=f"命中词 第{i:02d}条", body="")
        notify.create_notification(db, user_id=admin.id, kind="run_failed", title="无关条目", body="")
        db.commit()

    first = client.get("/api/notifications?keyword=命中词&limit=50", headers=headers).json()
    assert len(first["items"]) == 50
    assert first["has_more"] is True
    assert all("命中词" in n["title"] for n in first["items"])

    last_id = first["items"][-1]["id"]
    second = client.get(f"/api/notifications?keyword=命中词&limit=50&before_id={last_id}", headers=headers).json()
    assert len(second["items"]) == 10
    assert second["has_more"] is False
    assert all("命中词" in n["title"] for n in second["items"])
    assert all(n["id"] < last_id for n in second["items"])
    # 翻页全程只含命中条目（无关条目从未出现）
    assert all("命中词" in n["title"] for n in first["items"] + second["items"])
