"""Run32-F：调度累计运行统计（run_count / success_count 聚合正确性）。

覆盖验收逐条（三态 + 口径边界）：
- 从未运行 → 列表/创建/更新响应 run_count=0, success_count=0；
- 全失败（error / rate_limited）→ run_count=N, success_count=0；
- 混合（ok + error + rate_limited + cancelled）→ run_count=总数, success_count=仅 ok 数，
  且与 flow_runs 实际行数一致（直查库对比）；
- 口径边界：source=schedule 且 schedule_id 精确匹配才计入（同 flow 的 open/debug/
  其他调度记录不计）；schedule_id=NULL 不计；
- 多调度并存列表各自聚合互不串号；
- 与 Run30-F 熔断并存：自动暂停（enabled=false, consecutive_failures≥1）的调度
  同时返回熔断字段与累计统计字段（前端验收③的后端面）。
"""
from __future__ import annotations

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


def _make_flow(client, token, name: str) -> int:
    """建一个简单流程并发布 v1（不真正运行，仅占位）。"""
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
    return flow_id


def _make_schedule(client, token, flow_id: int, name: str = "每日汇总") -> dict:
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
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _list(client, token) -> list[dict]:
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    return r.json()


def _get(client, token, sid: int) -> dict:
    return next(s for s in _list(client, token) if s["id"] == sid)


def _insert_runs(flow_id: int, schedule_id: int | None, statuses: list[str], source: str = "schedule", version: str = "v1") -> None:
    """直接向 flow_runs 插记录，精确控制 status/source/schedule_id 组合。"""
    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        for st in statuses:
            db.add(
                FlowRun(
                    flow_id=flow_id,
                    version=version,
                    source=source,
                    schedule_id=schedule_id if source == "schedule" else None,
                    status=st,
                    duration_ms=100,
                    error="",
                    row_count=0,
                    params_keys=[],
                )
            )
        db.commit()


def _count_runs(flow_id: int, schedule_id: int | None) -> int:
    """直查库：flow_runs 中 source=schedule 且 schedule_id 匹配的行数（口径同后端聚合）。"""
    from sqlalchemy import text

    from app import db as db_module

    with db_module.SessionLocal() as db:
        return db.execute(
            text(
                "SELECT COUNT(*) FROM flow_runs "
                "WHERE flow_id = :fid AND source = 'schedule' AND schedule_id = :sid"
            ),
            {"fid": flow_id, "sid": schedule_id},
        ).scalar_one()


# ---------- 1) 从未运行 → 0/0（列表 + 创建响应） ----------

def test_no_runs_zero_stats(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "流程A")
    s = _make_schedule(client, token, flow_id)
    assert s["run_count"] == 0
    assert s["success_count"] == 0

    items = _list(client, token)
    assert len(items) == 1
    assert items[0]["run_count"] == 0
    assert items[0]["success_count"] == 0


# ---------- 2) 全失败 → run_count=N, success_count=0 ----------

def test_all_failed_zero_success(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "流程B")
    sid = _make_schedule(client, token, flow_id)["id"]
    _insert_runs(flow_id, sid, ["error", "error", "rate_limited", "error"])

    s = _get(client, token, sid)
    assert s["run_count"] == 4
    assert s["success_count"] == 0
    assert _count_runs(flow_id, sid) == 4


# ---------- 3) 混合：ok 才计成功，且与 flow_runs 实际一致 ----------

def test_mixed_stats_match_flow_runs(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "流程C")
    sid = _make_schedule(client, token, flow_id)["id"]
    _insert_runs(flow_id, sid, ["ok", "ok", "ok", "error", "rate_limited", "cancelled", "ok"])

    s = _get(client, token, sid)
    assert s["run_count"] == 7
    assert s["success_count"] == 4  # 仅 status=ok
    # 与 flow_runs 实际行数一致（成功数 = 总行数 - 非 ok 行）
    assert _count_runs(flow_id, sid) == 7
    assert s["success_count"] == 7 - 3

    # 列表接口同样返回
    items = _list(client, token)
    assert items[0]["run_count"] == 7
    assert items[0]["success_count"] == 4


# ---------- 4) 口径边界：非 schedule 来源 / 别的调度不计入 ----------

def test_stats_scope_excludes_non_schedule_and_other_schedules(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "流程D")
    sid1 = _make_schedule(client, token, flow_id, "调度甲")["id"]
    sid2 = _make_schedule(client, token, flow_id, "调度乙")["id"]

    _insert_runs(flow_id, sid1, ["ok", "ok", "error"])
    _insert_runs(flow_id, sid2, ["ok"])  # 另一调度 → 不计入 sid1
    _insert_runs(flow_id, None, ["ok", "error"], source="open")  # open 调用（schedule_id=NULL）
    _insert_runs(flow_id, None, ["ok"], source="debug")  # 试运行
    _insert_runs(flow_id, None, ["ok"], source="webhook")  # webhook

    s1 = _get(client, token, sid1)
    s2 = _get(client, token, sid2)
    assert s1["run_count"] == 3
    assert s1["success_count"] == 2
    assert s2["run_count"] == 1
    assert s2["success_count"] == 1


# ---------- 5) patch 响应同样带聚合字段 ----------

def test_patch_response_includes_stats(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "流程E")
    sid = _make_schedule(client, token, flow_id)["id"]
    _insert_runs(flow_id, sid, ["ok", "error"])

    r = client.patch(f"/api/schedules/{sid}", json={"enabled": False}, headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["run_count"] == 2
    assert body["success_count"] == 1


# ---------- 6) 与 Run30-F 熔断并存：自动暂停 + 累计统计同响应 ----------

def test_stats_coexist_with_auto_pause(client):
    token = _login(client)
    flow_id = _make_flow(client, token, "流程F")
    sid = _make_schedule(client, token, flow_id)["id"]
    _insert_runs(flow_id, sid, ["error", "error", "error", "error", "error", "ok", "ok"])

    # 模拟熔断落库（连续失败 5 次达阈值 → 自动 enabled=False）
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.consecutive_failures = 5
        s.enabled = False
        s.next_run_at = None
        db.commit()

    body = _get(client, token, sid)
    # 熔断字段（Run30-F）
    assert body["enabled"] is False
    assert body["consecutive_failures"] == 5
    assert body["auto_pause_threshold"] == 5
    # 累计统计字段（Run32-F）并存
    assert body["run_count"] == 7
    assert body["success_count"] == 2
