"""Run 19 N1：归档流程阻断自动触发（调度 / Webhook / API Key 三通道）。

背景：归档此前只影响列表可见性（flows.py 列表过滤 archived），所有自动触发
通道都不检查归档——调度照常 tick、Webhook/API Key 照常触发运行，归档后数据
仍在被悄悄更新/产生运行记录，与归档语义相悖。

覆盖：
- 归档联动停调度：patch_flow 设 archived=true → 该流程所有 FlowSchedule.enabled
  置 false，审计 detail 注明「归档自动停用 N 个调度」；取消归档不自动恢复
- 归档后 API Key 触发开放端口 403、Webhook 公开端点 403（detail 明确提示）
- scheduler 对遗留 enabled 的归档流程防御性跳过（不产生运行记录）
- 归档流程手动试运行（debug-run）不受影响（手动通道保留）
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow_dsl() -> dict:
    """常量 → 输出（无外部库依赖，任意环境可执行）。"""
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_flow(client, headers, name: str = "N1归档流程") -> int:
    r = client.post("/api/flows", json={"name": name, "dsl": _make_flow_dsl()}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish(client, headers, flow_id: int) -> None:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 200, r.text


def _make_schedule(client, headers, flow_id: int, name: str = "每日汇总") -> int:
    r = client.post(
        "/api/schedules",
        json={
            "name": name,
            "flow_id": flow_id,
            "version": "v1",
            "cron": "0 9 * * *",
            "params": {},
            "enabled": True,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _schedules(client, headers) -> list[dict]:
    r = client.get("/api/schedules", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _archive(client, headers, flow_id: int, archived: bool = True):
    r = client.patch(f"/api/flows/{flow_id}", json={"archived": archived}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _audit_items(client, headers, **params) -> list[dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _schedule_runs_total(client, headers) -> int:
    r = client.get("/api/runs?source=schedule", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["total"]


# ---------- ① 归档联动停调度（含审计记录） ----------

def test_archive_disables_schedules_with_audit_note(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)
    _publish(client, headers, flow_id)
    sid1 = _make_schedule(client, headers, flow_id, name="调度A")
    sid2 = _make_schedule(client, headers, flow_id, name="调度B")

    assert all(s["enabled"] for s in _schedules(client, headers))

    _archive(client, headers, flow_id, archived=True)

    # 两个调度 enabled 均被置 false
    items = {s["id"]: s for s in _schedules(client, headers)}
    assert items[sid1]["enabled"] is False
    assert items[sid2]["enabled"] is False

    # 审计记录 detail 注明「归档自动停用 N 个调度」
    rows = _audit_items(client, headers, action="update", resource="flow")
    entry = next(r for r in rows if r["resource_id"] == flow_id and r["detail"].get("archived") is True)
    assert entry["detail"]["note"] == "归档自动停用 2 个调度", entry["detail"]


def test_unarchive_does_not_restore_schedules(client):
    """取消归档不自动恢复调度（保守）：enabled 保持 false，需用户手动重新启用。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)
    _publish(client, headers, flow_id)
    sid = _make_schedule(client, headers, flow_id)

    _archive(client, headers, flow_id, archived=True)
    assert _schedules(client, headers)[0]["enabled"] is False

    _archive(client, headers, flow_id, archived=False)
    items = {s["id"]: s for s in _schedules(client, headers)}
    assert items[sid]["enabled"] is False

    # 手动重新启用仍可行（用户显式恢复）
    r = client.patch(f"/api/schedules/{sid}", json={"enabled": True}, headers=headers)
    assert r.status_code == 200
    assert r.json()["enabled"] is True


# ---------- ② 归档后 API Key / Webhook 触发 403 ----------

def test_archived_flow_api_key_trigger_403(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)
    _publish(client, headers, flow_id)

    r = client.post("/api/apikeys", json={"name": "N1Key", "flow_id": flow_id}, headers=headers)
    assert r.status_code == 201, r.text
    raw_key = r.json()["key"]

    # 归档前：正常触发
    r = client.post(
        f"/api/open/{flow_id}/v1", json={}, headers={"Authorization": f"Bearer {raw_key}"}
    )
    assert r.status_code == 200, r.text

    _archive(client, headers, flow_id, archived=True)

    # 归档后：API Key 触发 403（明确状态，非 404）
    r = client.post(
        f"/api/open/{flow_id}/v1", json={}, headers={"Authorization": f"Bearer {raw_key}"}
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "流程已归档，无法触发运行"

    # 登录态 GET 触发同样 403
    r = client.get(f"/api/open/{flow_id}/v1", headers=headers)
    assert r.status_code == 403, r.text

    # 403 不产生运行记录（归档后不再被悄悄执行）
    r = client.get("/api/runs?source=open", headers=headers)
    assert r.status_code == 200
    assert r.json()["total"] == 1  # 仅归档前那一次


def test_archived_flow_webhook_trigger_403(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)
    _publish(client, headers, flow_id)

    r = client.post(f"/api/flows/{flow_id}/webhook", headers=headers)
    assert r.status_code == 200, r.text
    url = r.json()["url"]

    # 归档前：正常触发
    r = client.post(url, json={})
    assert r.status_code == 200, r.text

    _archive(client, headers, flow_id, archived=True)

    # 归档后：Webhook 公开端点 403（不 404）
    r = client.post(url, json={})
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "流程已归档，无法触发运行"

    # 403 不产生运行记录、不新增投递日志（仅归档前那次成功的 1 条）
    r = client.get("/api/runs?source=webhook", headers=headers)
    assert r.json()["total"] == 1  # 仅归档前那一次
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=headers)
    assert len(r.json()["items"]) == 1


# ---------- ③ scheduler 防御性跳过遗留 enabled 调度 ----------

def test_scheduler_skips_archived_flow_with_leftover_enabled(client):
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)
    _publish(client, headers, flow_id)
    sid = _make_schedule(client, headers, flow_id)

    # 归档（联动停用调度）后，手动重新启用模拟「遗留 enabled 的历史调度」
    _archive(client, headers, flow_id, archived=True)
    r = client.patch(f"/api/schedules/{sid}", json={"enabled": True}, headers=headers)
    assert r.status_code == 200
    assert r.json()["enabled"] is True
    assert r.json()["next_run_at"] is not None

    # 把 next_run_at 拨到过去，模拟到期
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()

    from app.scheduler import tick_due_schedules

    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "skipped"
    assert result["executed"][0]["reason"] == "archived"

    # 不产生任何运行记录
    assert _schedule_runs_total(client, headers) == 0

    # next_run_at 已推进到未来（不会每次 tick 反复命中）
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        assert s.next_run_at > datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)


def test_scheduler_skips_archived_flow_manual_run_now(client):
    """归档流程的调度「立即运行」同样被跳过（execute_schedule 统一拦截）。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)
    _publish(client, headers, flow_id)
    sid = _make_schedule(client, headers, flow_id)

    _archive(client, headers, flow_id, archived=True)

    r = client.post(f"/api/schedules/{sid}/run", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["status"] == "skipped"

    assert _schedule_runs_total(client, headers) == 0


# ---------- ⑤ 手动通道不受影响 ----------

def test_archived_flow_manual_debug_run_still_works(client):
    """归档流程仍可手动试运行/编辑（debug-run 与 PUT 保存不受影响）。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _make_flow(client, headers)

    _archive(client, headers, flow_id, archived=True)

    # 手动试运行照常
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["output"]["count"] == 2

    # 编辑保存照常
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "N1归档后仍可编辑", "dsl": _make_flow_dsl()},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "N1归档后仍可编辑"
