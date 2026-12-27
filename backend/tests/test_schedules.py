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


def _make_schedule(client, token, flow_id, version="v1", cron="0 9 * * *", params=None, name="每日汇总", enabled=True):
    return client.post(
        "/api/schedules",
        json={
            "name": name,
            "flow_id": flow_id,
            "version": version,
            "cron": cron,
            "params": params or {"city": "Beijing"},
            "enabled": enabled,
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

    # H6 软删除：流程进回收站，定时任务保留但引用失效 → 立即运行 400
    assert client.delete(f"/api/flows/{flow_id}", headers=_auth(token)).status_code == 204
    schedules = client.get("/api/schedules", headers=_auth(token)).json()
    assert len(schedules) == 1  # 任务本身保留（可自行删除；流程恢复后原样可跑）
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 400
    assert "已删除" in r.json()["detail"]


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


# ---------- K3：复制调度 + 批量启停（运维治理） ----------

def test_schedule_duplicate_inherits_fields(client, external_db):
    """复制：flow_id/version/cron/params/重试配置整体继承，名称追加「（副本）」，响应结构同 ScheduleOut。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(
        client, token, flow_id, cron="*/10 * * * *",
        params={"city": "Beijing", "tag": "{{today}}"},
        name="每日汇总",
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    r = client.post(f"/api/schedules/{sid}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["name"] == "每日汇总（副本）"
    assert copy["id"] != sid
    assert copy["flow_id"] == flow_id
    assert copy["flow_name"] == "城市客户查询"
    assert copy["version"] == version
    assert copy["cron"] == "*/10 * * * *"
    assert copy["params"] == {"city": "Beijing", "tag": "{{today}}"}  # 参数模板继承
    assert copy["max_retries"] == 0 and copy["retry_delay_minutes"] == 5
    # 列表出现 2 条（副本 + 源）
    lst = client.get("/api/schedules", headers=_auth(token)).json()
    assert [s["name"] for s in lst] == ["每日汇总（副本）", "每日汇总"]


def test_schedule_duplicate_defaults_disabled(client, external_db):
    """副本默认停用（enabled=False、next_run_at=None），源任务不受影响。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, params={"city": "Shanghai"})
    sid = r.json()["id"]
    assert r.json()["enabled"] is True and r.json()["next_run_at"] is not None

    copy = client.post(f"/api/schedules/{sid}/duplicate", headers=_auth(token)).json()
    assert copy["enabled"] is False
    assert copy["next_run_at"] is None

    # 副本与源独立：启用副本只影响副本；再停用副本不影响源
    r = client.patch(f"/api/schedules/{copy['id']}", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert r.json()["next_run_at"] is not None
    src = client.get("/api/schedules", headers=_auth(token)).json()
    src_row = next(s for s in src if s["id"] == sid)
    assert src_row["enabled"] is True  # 源仍保持启用


def test_schedule_duplicate_ownership_denied(client, external_db):
    """越权：普通用户复制他人调度被拒（沿用 get_owned_or_404 统一 404 不泄露存在性）；不存在 id 亦 404。"""
    admin = _login(client)
    flow_id, version = _setup_published_flow(client, admin, external_db)
    sid = _make_schedule(client, admin, flow_id).json()["id"]

    r = client.post(
        "/api/users", json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    alice = _login(client, "alice", "pass123456")

    r = client.post(f"/api/schedules/{sid}/duplicate", headers=_auth(alice))
    assert r.status_code == 404
    assert client.post("/api/schedules/99999/duplicate", headers=_auth(admin)).status_code == 404
    # 列表对 alice 不可见（复制未产生任何残留）
    assert client.get("/api/schedules", headers=_auth(alice)).json() == []


def test_schedule_batch_toggle_loop(client, external_db):
    """批量启停（前端循环 PATCH enabled）：多任务逐条切换后状态一致、next_run_at 正确。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    ids = []
    for name in ["批量甲", "批量乙", "批量丙"]:
        r = _make_schedule(client, token, flow_id, params={"city": "Beijing"}, name=name)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])

    # 批量暂停：循环 PATCH enabled=False
    for sid in ids:
        r = client.patch(f"/api/schedules/{sid}", json={"enabled": False}, headers=_auth(token))
        assert r.status_code == 200
        assert r.json()["enabled"] is False and r.json()["next_run_at"] is None

    # 批量启用：循环 PATCH enabled=True
    for sid in ids:
        r = client.patch(f"/api/schedules/{sid}", json={"enabled": True}, headers=_auth(token))
        assert r.status_code == 200
        assert r.json()["enabled"] is True and r.json()["next_run_at"] is not None

    # 全量核对：与前端批量工具栏循环结果一致
    rows = {s["id"]: s for s in client.get("/api/schedules", headers=_auth(token)).json()}
    assert [rows[i]["enabled"] for i in ids] == [True, True, True]


def test_schedule_duplicate_name_truncation(client, external_db):
    """超长名称复制不越 128 上限（126 字 + 6 字后缀 → 截断为 122+6=128）。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    long_name = "长" * 126  # 恰在 128 上限内，但加后缀必超
    r = _make_schedule(client, token, flow_id, name=long_name)
    assert r.status_code == 201, r.text
    copy = client.post(f"/api/schedules/{r.json()['id']}/duplicate", headers=_auth(token)).json()
    assert len(copy["name"]) == 128
    assert copy["name"].endswith("（副本）")
    assert copy["name"].startswith("长" * 122)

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


# ---------- Run20-D：cron 下次运行预览（GET /api/schedules/next_runs） ----------

def _next_runs(client, token, cron: str, count: int | None = None):
    params: dict[str, str | int] = {"cron": cron}
    if count is not None:
        params["count"] = count
    return client.get("/api/schedules/next_runs", params=params, headers=_auth(token))


def test_next_runs_valid_returns_3_increasing(client):
    """合法 cron：返回 3 次严格递增的触发时间，均为 Asia/Shanghai（+08:00）09:00。"""
    token = _login(client)
    r = _next_runs(client, token, "0 9 * * *")
    assert r.status_code == 200
    body = r.json()
    assert body["cron"] == "0 9 * * *"
    times = [datetime.fromisoformat(t) for t in body["next_runs"]]
    assert len(times) == 3
    assert times[0] < times[1] < times[2]
    for dt in times:
        assert dt.utcoffset() == timedelta(hours=8)  # Asia/Shanghai
        assert (dt.hour, dt.minute) == (9, 0)
    assert (times[1] - times[0]) == timedelta(days=1)  # 每天 09:00 → 间隔 24h


def test_next_runs_invalid_cron_400(client):
    """非法 cron（越界值 / 段数不对 / 乱写）→ 400；未登录 → 401。"""
    token = _login(client)
    for bad in ["99 * * * *", "0 9 * *", "bad-cron", "* * * * * * *", "0 99 * * *"]:
        r = _next_runs(client, token, bad)
        assert r.status_code == 400, (bad, r.status_code, r.text)
    assert client.get("/api/schedules/next_runs", params={"cron": "0 9 * * *"}).status_code == 401


def test_next_runs_boundary_expressions(client):
    """边界：*/15 步长 + 工作日 1-5 组合 + count 参数均正确。"""
    token = _login(client)
    # */15：分钟必须是 15 的倍数
    r = _next_runs(client, token, "*/15 * * * *")
    assert r.status_code == 200
    times = [datetime.fromisoformat(t) for t in r.json()["next_runs"]]
    assert len(times) == 3 and times[0] < times[1] < times[2]
    for dt in times:
        assert dt.utcoffset() == timedelta(hours=8)
        assert dt.minute % 15 == 0 and dt.second == 0

    # 0 9 * * 1-5：周一至周五 09:00（croniter 周 0=周日，1-5 即周一~周五）
    r = _next_runs(client, token, "0 9 * * 1-5")
    assert r.status_code == 200
    weekdays = [datetime.fromisoformat(t) for t in r.json()["next_runs"]]
    assert len(weekdays) == 3
    for dt in weekdays:
        assert dt.weekday() < 5
        assert (dt.hour, dt.minute) == (9, 0)
    # 周五 09:00 之后的下一次是周一 09:00（跳过周末）。
    # 注意：接下来 3 次中是否包含周五取决于今天是周几（如周五 09:00 后运行，
    # 接下来 3 次是下周一/二/三，不含周五）——按实际窗口内存在的周五动态断言。
    fridays_in_window = [dt for dt in weekdays if dt.weekday() == 4]
    if fridays_in_window:
        friday = fridays_in_window[0]
        nxt = friday + timedelta(days=1)
        assert nxt.weekday() == 5 and any(dt == nxt for dt in weekdays) is False  # 周六不会出现
        monday = friday + timedelta(days=3)
        assert monday.weekday() == 0 and any(dt == monday for dt in weekdays) is False  # 下周一在窗口外

    # count 参数：5 次；count 越界 → 422
    r = _next_runs(client, token, "0 9 * * *", count=5)
    assert r.status_code == 200 and len(r.json()["next_runs"]) == 5
    assert _next_runs(client, token, "0 9 * * *", count=0).status_code == 422
    assert _next_runs(client, token, "0 9 * * *", count=99).status_code == 422


# ---------- Run22-E：list_runs 按 schedule_id 筛选（调度运行历史下钻） ----------

def test_runs_list_schedule_id_filter(client, external_db):
    """两条调度各产生若干运行，list_runs?schedule_id= 只返回该调度的记录。"""
    token = _login(client)
    flow_id, _version = _setup_published_flow(client, token, external_db)
    s1 = _make_schedule(client, token, flow_id, name="历史A").json()
    s2 = _make_schedule(client, token, flow_id, name="历史B").json()
    for _ in range(3):
        assert client.post(f"/api/schedules/{s1['id']}/run", headers=_auth(token)).status_code == 200
    for _ in range(2):
        assert client.post(f"/api/schedules/{s2['id']}/run", headers=_auth(token)).status_code == 200

    # 全量 schedule 运行（可能含其他测试遗留，只验证 >= 自己造的 5 条）
    all_runs = client.get("/api/runs?source=schedule", headers=_auth(token)).json()
    assert all_runs["total"] >= 5

    # schedule_id 精确匹配：即使不传 source 也只返回该调度（防御性强制 source=schedule）
    r1 = client.get(f"/api/runs?schedule_id={s1['id']}", headers=_auth(token)).json()
    assert r1["total"] == 3
    assert all(it["source"] == "schedule" for it in r1["items"])
    assert all(it["flow_id"] == flow_id for it in r1["items"])

    r2 = client.get(f"/api/runs?schedule_id={s2['id']}&limit=1&offset=1", headers=_auth(token)).json()
    assert r2["total"] == 2
    assert len(r2["items"]) == 1  # 分页生效

    # 与 flow_id / source 叠加过滤仍一致
    r3 = client.get(f"/api/runs?schedule_id={s1['id']}&flow_id={flow_id}&source=schedule", headers=_auth(token)).json()
    assert r3["total"] == 3

    # 未运行/不存在的调度 id → 空列表
    r4 = client.get("/api/runs?schedule_id=99999", headers=_auth(token)).json()
    assert r4["total"] == 0 and r4["items"] == []


def test_runs_list_schedule_id_excludes_other_sources(client, external_db):
    """非 schedule 来源的运行（debug 试运行）不会混入 schedule_id 筛选结果。"""
    token = _login(client)
    flow_id, _version = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]
    assert client.post(f"/api/schedules/{sid}/run", headers=_auth(token)).status_code == 200
    # 同一流程再跑一次 debug（schedule_id 为空）
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {"city": "Beijing"}}, headers=_auth(token))
    assert r.status_code == 200

    filtered = client.get(f"/api/runs?schedule_id={sid}", headers=_auth(token)).json()
    assert filtered["total"] == 1
    assert all(it["source"] == "schedule" for it in filtered["items"])
    # 不带 schedule_id 时两种来源都可见
    all_runs = client.get(f"/api/runs?flow_id={flow_id}", headers=_auth(token)).json()
    assert all_runs["total"] >= 2
    assert {it["source"] for it in all_runs["items"]} >= {"schedule", "debug"}


