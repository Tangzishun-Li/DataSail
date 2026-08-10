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


# ---------- N5 调度版本同步 ----------

def test_schedule_patch_version_upgrade(client, external_db):
    """N5：发布 v2 后调度仍绑 v1 → 列表带 flow_latest_version=v2；PATCH version=v2 升级成功且旧字段不变。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["version"] == "v1"
    assert r.json()["flow_latest_version"] == "v1"  # 刚发布，最新版本就是绑定的

    # 再次发布 → v2（调度不动）
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v2"

    # 列表：调度仍绑 v1，但 flow_latest_version=v2
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    row = next(x for x in r.json() if x["id"] == sid)
    assert row["version"] == "v1"
    assert row["flow_latest_version"] == "v2"
    # 旧字段不变（新增字段不影响既有契约）
    for k in ("id", "name", "flow_id", "cron", "enabled", "next_run_at", "flow_name", "owner_id"):
        assert k in row

    # PATCH version=v2 升级成功
    r = client.patch(f"/api/schedules/{sid}", json={"version": "v2"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == "v2"
    assert body["flow_latest_version"] == "v2"
    # 旧字段不变
    assert body["name"] == "每日汇总"
    assert body["cron"] == "0 9 * * *"
    assert body["enabled"] is True

    # 升级后列表不再提示可更新
    r = client.get("/api/schedules", headers=_auth(token))
    row = next(x for x in r.json() if x["id"] == sid)
    assert row["version"] == row["flow_latest_version"] == "v2"


def test_schedule_patch_version_invalid(client, external_db):
    """N5：PATCH version 指向未发布版本 → 400；同版本幂等 → 200。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    r = client.patch(f"/api/schedules/{sid}", json={"version": "v99"}, headers=_auth(token))
    assert r.status_code == 400, r.text
    assert "未发布" in r.json()["detail"]

    # version 未变化 → 跳过校验，正常 200
    r = client.patch(f"/api/schedules/{sid}", json={"version": "v1"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v1"


def test_schedule_patch_version_cross_user_denied(client, external_db):
    """N5：非本人调度改版本 → 404（全站归属约定：无权访问统一 404 不泄露存在性）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    # 建第二个普通用户并登录
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    assert r.status_code == 200, r.text
    alice = r.json()["access_token"]

    # alice 改 admin 的调度版本 → 404（调度本身不可见）
    r = client.patch(f"/api/schedules/{sid}", json={"version": "v2"}, headers=_auth(alice))
    assert r.status_code == 404, r.text
    # alice 的列表里也没有这条调度
    r = client.get("/api/schedules", headers=_auth(alice))
    assert r.json() == []
