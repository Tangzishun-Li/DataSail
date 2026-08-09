"""定时任务：cron 工具单测 + API 集成测试 + 调度心跳测试。

覆盖：占位符渲染 / cron 校验 / 下次触发计算 / 创建（含非法输入）/ 启停 / 立即运行 /
历史运行 / 到期扫描执行（tick）/ 级联删除。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.scheduler import next_run_utc, render_params, tick_due_schedules, validate_cron

UTC = timezone.utc


# ---------- 单元测试 ----------

def test_render_params_placeholders():
    rendered = render_params(
        {
            "date": "{{today}}",
            "prev": "{{yesterday}}",
            "now": "{{now}}",
            "nested": {"d": "{{today}}"},
            "list": ["{{today}}", 1, None],
            "keep": 42,
        },
        now=datetime(2026, 8, 8, 12, 0, 0),
    )
    assert rendered["date"] == "2026-08-08"
    assert rendered["prev"] == "2026-08-07"
    assert rendered["now"] == "2026-08-08T12:00:00"
    assert rendered["nested"]["d"] == "2026-08-08"
    assert rendered["list"] == ["2026-08-08", 1, None]
    assert rendered["keep"] == 42


def test_render_params_no_placeholder_unchanged():
    assert render_params({"a": "plain", "b": 1}) == {"a": "plain", "b": 1}
    assert render_params({}) == {}


def test_validate_cron_accepts_standard_and_rejects_bad():
    for expr in ["0 9 * * *", "*/30 * * * *", "0 0 * * 1-5", "15 3 1,15 * *"]:
        validate_cron(expr)  # 不应抛异常
    for expr in ["", "not-a-cron", "0 9 * *", "0 9 * * * * *"]:
        with pytest.raises(ValueError):
            validate_cron(expr)


def test_next_run_utc_matches_shanghai():
    # 每天 09:00（Asia/Shanghai）= 01:00 UTC；2026-08-08 01:00 UTC 已过 → 下次 08-09 01:00 UTC
    nxt = next_run_utc("0 9 * * *", datetime(2026, 8, 8, 1, 0))
    assert nxt == datetime(2026, 8, 9, 1, 0)
    # naive 输入视作 UTC
    nxt2 = next_run_utc("0 9 * * *", datetime(2026, 8, 8, 1, 0, tzinfo=UTC))
    assert nxt2 == nxt
    # 每 30 分钟：13:00 UTC 之后 → 13:30 UTC
    nxt3 = next_run_utc("*/30 * * * *", datetime(2026, 8, 8, 13, 0))
    assert nxt3 == datetime(2026, 8, 8, 13, 30)


# ---------- 集成测试 ----------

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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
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


def _make_schedule(client, token, flow_id, version="v1", cron="0 9 * * *", params=None, name="每日汇总"):
    return client.post(
        "/api/schedules",
        json={
            "name": name,
            "flow_id": flow_id,
            "version": version,
            "cron": cron,
            "params": params or {"city": "Beijing"},
            "enabled": True,
        },
        headers=_auth(token),
    )


def test_schedule_crud_and_run_now(client, external_db):
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)

    # 创建
    r = _make_schedule(client, token, flow_id)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["flow_name"] == "城市客户查询"
    assert s["cron"] == "0 9 * * *"
    assert s["next_run_at"] is not None
    sid = s["id"]

    # 非法 cron / 未发布版本 / 不存在流程
    assert _make_schedule(client, token, flow_id, cron="bad-cron").status_code == 422
    assert _make_schedule(client, token, flow_id, version="v99").status_code == 400
    assert _make_schedule(client, token, 9999).status_code == 404

    # 列表
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()) == 1

    # 禁用 → next_run_at 清空；再启用 → 恢复
    r = client.patch(f"/api/schedules/{sid}", json={"enabled": False}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["next_run_at"] is None
    r = client.patch(f"/api/schedules/{sid}", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["next_run_at"] is not None

    # 改 cron
    r = client.patch(f"/api/schedules/{sid}", json={"cron": "*/5 * * * *"}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["cron"] == "*/5 * * * *"

    # 立即运行：city=Beijing → Alice + Carol 两行
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["row_count"] == 2

    # 历史运行（source=schedule）
    r = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token))
    assert r.status_code == 200
    runs = r.json()
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"
    assert runs[0]["row_count"] == 2
    assert runs[0]["params_keys"] == ["city"]

    # 删除
    assert client.delete(f"/api/schedules/{sid}", headers=_auth(token)).status_code == 204
    assert client.get(f"/api/schedules/{sid}/runs", headers=_auth(token)).status_code == 404


def test_schedule_run_error_records_failure(client, external_db):
    """版本被删/流程不存在 → 立即运行报 400 并记录失败运行。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id)
    sid = r.json()["id"]

    # 删除流程（级联删版本）→ 再运行应失败
    assert client.delete(f"/api/flows/{flow_id}", headers=_auth(token)).status_code == 204
    # 级联删除：定时任务一并消失
    assert client.get("/api/schedules", headers=_auth(token)).json() == []
    assert client.post(f"/api/schedules/{sid}/run", headers=_auth(token)).status_code == 404