# ---------- Run23-A：列表搜索（keyword）与状态筛选（enabled） ----------

def _list_by(client, token, **params) -> list[dict]:
    """带过滤参数的调度列表（FastAPI TestClient 的 params 直接映射 query 参数）。"""
    r = client.get("/api/schedules", params=params or None, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def test_schedule_list_keyword_matches_name_and_flow_name(client, external_db):
    """keyword：大小写不敏感命中任务名或关联流程名；未命中返回空；空 keyword 等同全量。"""
    token = _login(client)
    flow_id, _version = _setup_published_flow(client, token, external_db)  # 流程「城市客户查询」
    _make_schedule(client, token, flow_id, name="Daily Report", params={"city": "Beijing"})
    _make_schedule(client, token, flow_id, name="周报导出", params={"city": "Shanghai"})

    # 命中任务名（ASCII 大小写不敏感：daily 命中 Daily）
    hit = _list_by(client, token, keyword="daily")
    assert [s["name"] for s in hit] == ["Daily Report"]
    # 中文任务名命中
    hit = _list_by(client, token, keyword="周报")
    assert [s["name"] for s in hit] == ["周报导出"]
    # 命中关联流程名（flow_name=城市客户查询）→ 两条都出现
    hit = _list_by(client, token, keyword="城市客户")
    assert {s["name"] for s in hit} == {"Daily Report", "周报导出"}
    assert all(s["flow_name"] == "城市客户查询" for s in hit)
    # 未命中 → 空列表（非空状态提示依赖空数组）
    assert _list_by(client, token, keyword="不存在的关键词xyz") == []
    # 空白 keyword 视同不过滤
    assert len(_list_by(client, token, keyword="  ")) == 2


def test_schedule_list_enabled_filter(client, external_db):
    """enabled=true/false 过滤，不传 = 全部（默认行为不变）。"""
    token = _login(client)
    flow_id, _version = _setup_published_flow(client, token, external_db)
    _make_schedule(client, token, flow_id, name="启用甲")
    _make_schedule(client, token, flow_id, name="启用乙")
    _make_schedule(client, token, flow_id, name="暂停丙", enabled=False)

    enabled_rows = _list_by(client, token, enabled=True)
    assert {s["name"] for s in enabled_rows} == {"启用甲", "启用乙"}
    disabled_rows = _list_by(client, token, enabled=False)
    assert [s["name"] for s in disabled_rows] == ["暂停丙"]
    assert len(_list_by(client, token)) == 3  # 不传 = 全部


def test_schedule_list_keyword_enabled_stack_with_owner_isolation(client, external_db):
    """keyword + enabled 叠加过滤，且普通用户只见本人任务（owner 隔离叠加不越界）。"""
    admin = _login(client)
    flow_id, _version = _setup_published_flow(client, admin, external_db)
    _make_schedule(client, admin, flow_id, name="管理报表甲", enabled=True)
    _make_schedule(client, admin, flow_id, name="管理报表乙", enabled=False)

    # 普通用户 alice：建自己的流程 + 调度（与管理员同名关键词，验证隔离）
    r = client.post(
        "/api/users", json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    alice = _login(client, "alice", "pass123456")
    alice_flow_id, alice_version = _setup_published_flow(client, alice, external_db)
    _make_schedule(client, alice, alice_flow_id, name="个人报表甲", enabled=True)

    # alice：keyword=报表 → 只见自己的 1 条（管理员两条不可见）
    rows = _list_by(client, alice, keyword="报表")
    assert [s["name"] for s in rows] == ["个人报表甲"]
    # alice：keyword + enabled 叠加 → 仍只命中自己的启用任务
    rows = _list_by(client, alice, keyword="报表", enabled=True)
    assert [s["name"] for s in rows] == ["个人报表甲"]
    # admin 同参数 → 管理员可见全部（含 alice 的启用任务；隔离只约束普通用户）
    rows = _list_by(client, admin, keyword="报表", enabled=True)
    assert {s["name"] for s in rows} == {"管理报表甲", "个人报表甲"}
    # alice 空参数列表也只见本人（owner 隔离基线不受新参数影响）
    assert len(_list_by(client, alice)) == 1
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


# ---------- Run43-E：调度日历（GET /api/schedules/calendar?month=YYYY-MM） ----------

def _calendar(client, token, month: str):
    return client.get("/api/schedules/calendar", params={"month": month}, headers=_auth(token))


def _insert_run(flow_id, schedule_id, status="ok", created_at=None, source="schedule"):
    """直接插一条 FlowRun（created_at 缺省 = 当前时刻 UTC naive；口径与既有插库冒烟一致）。"""
    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        db.add(
            FlowRun(
                flow_id=flow_id, version="v1", source=source, schedule_id=schedule_id,
                status=status, duration_ms=100, error="", row_count=1,
                created_at=created_at or datetime.now(UTC).replace(tzinfo=None),
            )
        )
        db.commit()


def _month_ym(dt=None) -> str:
    dt = dt or datetime.now(UTC)
    return f"{dt.year:04d}-{dt.month:02d}"


def _shift_month(ym: str, delta: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    year_delta, month = divmod(m - 1 + delta, 12)
    return f"{y + year_delta:04d}-{month + 1:02d}"


def test_calendar_aggregates_month_only_and_success_count(client, external_db):
    """同月/跨月边界：只聚合请求月内的运行；success 只计 status=ok；schedule_ids 按日收集。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]
    cur = _month_ym()
    prev = _shift_month(cur, -1)
    nxt = _shift_month(cur, 1)

    # 本月 2 次（1 ok + 1 error）；上月 1 次 ok；下月 1 次 ok
    _insert_run(flow_id, sid, status="ok")
    _insert_run(flow_id, sid, status="error")
    _insert_run(flow_id, sid, status="ok", created_at=datetime(int(prev[:4]), int(prev[5:7]), 15, 10, 0, 0))
    _insert_run(flow_id, sid, status="ok", created_at=datetime(int(nxt[:4]), int(nxt[5:7]), 5, 10, 0, 0))

    # 本月：只聚合当天两条
    r = _calendar(client, token, cur)
    assert r.status_code == 200
    body = r.json()
    assert body["month"] == cur
    assert len(body["days"]) == 1
    d = body["days"][0]
    assert d["date"] == datetime.now(UTC).strftime("%Y-%m-%d")
    assert d["runs"] == 2
    assert d["success"] == 1  # error 不计成功
    assert d["schedule_ids"] == [sid]

    # 上月：只见上月那条
    r = _calendar(client, token, prev)
    assert r.status_code == 200
    days = r.json()["days"]
    assert len(days) == 1
    assert days[0]["runs"] == 1 and days[0]["success"] == 1
    assert days[0]["date"] == f"{prev}-15"

    # 下月：只见下月那条
    r = _calendar(client, token, nxt)
    assert r.status_code == 200
    days = r.json()["days"]
    assert len(days) == 1
    assert days[0]["runs"] == 1 and days[0]["success"] == 1
    assert days[0]["date"] == f"{nxt}-05"


def test_calendar_next_runs_landing_points(client, external_db):
    """next_runs：启用且落点在该月的调度出现（带 name/flow_name/date）；停用（next_run_at=None）不出现。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    cur = _month_ym()
    sid = _make_schedule(client, token, flow_id, cron="0 9 * * *", name="日历任务甲").json()["id"]
    disabled = _make_schedule(client, token, flow_id, cron="0 9 * * *", name="日历任务乙").json()["id"]
    client.patch(f"/api/schedules/{disabled}", json={"enabled": False}, headers=_auth(token))

    # 固定甲的 next_run_at → 本月 20 日 01:00 UTC（每天 09:00 JST = 01:00 UTC，避免依赖当天日期）
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime(int(cur[:4]), int(cur[5:7]), 20, 1, 0, 0)
        db.commit()

    body = _calendar(client, token, cur).json()
    assert len(body["next_runs"]) == 1
    nr = body["next_runs"][0]
    assert nr["schedule_id"] == sid
    assert nr["name"] == "日历任务甲"
    assert nr["flow_name"] == "城市客户查询"
    assert nr["date"] == f"{cur}-20"

    # 跨月：next_run_at 拨到下月 5 号 → 本月不再出现、下月出现
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime(int(_shift_month(cur, 1)[:4]), int(_shift_month(cur, 1)[5:7]), 5, 1, 0, 0)
        db.commit()
    assert _calendar(client, token, cur).json()["next_runs"] == []
    nxt = _shift_month(cur, 1)
    assert [x["date"] for x in _calendar(client, token, nxt).json()["next_runs"]] == [f"{nxt}-05"]


def test_calendar_owner_isolation(client, external_db):
    """owner 隔离：普通用户只见本人调度及本人调度产生的运行；admin 全量可见。"""
    admin = _login(client)
    flow_id, _ = _setup_published_flow(client, admin, external_db)
    admin_sid = _make_schedule(client, admin, flow_id, name="管理员任务").json()["id"]

    r = client.post(
        "/api/users", json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    alice = _login(client, "alice", "pass123456")
    alice_flow_id, _ = _setup_published_flow(client, alice, external_db)
    alice_sid = _make_schedule(client, alice, alice_flow_id, name="个人任务").json()["id"]

    cur = _month_ym()
    _insert_run(flow_id, admin_sid, status="ok")
    _insert_run(alice_flow_id, alice_sid, status="ok")
    # 固定 next_run 落点（管理员 10 号 / 个人 12 号），避免依赖当天日期
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        db.get(FlowSchedule, admin_sid).next_run_at = datetime(int(cur[:4]), int(cur[5:7]), 10, 1, 0, 0)
        db.get(FlowSchedule, alice_sid).next_run_at = datetime(int(cur[:4]), int(cur[5:7]), 12, 1, 0, 0)
        db.commit()

    # alice：只见自己的运行与落点
    body = _calendar(client, alice, cur).json()
    assert len(body["days"]) == 1
    assert body["days"][0]["schedule_ids"] == [alice_sid]
    assert body["days"][0]["runs"] == 1
    assert [x["schedule_id"] for x in body["next_runs"]] == [alice_sid]

    # admin：全部可见（两条运行 / 两个落点）
    body = _calendar(client, admin, cur).json()
    assert len(body["days"]) == 1
    assert sorted(body["days"][0]["schedule_ids"]) == sorted([admin_sid, alice_sid])
    assert body["days"][0]["runs"] == 2
    assert {x["schedule_id"] for x in body["next_runs"]} == {admin_sid, alice_sid}


def test_calendar_empty_month_and_invalid_param(client, external_db):
    """空月：无运行且无 next_run 落点 → days/next_runs 均为空数组；非法 month 参数 → 422。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]
    # 停用 → next_run_at 清空：任何月份都不会有落点
    client.patch(f"/api/schedules/{sid}", json={"enabled": False}, headers=_auth(token))

    body = _calendar(client, token, "2099-01").json()
    assert body["month"] == "2099-01"
    assert body["days"] == [] and body["next_runs"] == []

    for bad in ["2026-13", "2026-00", "2026", "2026-1", "abc", "", "2026-08-01"]:
        assert _calendar(client, token, bad).status_code == 422, bad


# ---------- Run44-B：跳过下一次运行（skip_next_run，维护窗口/节假日单次跳过） ----------

def test_schedule_skip_next_set_clear_idempotent(client, external_db):
    """设置/清除/幂等：PATCH skip-next {skip:true} 置位、重复设置幂等、{skip:false} 清除；
    列表响应带 skip_next_run 字段（默认 False）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]

    # 默认未设置；列表带字段
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()[0]["skip_next_run"] is False

    # 设置
    r = client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["skip_next_run"] is True
    # 重复设置：幂等，仍为跳过（返回当前状态）
    r = client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["skip_next_run"] is True
    # 清除
    r = client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": False}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["skip_next_run"] is False
    # 重复清除：幂等
    r = client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": False}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["skip_next_run"] is False

    # 缺 skip 字段 → 422
    r = client.patch(f"/api/schedules/{sid}/skip-next", json={}, headers=_auth(token))
    assert r.status_code == 422


def test_schedule_skip_next_audit_trail(client, external_db):
    """审计：设置/清除各留一条 action=schedule_skip_next；重复设置幂等不重复落审计。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]
    client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))
    client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))
    client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": False}, headers=_auth(token))

    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.action == "schedule_skip_next", AuditLog.resource_id == sid)
            .order_by(AuditLog.id.asc())
            .all()
        )
        assert len(rows) == 2  # 设置 1 条 + 清除 1 条（重复设置为幂等 no-op）
        assert rows[0].detail["skip"] is True
        assert rows[1].detail["skip"] is False


def test_schedule_skip_next_ownership_denied(client, external_db):
    """越权：普通用户设置他人调度跳过 → 404（沿用 get_owned_or_404 统一 404）；不存在 id 亦 404。"""
    admin = _login(client)
    flow_id, _ = _setup_published_flow(client, admin, external_db)
    sid = _make_schedule(client, admin, flow_id).json()["id"]

    r = client.post(
        "/api/users", json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    alice = _login(client, "alice", "pass123456")

    r = client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(alice))
    assert r.status_code == 404
    assert client.patch("/api/schedules/99999/skip-next", json={"skip": True}, headers=_auth(admin)).status_code == 404


def test_schedule_skip_next_tick_consumes(client, external_db):
    """tick 消费：到期且 skip_next_run=True → 不产生运行、标记自动清除、next_run_at 推进、
    审计（schedule_skip_consumed）+ 站内通知（kind=schedule_skipped）落库；后续排程正常。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id, cron="*/5 * * * *").json()["id"]
    client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))

    from app import db as db_module
    from app.models import AuditLog, FlowSchedule, Notification

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()

    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "skipped"
    assert result["executed"][0]["reason"] == "skip_next_run"

    # 未产生运行记录
    r = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token))
    assert r.json() == []
    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        assert s.skip_next_run is False  # 标记已清除
        assert s.next_run_at > datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
        # 审计 + 站内通知
        assert (
            db.query(AuditLog)
            .filter(AuditLog.action == "schedule_skip_consumed", AuditLog.resource_id == sid)
            .count()
            == 1
        )
        notif = (
            db.query(Notification)
            .filter(Notification.kind == "schedule_skipped", Notification.schedule_id == sid)
            .first()
        )
        assert notif is not None
        assert "已跳过" in notif.title

    # 再 tick：next_run 已推进 → 不重复触发
    assert tick_due_schedules()["count"] == 0


