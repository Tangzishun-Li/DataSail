"""Run41-F 通知按流程订阅：User.notify_subscriptions 过滤流程失败通知。

覆盖验收逐条：
- 迁移：存量库（无该列）init 时 _migrate_columns 补列；旧行 NULL → 读取为 [] = 全收；
- 空订阅 = 全收（回归）：默认用户不做任何订阅 → 任意流程失败照常站内通知 + 外部推送；
- 订阅 [A] → B 失败无通知（站内 + 外部均无）、A 失败有通知；取消订阅（PUT []）恢复全收；
- 调度失败（schedule_failed）同样按流程过滤（同一订阅语义覆盖全部流程维度失败类通知）；
- 其他 kind（key_expiring 无流程维度）不受订阅影响；
- 端点：订阅不存在的流程 404；非本人流程 403；GET 回显；去重保序；审计留痕。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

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


def _db():
    from app import db as db_module

    return db_module.SessionLocal()


def _failing_flow(client, token, name="必失败流程") -> tuple[int, str]:
    """SQL 引用不存在的数据源（datasource_id=999）→ 每次运行必然失败。"""
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查询",
                "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow_id, "v1"


def _open_run(client, token, flow_id: int, version: str = "v1"):
    """开放端口触发失败运行（登录态调用方）→ 走 notify_run_failed 路径。"""
    r = client.post(f"/api/open/{flow_id}/{version}", json={}, headers=_auth(token))
    assert r.status_code == 400, r.text
    return r


def _make_schedule(client, token, flow_id: int, *, name="测试调度") -> int:
    body = {
        "name": name,
        "flow_id": flow_id,
        "version": "v1",
        "cron": "*/5 * * * *",
        "params": {},
        "enabled": True,
        "max_retries": 0,
        "retry_delay_minutes": 3,
    }
    r = client.post("/api/schedules", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _run_now(client, token, sid: int) -> dict:
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _notifs(client, token, kind: str) -> list[dict]:
    r = client.get(f"/api/notifications?kind={kind}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _put_subs(client, token, flow_ids: list[int]):
    return client.put(
        "/api/me/notify-subscriptions",
        json={"flow_ids": flow_ids},
        headers=_auth(token),
    )


@pytest.fixture()
def push_recorder(monkeypatch):
    """替换 notify.push_external_alert 为记录器：断言「调没调、调了几次、带什么」。"""
    from app import notify

    calls: list[dict] = []

    def _recorder(kind, title, body, detail, *, db=None):
        calls.append({"kind": kind, "title": title, "body": body, "detail": detail})
        return 1

    monkeypatch.setattr(notify, "push_external_alert", _recorder)
    return calls


def _enable_webhook(client):
    """配置通用 Webhook 通道（否则 push_external_alert 未配置通道会静默返回 0）。"""
    r = client.patch(
        "/api/admin/alert-config",
        json={"alert_webhook_url": "https://hooks.example.com/run41f"},
        headers=_auth(_login(client)),
    )
    assert r.status_code == 200, r.text


# ---------------- 1) 存量库迁移：补列 + 旧行 NULL（= 全收）+ 幂等 ----------------

def test_migration_adds_column(tmp_path, monkeypatch):
    """旧 schema 库（无 notify_subscriptions 列）→ _migrate_columns 补列，旧行 NULL。"""
    from app import db as db_module

    meta_db = tmp_path / "old.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username VARCHAR(64) NOT NULL,
            password_hash VARCHAR(256) NOT NULL,
            nickname VARCHAR(64),
            email VARCHAR(128),
            is_admin BOOLEAN NOT NULL DEFAULT 0,
            is_active BOOLEAN NOT NULL DEFAULT 1,
            must_change_password BOOLEAN NOT NULL DEFAULT 0,
            created_at DATETIME,
            last_login_at DATETIME,
            last_login_ip VARCHAR(64),
            failed_login_count INTEGER NOT NULL DEFAULT 0,
            locked_until DATETIME,
            token_version INTEGER NOT NULL DEFAULT 0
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
    assert "notify_subscriptions" in cols, cols
    row = conn.execute("SELECT notify_subscriptions FROM users WHERE id = 1").fetchone()
    assert row[0] is None  # 旧行 NULL → 读取为 [] = 全收（行为不变）
    conn.close()


# ---------------- 2) 空订阅 = 全收（回归） ----------------

def test_empty_subscription_receives_all(client, push_recorder):
    """不做任何订阅（默认空）→ 流程失败照常站内通知 + 外部推送。"""
    _enable_webhook(client)
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)

    _open_run(client, token, flow_id)

    assert len(push_recorder) == 1, push_recorder
    assert push_recorder[0]["kind"] == "run_failed"
    assert push_recorder[0]["detail"]["flow_id"] == flow_id
    items = _notifs(client, token, "run_failed")
    assert len(items) == 1
    assert items[0]["flow_id"] == flow_id


# ---------------- 3) 订阅 [A] → B 失败无通知、A 失败有通知；取消恢复全收 ----------------

def test_subscribe_a_filters_b_notifies_a(client, push_recorder):
    """订阅 [A]：B 失败无站内通知也无外部推送；A 失败两者都有。"""
    _enable_webhook(client)
    token = _login(client)
    flow_a, _ = _failing_flow(client, token, name="流程A")
    flow_b, _ = _failing_flow(client, token, name="流程B")

    r = _put_subs(client, token, [flow_a])
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == [flow_a]

    # B 失败：站内 + 外部均无
    _open_run(client, token, flow_b)
    assert push_recorder == [], push_recorder
    assert _notifs(client, token, "run_failed") == []

    # A 失败：站内 + 外部都有
    _open_run(client, token, flow_a)
    assert len(push_recorder) == 1, push_recorder
    assert push_recorder[0]["detail"]["flow_id"] == flow_a
    items = _notifs(client, token, "run_failed")
    assert len(items) == 1
    assert items[0]["flow_id"] == flow_a

    # 取消订阅（PUT []）= 恢复全收：B 失败重新有通知
    r = _put_subs(client, token, [])
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == []
    _open_run(client, token, flow_b)
    items = _notifs(client, token, "run_failed")
    assert any(n["flow_id"] == flow_b for n in items), items


# ---------------- 4) 调度失败（schedule_failed）同样按流程过滤 ----------------

def test_schedule_failed_respects_subscription(client, push_recorder):
    """订阅 [A]：B 的调度失败无通知；A 的调度失败有通知（站内 + 外部）。"""
    _enable_webhook(client)
    token = _login(client)
    flow_a, _ = _failing_flow(client, token, name="流程A")
    flow_b, _ = _failing_flow(client, token, name="流程B")
    _put_subs(client, token, [flow_a])

    sched_b = _make_schedule(client, token, flow_b, name="B调度")
    body = _run_now(client, token, sched_b)
    assert body["status"] == "error"
    assert push_recorder == [], push_recorder
    assert _notifs(client, token, "schedule_failed") == []

    sched_a = _make_schedule(client, token, flow_a, name="A调度")
    body = _run_now(client, token, sched_a)
    assert body["status"] == "error"
    assert len(push_recorder) == 1, push_recorder
    assert push_recorder[0]["kind"] == "schedule_failed"
    assert push_recorder[0]["detail"]["flow_id"] == flow_a
    items = _notifs(client, token, "schedule_failed")
    assert len(items) == 1
    assert items[0]["flow_id"] == flow_a


# ---------------- 5) 端点校验：404 / 403 / GET 回显 / 去重保序 / 审计 ----------------

def test_put_non_existent_flow_404(client):
    token = _login(client)
    r = _put_subs(client, token, [99999])
    assert r.status_code == 404, r.text


def test_put_other_users_flow_403(client):
    """非本人流程 403（管理员可订阅任意流程：is_admin 放行）。"""
    admin_token = _login(client)
    r = client.post(
        "/api/users",
        json={"username": "u2", "password": "u2pass12", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/users",
        json={"username": "u3", "password": "u3pass12", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text

    token2 = _login(client, "u2", "u2pass12")
    flow_id, _ = _failing_flow(client, token2, name="u2的流程")

    # 非管理员 u3 订阅别人的流程 → 403
    token3 = _login(client, "u3", "u3pass12")
    r = _put_subs(client, token3, [flow_id])
    assert r.status_code == 403, r.text
    assert r.json()["detail"]

    # 管理员可订阅（is_admin 放行，仅校验存在性）
    r = _put_subs(client, admin_token, [flow_id])
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == [flow_id]


def test_get_and_dedupe_preserve_order(client):
    token = _login(client)
    flow_a, _ = _failing_flow(client, token, name="流程A")
    flow_b, _ = _failing_flow(client, token, name="流程B")

    r = _put_subs(client, token, [flow_b, flow_a, flow_b])
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == [flow_b, flow_a]  # 去重保序

    r = client.get("/api/me/notify-subscriptions", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["flow_ids"] == [flow_b, flow_a]


def test_put_writes_audit(client):
    token = _login(client)
    flow_id, _ = _failing_flow(client, token, name="审计流程")

    r = _put_subs(client, token, [flow_id])
    assert r.status_code == 200, r.text

    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    assert r.status_code == 200
    rows = [
        i for i in r.json()["items"]
        if i["action"] == "update_notify_subscriptions" and i["resource_id"] == 1
    ]
    assert rows, r.json()["items"]
    assert rows[0]["detail"].get("flow_ids") == [flow_id]


# ---------------- 6) 其他 kind 不受订阅影响（无流程维度） ----------------

def test_key_expiring_unaffected_by_subscription(client):
    """订阅非空时 key_expiring 预警照常写入（该 kind 无流程维度，不参与过滤）。"""
    from app import notify
    from app.models import ApiKey, Notification, User

    token = _login(client)
    flow_id, _ = _failing_flow(client, token, name="流程A")
    _put_subs(client, token, [flow_id])  # 订阅非空（过滤生效中）

    now = datetime.now(timezone.utc)
    with _db() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        db.add(
            ApiKey(
                name="快到期", key_hash="h1", key_prefix="ds_soon",
                expires_at=now + timedelta(days=5), owner_id=admin.id,
            )
        )
        db.commit()
        created = notify.scan_key_warnings(db)
        db.commit()

    assert {c["reason"] for c in created} == {"expiring"}
    with _db() as db:
        rows = db.query(Notification).filter(Notification.kind == "key_expiring").all()
        assert len(rows) == 1
