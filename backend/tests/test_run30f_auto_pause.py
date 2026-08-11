"""Run30-F：调度连续失败自动暂停（熔断）。

覆盖验收逐条：
- 连续失败 N 次（N=阈值，默认 5）→ 自动 enabled=False + 站内通知 + 审计；
- 中途成功 → 计数清零不暂停；
- 取消不计（不增不清）；
- 手动恢复启用（PATCH enabled=true）→ 计数清零；
- 阈值配置项生效（settings_store + PUT /api/settings/schedule-auto-pause，白名单校验）；
- 重试语义：单次触发内重试仍失败只计 1 次「最终失败」；
- tick 执行异常路径同样计数并熔断（流程被删/改坏是反复失败刷屏的主来源）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.scheduler import tick_due_schedules

UTC = timezone.utc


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


def _good_flow(client, token, external_db, name="正常流程") -> tuple[int, str]:
    """连真实外部库（conftest orders 表）→ 运行必然成功。"""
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
                "label": "查订单",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT id, amount, status FROM orders WHERE region = 'east'",
                    "params": {},
                },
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


def _make_schedule(client, token, flow_id, *, name="熔断测试", cron="*/5 * * * *", max_retries=0) -> int:
    r = client.post(
        "/api/schedules",
        json={
            "name": name,
            "flow_id": flow_id,
            "version": "v1",
            "cron": cron,
            "params": {},
            "enabled": True,
            "max_retries": max_retries,
            "retry_delay_minutes": 3,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get_schedule(client, token, sid: int) -> dict:
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    return next(s for s in r.json() if s["id"] == sid)


def _run_now(client, token, sid: int) -> dict:
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _rewind_next_run(client, sid: int):
    """把 next_run_at 拨回过去，模拟到期触发。"""
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()


# ---------- 1) 连续失败 N 次 → 自动暂停 + 通知 + 审计 ----------

def test_auto_pause_after_threshold_default5(client):
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    sid = _make_schedule(client, token, flow_id)

    # 默认阈值配置 = 5（settings_store 未设置回落默认）
    r = client.get("/api/settings/schedule-auto-pause", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"schedule_auto_pause_threshold": 5}

    for i in range(1, 5):
        body = _run_now(client, token, sid)
        assert body["status"] == "error"
        assert body["auto_paused"] is False  # 未达阈值不暂停
        s = _get_schedule(client, token, sid)
        assert s["consecutive_failures"] == i
        assert s["enabled"] is True

    # 第 5 次（=阈值）→ 自动暂停
    body = _run_now(client, token, sid)
    assert body["status"] == "error"
    assert body["auto_paused"] is True
    s = _get_schedule(client, token, sid)
    assert s["enabled"] is False
    assert s["consecutive_failures"] == 5
    assert s["next_run_at"] is None

    # 站内通知（kind=schedule_auto_paused，文案注明次数与阈值）
    r = client.get("/api/notifications?kind=schedule_auto_paused", headers=_auth(token))
    assert r.status_code == 200
    items = [n for n in r.json()["items"] if n["schedule_id"] == sid]
    assert len(items) >= 1
    assert "已自动暂停" in items[0]["title"]
    assert "连续失败 5 次" in items[0]["body"] and "阈值 5" in items[0]["body"]

    # 审计（system 行为，action=auto_pause）
    r = client.get("/api/admin/audit-logs?action=auto_pause", headers=_auth(token))
    assert r.status_code == 200
    total = r.json().get("total", 0)
    assert total >= 1

    # 已暂停 → tick 不再执行
    assert tick_due_schedules()["count"] == 0


# ---------- 2) 中途成功 → 计数清零不暂停 ----------

def test_success_midway_clears_counter(client, external_db):
    token = _login(client)
    flow_id, _ = _failing_flow(client, token, name="先坏后好")
    sid = _make_schedule(client, token, flow_id)

    _run_now(client, token, sid)
    _run_now(client, token, sid)
    assert _get_schedule(client, token, sid)["consecutive_failures"] == 2
    assert _get_schedule(client, token, sid)["enabled"] is True

    # 修好流程：换掉 DSL → 发布 v2 → 调度升级到 v2 → 运行成功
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
                "label": "查订单",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT id, amount, status FROM orders WHERE region = 'east'",
                    "params": {},
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "先坏后好", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/schedules/{sid}", json={"version": "v2"}, headers=_auth(token))
    assert r.status_code == 200, r.text

    body = _run_now(client, token, sid)
    assert body["status"] == "ok"
    s = _get_schedule(client, token, sid)
    assert s["consecutive_failures"] == 0  # 成功清零
    assert s["enabled"] is True  # 中途成功不暂停
    # 连续失败从未达阈值 → 无自动暂停通知
    r = client.get("/api/notifications?kind=schedule_auto_paused", headers=_auth(token))
    assert not [n for n in r.json()["items"] if n["schedule_id"] == sid]


# ---------- 3) 取消不计（不增不清） ----------

def test_cancelled_run_not_counted(client, monkeypatch):
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    sid = _make_schedule(client, token, flow_id)
    _run_now(client, token, sid)
    assert _get_schedule(client, token, sid)["consecutive_failures"] == 1

    # 取消：引擎返回 cancelled 结果（execute_schedule 判定不计数）
    from types import SimpleNamespace

    fake_result = SimpleNamespace(
        error="执行到一半被取消",
        cancelled=True,
        duration_ms=12,
        output={},
        node_durations={},
        node_outputs={},
        node_cached={},
    )

    class _FakeEngine:
        def run(self, f, params):
            return fake_result

    monkeypatch.setattr("app.scheduler.build_engine", lambda db, cancel_check=None: _FakeEngine())
    body = _run_now(client, token, sid)
    assert body["status"] == "cancelled"
    s = _get_schedule(client, token, sid)
    assert s["consecutive_failures"] == 1  # 取消不增
    assert s["enabled"] is True  # 取消不清零也不触发暂停


# ---------- 4) 手动恢复启用 → 计数清零 ----------

def test_manual_enable_clears_counter(client):
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    sid = _make_schedule(client, token, flow_id)
    for _ in range(5):
        _run_now(client, token, sid)
    s = _get_schedule(client, token, sid)
    assert s["enabled"] is False and s["consecutive_failures"] == 5

    # 手动 PATCH enabled=true（现有恢复路径）→ 计数清零 + next_run_at 恢复
    r = client.patch(f"/api/schedules/{sid}", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is True
    assert body["consecutive_failures"] == 0
    assert body["next_run_at"] is not None

    # 重新计数起点为 0：再失败 2 次仍未暂停
    _run_now(client, token, sid)
    _run_now(client, token, sid)
    s = _get_schedule(client, token, sid)
    assert s["consecutive_failures"] == 2 and s["enabled"] is True


# ---------- 5) 阈值配置项生效（settings_store + API 白名单） ----------

def test_threshold_config_effective(client):
    token = _login(client)

    # 白名单档位 3 → 生效
    r = client.put(
        "/api/settings/schedule-auto-pause",
        json={"schedule_auto_pause_threshold": 3},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"schedule_auto_pause_threshold": 3}
    # 非法值（不在白名单 [3,5,8,10]）→ 不落库，回退当前生效值
    r = client.put(
        "/api/settings/schedule-auto-pause",
        json={"schedule_auto_pause_threshold": 7},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert r.json() == {"schedule_auto_pause_threshold": 3}
    r = client.get("/api/settings/schedule-auto-pause", headers=_auth(token))
    assert r.json() == {"schedule_auto_pause_threshold": 3}
    # 非管理员不可改（require_admin）
    r = client.post(
        "/api/users",
        json={"username": "u30f", "password": "u30fPass2026", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r2 = client.post("/api/auth/login", json={"username": "u30f", "password": "u30fPass2026"})
    assert r2.status_code == 200
    ut = r2.json()["access_token"]
    assert client.get("/api/settings/schedule-auto-pause", headers=_auth(ut)).status_code == 403
    assert client.put(
        "/api/settings/schedule-auto-pause",
        json={"schedule_auto_pause_threshold": 5},
        headers=_auth(ut),
    ).status_code == 403

    # 阈值 3：3 次失败即熔断
    flow_id, _ = _failing_flow(client, token)
    sid = _make_schedule(client, token, flow_id)
    for i in range(1, 3):
        _run_now(client, token, sid)
        s = _get_schedule(client, token, sid)
        assert s["enabled"] is True and s["consecutive_failures"] == i
    _run_now(client, token, sid)
    s = _get_schedule(client, token, sid)
    assert s["enabled"] is False and s["consecutive_failures"] == 3
    assert s["auto_pause_threshold"] == 3  # 列表行携带生效阈值（前端 tooltip 用）


# ---------- 6) 重试语义：单次触发内重试仍失败只计 1 次最终失败 ----------

def test_retry_chain_counts_final_failure_once(client):
    token = _login(client)
    flow_id, _ = _failing_flow(client, token)
    sid = _make_schedule(client, token, flow_id, max_retries=2)

    # 第 1 次触发：失败进入重试（retrying=True）→ 不计
    body = _run_now(client, token, sid)
    assert body["status"] == "error" and body["retrying"] is True
    assert _get_schedule(client, token, sid)["consecutive_failures"] == 0

    # 第 2 次触发（tick 重试）：仍失败继续重试 → 不计
    _rewind_next_run(client, sid)
    result = tick_due_schedules()
    assert result["executed"][0]["status"] == "error"
    assert result["executed"][0]["retrying"] is True
    assert _get_schedule(client, token, sid)["consecutive_failures"] == 0

    # 第 3 次触发：重试额度耗尽 → 最终失败，计 1 次
    _rewind_next_run(client, sid)
    result = tick_due_schedules()
    assert result["executed"][0]["status"] == "error"
    assert result["executed"][0]["retrying"] is False
    assert _get_schedule(client, token, sid)["consecutive_failures"] == 1

    # 继续 12 个周期（每 3 次触发 = 1 次最终失败：重试 2 次 + 耗尽 1 次）
    # → 累计 5 次最终失败 → 熔断
    for _ in range(12):
        _rewind_next_run(client, sid)
        tick_due_schedules()
    s = _get_schedule(client, token, sid)
    assert s["consecutive_failures"] == 5
    assert s["enabled"] is False


# ---------- 7) tick 执行异常路径同样计数并熔断（流程被删/改坏场景） ----------

def test_tick_exception_path_counts_and_pauses(client, external_db):
    token = _login(client)
    flow_id, _ = _good_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id)

    # 软删除流程 → tick 执行抛异常（execute_schedule 前置校验 ValueError）
    assert client.delete(f"/api/flows/{flow_id}", headers=_auth(token)).status_code == 204

    for i in range(1, 5):
        _rewind_next_run(client, sid)
        result = tick_due_schedules()
        assert result["executed"][0]["status"] == "error"
        assert "已删除" in result["executed"][0]["error"]
        s = _get_schedule(client, token, sid)
        assert s["consecutive_failures"] == i and s["enabled"] is True

    # 第 5 次异常 → 熔断
    _rewind_next_run(client, sid)
    result = tick_due_schedules()
    assert result["executed"][0]["status"] == "error"
    s = _get_schedule(client, token, sid)
    assert s["consecutive_failures"] == 5
    assert s["enabled"] is False
    assert s["next_run_at"] is None

    r = client.get("/api/notifications?kind=schedule_auto_paused", headers=_auth(token))
    assert any(n["schedule_id"] == sid for n in r.json()["items"])