def test_schedule_skip_next_manual_run_not_consumed(client, external_db):
    """设计决策：手动「立即运行」不清除标记——下次 cron 触发才消费（见卡决策）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]
    client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))

    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    lst = client.get("/api/schedules", headers=_auth(token)).json()
    row = next(x for x in lst if x["id"] == sid)
    assert row["skip_next_run"] is True  # 手动运行不消费标记


def test_schedule_skip_next_survives_patch_and_disabled(client, external_db):
    """设计决策：修改 cron/enabled（含停用再启用）不清除标记——「跳过下一次运行」
    语义恒指向下一次 cron 触发，标记只被触发消费或显式取消清除。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    sid = _make_schedule(client, token, flow_id).json()["id"]
    client.patch(f"/api/schedules/{sid}/skip-next", json={"skip": True}, headers=_auth(token))

    # 改 cron / 停用再启用 → 标记保持
    client.patch(f"/api/schedules/{sid}", json={"cron": "0 8 * * *"}, headers=_auth(token))
    client.patch(f"/api/schedules/{sid}", json={"enabled": False}, headers=_auth(token))
    client.patch(f"/api/schedules/{sid}", json={"enabled": True}, headers=_auth(token))
    lst = client.get("/api/schedules", headers=_auth(token)).json()
    row = next(x for x in lst if x["id"] == sid)
    assert row["skip_next_run"] is True
