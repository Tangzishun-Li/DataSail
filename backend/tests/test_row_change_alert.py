"""Run41-E 调度运行行数差异告警（数据对账通知）：阈值设置 API + 差异通知写入。

覆盖验收用例：
- 差异超阈值 → 站内通知（kind=row_change，title/body 内容正确，带 run_id）
- 差异 ≤ 阈值（含恰好等于）→ 不发
- 首次运行（无上一次成功基准）→ 不发
- 失败运行 → 不发（且不污染「上一次成功」基准）
- 阈值 0（关闭）→ 不发；DB 脏值（非数字）→ 回落默认 50
- GET/PUT /api/settings/row-change-threshold：默认 50 / 合法值生效 / 负数 422 / 审计
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.scheduler import KIND_ROW_CHANGE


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


def _setup_published_flow(client, token, external_db) -> tuple[int, str]:
    """数据源 + 流程（城市过滤查询）+ 发布 v1。返回 (flow_id, version)。"""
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


def _make_schedule(client, token, flow_id, params=None):
    r = client.post(
        "/api/schedules",
        json={
            "name": "每日汇总",
            "flow_id": flow_id,
            "version": "v1",
            "cron": "0 9 * * *",
            "params": params or {"city": "Beijing"},
            "enabled": True,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _run_now(client, token, sid) -> dict:
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _latest_run_id(client, token, sid) -> int:
    r = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()[0]["id"]


def _row_change_notifications(client, token) -> list:
    r = client.get(f"/api/notifications?kind={KIND_ROW_CHANGE}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _set_threshold(client, token, value: int | None):
    return client.put(
        "/api/settings/row-change-threshold",
        json={"row_change_threshold_percent": value},
        headers=_auth(token),
    )


# ---------- 用例 ----------

def test_row_change_over_threshold_creates_notification(client, external_db):
    """差异超阈值 → 站内通知 kind=row_change，title/body 内容正确且带 run_id。

    首次运行（2 行）不发；第二次运行（0 行，差异 100% > 50%）发通知。
    """
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, {"city": "Beijing"})

    first = _run_now(client, token, sid)
    assert first["row_count"] == 2  # Beijing → Alice + Carol
    assert _row_change_notifications(client, token) == []  # 首次运行不发

    # 换参数再跑一次：Nowhere 无数据 → 0 行，相对差异 |0-2|/2 = 100% > 50%
    r = client.patch(f"/api/schedules/{sid}", json={"params": {"city": "Nowhere"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    second = _run_now(client, token, sid)
    assert second["row_count"] == 0
    run_id = _latest_run_id(client, token, sid)

    items = _row_change_notifications(client, token)
    assert len(items) == 1
    n = items[0]
    assert n["kind"] == KIND_ROW_CHANGE
    assert n["title"] == "行数异常：流程「城市客户查询」本次 0 行，上次 2 行"
    assert "100%" in n["body"]
    assert "阈值 50%" in n["body"]
    assert f"运行 #{run_id}" in n["body"]
    assert n["flow_id"] == flow_id  # 点击跳转 /monitor?flow_id=N
    assert n["read"] is False


def test_row_change_within_threshold_no_notification(client, external_db):
    """差异 ≤ 阈值不发：2 行 → 1 行 = 50%，恰好等于默认阈值 50 → 不发。

    阈值放宽到 80% 后：1 行 → 0 行 = 100% > 80% → 告警（基准=最近成功 1 行）。
    """
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, {"city": "Beijing"})

    _run_now(client, token, sid)  # 2 行
    r = client.patch(f"/api/schedules/{sid}", json={"params": {"city": "Shanghai"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    second = _run_now(client, token, sid)  # Shanghai → Bob 1 行，|1-2|/2 = 50% = 阈值
    assert second["row_count"] == 1
    assert _row_change_notifications(client, token) == []  # 恰好等于阈值不发

    # 阈值放宽到 80%：50% 差异仍不发（2 行 → 1 行已发生过；再跑 1 行差异 0）
    assert _set_threshold(client, token, 80).status_code == 200
    third = _run_now(client, token, sid)  # 还是 1 行，差异 0
    assert third["row_count"] == 1
    assert _row_change_notifications(client, token) == []

    # 1 行 → 0 行 = 100% > 80% → 告警（对比基准 = 最近成功 Shanghai 1 行）
    r = client.patch(f"/api/schedules/{sid}", json={"params": {"city": "Nowhere"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    fourth = _run_now(client, token, sid)
    assert fourth["row_count"] == 0
    items = _row_change_notifications(client, token)
    assert len(items) == 1, [i["title"] for i in items]
    assert "本次 0 行，上次 1 行" in items[0]["title"]
    assert "100%" in items[0]["body"]


def test_row_change_first_run_no_notification(client, external_db):
    """只有一次运行（无上一次成功基准）→ 不发。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, {"city": "Beijing"})
    first = _run_now(client, token, sid)
    assert first["row_count"] == 2
    assert _row_change_notifications(client, token) == []


