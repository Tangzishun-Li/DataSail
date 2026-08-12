"""Run35-F：调度级失败外部通知开关（per-schedule notify_on_failure）。

覆盖验收逐条：
- 迁移：存量库（无该列）init 时 _migrate_columns 补列，NOT NULL DEFAULT 1，
  旧任务升级后默认 true（推送照旧，行为不变）；幂等可重复执行；
- 默认 true：API 创建不传该字段 → 响应为 true；失败 → 外部告警推送照旧触发
  （monkeypatch push_external_alert 断言），站内通知同时存在；
- false 短路：PATCH notify_on_failure=false → 调度失败 → 站内通知有、
  push_external_alert 不触发；同库其他任务（默认 true）不受影响照常推送；
- PATCH 开关 + 审计：changed 列表含 notify_on_failure（审计留痕）；
- tick 执行异常路径（流程被删）：同样按开关短路外部推送，站内通知保留；
- 复制调度继承开关；备份导出/导入往返保留开关（旧备份缺字段 → 默认 true）。
"""
from __future__ import annotations

import sqlite3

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


def _make_schedule(client, token, flow_id, *, name="测试调度", notify_on_failure=None) -> int:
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
    if notify_on_failure is not None:
        body["notify_on_failure"] = notify_on_failure
    r = client.post("/api/schedules", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _get_schedule(client, token, sid: int) -> dict:
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    return next(s for s in r.json() if s["id"] == sid)


def _run_now(client, token, sid: int) -> dict:
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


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
        json={"alert_webhook_url": "https://hooks.example.com/run35f"},
        headers=_auth(_login(client)),
    )
    assert r.status_code == 200, r.text


# ---------------- 1) 存量库迁移：补列 + 默认 true + 幂等 ----------------