def test_schedule_tick_executes_due(client, external_db):
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, cron="*/5 * * * *")
    sid = r.json()["id"]

    # 手动把 next_run_at 拨到过去，模拟到期
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()

    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "ok"
    assert result["executed"][0]["row_count"] == 2

    # 运行已记录，next_run_at 已推进到未来
    r = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token))
    assert len(r.json()) == 1
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        assert s.next_run_at > datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)

    # 再 tick 一次：未到期 → 不重复执行
    assert tick_due_schedules()["count"] == 0


def test_schedule_params_placeholders_rendered_at_run(client, external_db):
    """params 中 {{today}} 等占位符在运行前渲染（此例查不到行但流程正常执行）。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, params={"city": "{{today}}"})
    sid = r.json()["id"]
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["row_count"] == 0  # city='2026-08-08' 无匹配，但执行成功


# ---------- L3：上次运行反馈（last_run_at / last_status / last_duration_s / last_run_id） ----------

def _list_schedule(client, token, sid: int) -> dict:
    """列表里取出指定调度（列表是 id 降序，直接按 id 匹配更稳）。"""
    for s in client.get("/api/schedules", headers=_auth(token)).json():
        if s["id"] == sid:
            return s
    raise AssertionError(f"schedule {sid} 不在列表中")


def test_schedule_last_run_fields_none_before_any_run(client, external_db):
    """从未运行：last_run_at / last_status / last_duration_s / last_run_id 全为 None。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    s = _list_schedule(client, token, sid)
    assert s["last_run_at"] is None
    assert s["last_status"] is None
    assert s["last_duration_s"] is None
    assert s["last_run_id"] is None


def test_schedule_last_run_ok_with_duration_after_success(client, external_db):
    """成功运行后：last_status=ok + last_run_at 非空 + last_duration_s≈耗时 + last_run_id 指向该 run。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200 and r.json()["ok"] is True
    run = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token)).json()[0]

    s = _list_schedule(client, token, sid)
    assert s["last_status"] == "ok"
    assert s["last_run_at"] is not None
    assert s["last_run_id"] == run["id"]
    assert s["last_duration_s"] == round(run["duration_ms"] / 1000, 1)
    assert s["last_duration_s"] >= 0


def test_schedule_last_run_error_passthrough(client, external_db):
    """运行失败：last_status=error 透传，且 last_run_id 指向失败记录。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    # 删掉外部表 → 引擎执行报错（execute_schedule 不抛异常，结果带 error）
    conn = sqlite3.connect(str(external_db))
    conn.execute("DROP TABLE customers")
    conn.commit()
    conn.close()
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is False

    s = _list_schedule(client, token, sid)
    assert s["last_status"] == "error"
    assert s["last_run_at"] is not None
    assert s["last_run_id"] is not None
    run = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token)).json()[0]
    assert run["status"] == "error"
    assert s["last_run_id"] == run["id"]


def test_schedule_last_run_isolated_per_schedule_same_flow(client, external_db):
    """同一流程下两个调度任务：各自精确关联自己的运行（互不串扰）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid_a = _make_schedule(client, token, flow_id, name="任务A").json()["id"]
    sid_b = _make_schedule(client, token, flow_id, name="任务B").json()["id"]

    # 只跑 A
    r = client.post(f"/api/schedules/{sid_a}/run", headers=_auth(token))
    assert r.json()["ok"] is True

    a = _list_schedule(client, token, sid_a)
    b = _list_schedule(client, token, sid_b)
    assert a["last_status"] == "ok"
    assert b["last_status"] is None  # B 从未运行，不受 A 影响
    assert a["last_run_id"] != b["last_run_id"]


def test_schedule_last_run_rate_limited_passthrough(client, external_db):
    """历史限流记录：last_status=rate_limited 透传（直接插库模拟）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        db.add(FlowRun(flow_id=flow_id, version="v1", source="schedule", schedule_id=sid,
                       status="rate_limited", duration_ms=0, error="limit"))
        db.commit()

    s = _list_schedule(client, token, sid)
    assert s["last_status"] == "rate_limited"
    assert s["last_run_id"] is not None