def test_row_change_failed_run_no_notification(client, external_db):
    """失败运行不发告警，且不作为「上一次成功」基准污染对比。

    成功 2 行 → 流程软删除后 tick 触发失败（error 运行落库）→ 恢复流程再成功跑
    0 行：告警对比基准仍是第一次的 2 行（error 运行被排除）。
    """
    from datetime import datetime, timedelta, timezone

    from app.scheduler import tick_due_schedules

    UTC = timezone.utc

    def _rewind_and_tick(sid):
        from app import db as db_module
        from app.models import FlowSchedule

        with db_module.SessionLocal() as db:
            s = db.get(FlowSchedule, sid)
            s.next_run_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
            db.commit()
        return tick_due_schedules()

    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, {"city": "Beijing"})

    _run_now(client, token, sid)  # 成功 2 行

    # 软删除流程 → tick 触发失败（异常路径记录 error 运行，走 schedule_failed 通知）
    r = client.delete(f"/api/flows/{flow_id}", headers=_auth(token))
    assert r.status_code == 204, r.text
    res = _rewind_and_tick(sid)
    assert res["executed"][0]["status"] == "error"
    assert _row_change_notifications(client, token) == []  # 失败运行不发 row_change

    # 恢复流程 → 成功跑 0 行：对比基准 = 第一次 2 行（error 运行不参与）
    r = client.post(f"/api/flows/{flow_id}/restore", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/schedules/{sid}", json={"params": {"city": "Nowhere"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    res = _rewind_and_tick(sid)
    assert res["executed"][0]["status"] == "ok"
    assert res["executed"][0]["row_count"] == 0
    items = _row_change_notifications(client, token)
    assert len(items) == 1
    assert "上次 2 行" in items[0]["title"]


def test_row_change_threshold_zero_disables(client, external_db):
    """阈值 0 = 关闭差异告警：即使 100% 差异也不发。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, {"city": "Beijing"})

    assert _set_threshold(client, token, 0).status_code == 200
    _run_now(client, token, sid)  # 2 行
    r = client.patch(f"/api/schedules/{sid}", json={"params": {"city": "Nowhere"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    second = _run_now(client, token, sid)  # 0 行，差异 100%
    assert second["row_count"] == 0
    assert _row_change_notifications(client, token) == []


def test_row_change_threshold_invalid_db_value_falls_back(client, external_db):
    """DB 脏值（非数字）→ 回落默认 50：差异 100% 仍告警。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, {"city": "Beijing"})

    from app import db as db_module
    from app.models import AppSetting

    with db_module.SessionLocal() as db:
        db.add(AppSetting(key="row_change_threshold_percent", value="not-a-number"))
        db.commit()

    _run_now(client, token, sid)  # 2 行
    r = client.patch(f"/api/schedules/{sid}", json={"params": {"city": "Nowhere"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    second = _run_now(client, token, sid)
    assert second["row_count"] == 0
    items = _row_change_notifications(client, token)
    assert len(items) == 1  # 脏值回落 50 → 100% 差异告警
    assert "阈值 50%" in items[0]["body"]


def test_row_change_threshold_api_crud_and_audit(client):
    """GET/PUT /api/settings/row-change-threshold：默认 50 / 合法值生效 / 负数 422 / 审计。"""
    token = _login(client)

    # 默认 50
    r = client.get("/api/settings/row-change-threshold", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"row_change_threshold_percent": 50}

    # 合法值生效
    r = _set_threshold(client, token, 10)
    assert r.status_code == 200
    assert r.json() == {"row_change_threshold_percent": 10}
    r = client.get("/api/settings/row-change-threshold", headers=_auth(token))
    assert r.json() == {"row_change_threshold_percent": 10}

    # 0 = 关闭（合法）
    r = _set_threshold(client, token, 0)
    assert r.status_code == 200
    assert r.json() == {"row_change_threshold_percent": 0}

    # 负数 → 422（schema ge=0 拒绝，不落库）
    r = _set_threshold(client, token, -1)
    assert r.status_code == 422, r.text
    r = client.get("/api/settings/row-change-threshold", headers=_auth(token))
    assert r.json() == {"row_change_threshold_percent": 0}

    # 非数字 → 422
    r = client.put(
        "/api/settings/row-change-threshold",
        json={"row_change_threshold_percent": "abc"},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text

    # 审计留痕
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.action == "update", AuditLog.resource_type == "setting")
            .all()
        )
        assert len(rows) >= 2  # 10 与 0 各一条
        assert any((r.detail or {}).get("key") == "row_change_threshold_percent" for r in rows)