def test_migration_adds_column_default_true(tmp_path, monkeypatch):
    """旧 schema 库（无 notify_on_failure 列）→ _migrate_columns 补列，存量行默认 true。"""
    from app import db as db_module

    meta_db = tmp_path / "old.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE flow_schedules (
            id INTEGER PRIMARY KEY,
            name VARCHAR(128) NOT NULL,
            flow_id INTEGER NOT NULL,
            version VARCHAR(16) NOT NULL,
            cron VARCHAR(64) NOT NULL,
            params JSON,
            enabled BOOLEAN NOT NULL DEFAULT 1,
            next_run_at DATETIME,
            max_retries INTEGER NOT NULL DEFAULT 0,
            retry_delay_minutes INTEGER NOT NULL DEFAULT 5,
            retries_used INTEGER NOT NULL DEFAULT 0,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            owner_id INTEGER,
            created_at DATETIME,
            updated_at DATETIME
        );
        INSERT INTO flow_schedules (name, flow_id, version, cron, enabled)
            VALUES ('旧任务', 1, 'v1', '0 9 * * *', 1);
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    db_module.configure(f"sqlite:///{meta_db}")
    db_module._migrate_columns()
    db_module._migrate_columns()  # 幂等：第二次执行不报错

    conn = sqlite3.connect(meta_db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(flow_schedules)")}
    assert "notify_on_failure" in cols, cols
    row = conn.execute(
        "SELECT notify_on_failure FROM flow_schedules WHERE id = 1"
    ).fetchone()
    assert row[0] == 1  # 存量任务升级后默认 true（推送行为不变）
    conn.close()


# ---------------- 2) 默认 true：失败推送照旧 + 站内通知并存 ----------------

def test_default_true_still_pushes_external(client, push_recorder):
    """不传 notify_on_failure 创建 → 默认 true；调度失败 → 外部推送 1 次 + 站内通知有。"""
    _enable_webhook(client)
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    s = _make_schedule(client, token, flow_id, name="默认推送任务")
    assert s["notify_on_failure"] is True

    body = _run_now(client, token, s["id"])
    assert body["status"] == "error"

    # 外部推送触发（monkeypatch 断言）+ 站内通知存在
    assert len(push_recorder) == 1, push_recorder
    assert push_recorder[0]["kind"] == "schedule_failed"
    assert push_recorder[0]["detail"]["schedule_id"] == s["id"]
    r = client.get("/api/notifications?kind=schedule_failed", headers=_auth(token))
    items = [n for n in r.json()["items"] if n["schedule_id"] == s["id"]]
    assert len(items) == 1


# ---------------- 3) false 短路：站内保留、外部不推、他人不受影响 ----------------

def test_false_short_circuits_external_keeps_internal(client, push_recorder):
    """PATCH notify_on_failure=false → 失败只写站内通知；同库默认 true 的任务照常推送。"""
    _enable_webhook(client)
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    off = _make_schedule(client, token, flow_id, name="静默任务", notify_on_failure=False)
    on = _make_schedule(client, token, flow_id, name="告警任务")  # 默认 true

    # false 任务失败：站内通知有、外部不推
    body = _run_now(client, token, off["id"])
    assert body["status"] == "error"
    assert push_recorder == [], push_recorder
    r = client.get("/api/notifications?kind=schedule_failed", headers=_auth(token))
    off_items = [n for n in r.json()["items"] if n["schedule_id"] == off["id"]]
    assert len(off_items) == 1  # 站内通知保留

    # 其他任务（默认 true）不受影响：失败照常外部推送
    body = _run_now(client, token, on["id"])
    assert body["status"] == "error"
    assert len(push_recorder) == 1, push_recorder
    assert push_recorder[0]["detail"]["schedule_id"] == on["id"]


# ---------------- 4) PATCH 开关 + 审计留痕 ----------------

def test_patch_toggle_and_audit(client):
    """PATCH notify_on_failure 双向可改；审计 changed 含 notify_on_failure。"""
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    s = _make_schedule(client, token, flow_id, name="开关任务")

    r = client.patch(f"/api/schedules/{s['id']}", json={"notify_on_failure": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["notify_on_failure"] is False
    assert _get_schedule(client, token, s["id"])["notify_on_failure"] is False

    # 审计：changed 列表含 notify_on_failure
    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    assert r.status_code == 200
    updates = [
        i for i in r.json()["items"]
        if i["resource_type"] == "schedule" and i["resource_id"] == s["id"]
        and i["action"] == "update"
    ]
    assert any("notify_on_failure" in (i.get("detail") or {}).get("changed", []) for i in updates), updates

    # 反向切回 true
    r = client.patch(f"/api/schedules/{s['id']}", json={"notify_on_failure": True}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["notify_on_failure"] is True


# ---------------- 5) tick 执行异常路径（流程被删）同样短路 ----------------

def test_tick_exception_path_short_circuits(client, push_recorder):
    """流程删除后 tick 执行异常 → false 任务不推外部；true 任务照常推送。"""
    from app.scheduler import tick_due_schedules

    _enable_webhook(client)
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    off = _make_schedule(client, token, flow_id, name="异常静默", notify_on_failure=False)
    on = _make_schedule(client, token, flow_id, name="异常告警")

    # 删除流程 → execute_schedule 抛「流程不存在」→ tick 异常路径
    r = client.delete(f"/api/flows/{flow_id}", headers=_auth(token))
    assert r.status_code == 204, r.text

    # 拨回 next_run_at 模拟到期
    from datetime import datetime, timedelta, timezone

    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        for sid in (off["id"], on["id"]):
            s = db.get(FlowSchedule, sid)
            s.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()

    tick_due_schedules()

    # false 任务：站内通知有、外部不推；true 任务：外部推送
    r = client.get("/api/notifications?kind=schedule_failed", headers=_auth(token))
    items = r.json()["items"]
    off_items = [n for n in items if n["schedule_id"] == off["id"]]
    on_items = [n for n in items if n["schedule_id"] == on["id"]]
    assert len(off_items) == 1  # 站内通知保留
    assert len(on_items) == 1
    assert len(push_recorder) == 1, push_recorder
    assert push_recorder[0]["detail"]["schedule_id"] == on["id"]


# ---------------- 6) 复制继承 + 备份往返 ----------------

def test_duplicate_inherits_switch(client):
    """复制调度继承 notify_on_failure（与重试配置同口径）。"""
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    s = _make_schedule(client, token, flow_id, name="原任务", notify_on_failure=False)
    r = client.post(f"/api/schedules/{s['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["notify_on_failure"] is False
    assert r.json()["name"].endswith("（副本）")


def test_backup_roundtrip_keeps_switch(client):
    """备份导出含开关；导入恢复开关；旧备份缺字段 → 默认 true。"""
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    s = _make_schedule(client, token, flow_id, name="备份任务", notify_on_failure=False)

    r = client.post("/api/backup/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    sched = next(x for x in data["schedules"] if x["name"] == "备份任务")
    assert sched["notify_on_failure"] is False

    # 导出 → 删任务 → 导入恢复 → 开关还原为 false
    r = client.delete(f"/api/schedules/{s['id']}", headers=_auth(token))
    assert r.status_code == 204
    r = client.post("/api/backup/import", json={"data": data, "mode": "overwrite"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.get("/api/schedules", headers=_auth(token))
    restored = next(x for x in r.json() if x["name"] == "备份任务")
    assert restored["notify_on_failure"] is False

    # 旧备份（无该字段）→ 导入默认 true
    legacy = {**data, "schedules": [{k: v for k, v in x.items() if k != "notify_on_failure"} for x in data["schedules"]]}
    r = client.post("/api/backup/import", json={"data": legacy, "mode": "overwrite"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.get("/api/schedules", headers=_auth(token))
    legacy_restored = next(x for x in r.json() if x["name"] == "备份任务")
    assert legacy_restored["notify_on_failure"] is True
