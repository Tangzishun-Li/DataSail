"""D2 运行结果对比：快照构建 / diff 算法单测 + diff API 集成测试。

覆盖：列表与 {records} 两种输出形状、空结果边界、超过 1 万行降级为汇总、
按主键配对（新增/删除/修改计数）、无唯一键时的全字段多重集比对、
快照缺失（失败/限流运行）仅给汇总、跨流程对比 422、权限隔离。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.runlog import (
    DIFF_LIMIT,
    PREVIEW_ROWS,
    build_snapshot,
    compare_snapshots,
    compute_diff,
)


def _snap(rows: list[dict]) -> dict:
    """断言非 None 的快照（测试输入均为列表输出形状）。"""
    snap = build_snapshot(rows)
    assert snap is not None
    return snap


# ---------- 快照构建 ----------


def test_build_snapshot_list_output():
    snap = _snap([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    assert snap["columns"] == ["id", "name"]
    assert snap["row_count"] == 2
    assert snap["complete"] is True
    assert snap["rows"] == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
    assert snap["col_stats"]["id"]["min"] == 1
    assert snap["col_stats"]["id"]["max"] == 2
    assert snap["col_stats"]["name"]["hash"]


def test_build_snapshot_wrapped_records():
    snap = build_snapshot({"records": [{"x": 1}], "count": 1})
    assert snap is not None
    assert snap["row_count"] == 1
    assert snap["rows"] == [{"x": 1}]


def test_build_snapshot_empty_result():
    """空结果边界：row_count=0、complete=True，可参与 diff。"""
    snap = _snap([])
    assert snap["row_count"] == 0
    assert snap["complete"] is True
    assert snap["rows"] == []
    assert snap["columns"] == []


def test_build_snapshot_over_limit_only_preview_and_stats():
    """超过 1 万行：只存前 PREVIEW_ROWS 行 + 全量列统计，complete=False。"""
    rows = [{"id": i, "v": i * 2} for i in range(DIFF_LIMIT + 5)]
    snap = _snap(rows)
    assert snap["complete"] is False
    assert len(snap["rows"]) == PREVIEW_ROWS
    assert snap["row_count"] == DIFF_LIMIT + 5
    # 列统计覆盖全量（hash 与 只算前 N 行不同）
    assert snap["col_stats"]["v"]["max"] == (DIFF_LIMIT + 4) * 2


def test_build_snapshot_non_list_output_returns_none():
    assert build_snapshot(None) is None
    assert build_snapshot({"a": 1}) is None
    assert build_snapshot("scalar") is None


# ---------- diff 算法 ----------


def test_compute_diff_with_key():
    old = _snap(
        [
            {"id": 1, "name": "a", "amt": 10},
            {"id": 2, "name": "b", "amt": 20},
            {"id": 3, "name": "c", "amt": 30},
        ]
    )
    new = _snap(
        [
            {"id": 2, "name": "b", "amt": 25},  # 修改
            {"id": 3, "name": "c", "amt": 30},  # 未变
            {"id": 4, "name": "d", "amt": 40},  # 新增
        ]
    )
    r = compute_diff(old, new)
    s = r["summary"]
    assert s["key"] == "id"
    assert s["added"] == 1
    assert s["removed"] == 1
    assert s["modified"] == 1
    assert s["unchanged"] == 1
    assert s["old_row_count"] == 3
    assert s["new_row_count"] == 3
    states = {row["state"] for row in r["rows"]}
    assert states == {"added", "removed", "modified", "unchanged"}
    mod = next(row for row in r["rows"] if row["state"] == "modified")
    assert mod["old"]["amt"] == 20
    assert mod["new"]["amt"] == 25


def test_compute_diff_without_key_uses_multiset():
    """无唯一键：整行值多重集比对，重复值按数量配平。"""
    old = _snap([{"v": 1}, {"v": 1}, {"v": 2}])
    new = _snap([{"v": 1}, {"v": 2}, {"v": 2}])
    r = compute_diff(old, new)
    s = r["summary"]
    assert s["key"] is None
    assert s["added"] == 1
    assert s["removed"] == 1
    assert s["modified"] == 0
    assert s["unchanged"] == 2


def test_compute_diff_empty_boundary():
    """空 → 有数据：全部为新增；有数据 → 空：全部为删除；空 ↔ 空：无差异。"""
    empty = _snap([])
    filled = _snap([{"id": 1}, {"id": 2}])

    r = compute_diff(empty, filled)
    assert r["summary"]["added"] == 2
    assert r["summary"]["removed"] == 0
    assert r["summary"]["unchanged"] == 0

    r2 = compute_diff(filled, empty)
    assert r2["summary"]["added"] == 0
    assert r2["summary"]["removed"] == 2

    r3 = compute_diff(empty, empty)
    assert r3["summary"]["added"] == 0
    assert r3["summary"]["removed"] == 0
    assert r3["summary"]["unchanged"] == 0


def test_compute_diff_schema_change_union_columns():
    old = _snap([{"id": 1, "a": 1}])
    new = _snap([{"id": 1, "a": 1, "b": 2}])
    r = compute_diff(old, new)
    assert r["summary"]["columns"] == ["id", "a", "b"]
    assert r["summary"]["modified"] == 1


def test_compare_snapshots_missing_or_incomplete_falls_back_to_summary():
    # 快照缺失（失败/限流运行）
    r = compare_snapshots(None, None)
    assert r["summary"]["full"] is False
    assert r["summary"]["added"] is None
    assert r["rows"] == []
    assert r["note"]

    # 超过 1 万行 → 仅汇总 + 列变化信号
    big_old = _snap([{"id": i, "v": i} for i in range(DIFF_LIMIT + 1)])
    big_new = _snap([{"id": i, "v": i * 10} for i in range(DIFF_LIMIT + 1)])
    r2 = compare_snapshots(big_old, big_new)
    assert r2["summary"]["full"] is False
    assert r2["summary"]["old_row_count"] == DIFF_LIMIT + 1
    assert r2["summary"]["new_row_count"] == DIFF_LIMIT + 1
    assert r2["summary"]["col_changed"] == ["v"]
    assert r2["rows"] == []
    assert "1 万行" in r2["note"]


# ---------- API 集成 ----------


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


def _constant_flow_dsl(rows: list[dict]) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"rows": rows}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_flow(client, token, dsl) -> int:
    r = client.post(
        "/api/flows",
        json={"name": "对比测试流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _debug_run(client, token, flow_id, dsl) -> dict:
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "对比测试流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def test_diff_api_full_flow(client):
    token = _login(client)
    flow_id = _create_flow(
        client, token, _constant_flow_dsl([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    )
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]))
    _debug_run(
        client,
        token,
        flow_id,
        _constant_flow_dsl([{"id": 2, "name": "b2"}, {"id": 3, "name": "c"}]),
    )

    r = client.get("/api/runs", headers=_auth(token))
    runs = r.json()["items"]
    assert len(runs) == 2
    assert all(x["has_snapshot"] for x in runs)
    new_id, old_id = runs[0]["id"], runs[1]["id"]

    r = client.get(f"/api/runs/{new_id}/diff?against={old_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["run_id"] == new_id
    assert body["against_id"] == old_id
    s = body["summary"]
    assert s["key"] == "id"
    assert s["old_row_count"] == 2
    assert s["new_row_count"] == 2
    assert s["added"] == 1  # id=3
    assert s["removed"] == 1  # id=1
    assert s["modified"] == 1  # id=2 name a→b2
    assert s["unchanged"] == 0
    assert s["full"] is True
    states = {row["state"] for row in body["rows"]}
    assert states == {"added", "removed", "modified"}


def test_diff_api_empty_boundary(client):
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}, {"id": 2}]))

    r = client.get("/api/runs", headers=_auth(token))
    runs = r.json()["items"]
    new_id, old_id = runs[0]["id"], runs[1]["id"]
    r = client.get(f"/api/runs/{new_id}/diff?against={old_id}", headers=_auth(token))
    body = r.json()
    assert body["summary"]["added"] == 2
    assert body["summary"]["removed"] == 0
    assert body["summary"]["old_row_count"] == 0


def test_diff_api_cross_flow_and_missing(client):
    token = _login(client)
    fa = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    fb = _create_flow(client, token, _constant_flow_dsl([{"id": 2}]))
    _debug_run(client, token, fa, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, fb, _constant_flow_dsl([{"id": 2}]))
    _debug_run(client, token, fa, _constant_flow_dsl([{"id": 1}, {"id": 3}]))

    r = client.get("/api/runs", headers=_auth(token))
    runs = r.json()["items"]
    new_a = next(x for x in runs if x["flow_id"] == fa)
    run_b = next(x for x in runs if x["flow_id"] == fb)

    # 跨流程 → 422
    r = client.get(f"/api/runs/{new_a['id']}/diff?against={run_b['id']}", headers=_auth(token))
    assert r.status_code == 422
    assert "同一流程" in r.json()["detail"]

    # against 不存在 → 404
    r = client.get(f"/api/runs/{new_a['id']}/diff?against=99999", headers=_auth(token))
    assert r.status_code == 404


def test_diff_api_no_snapshot_summary_only(client):
    """失败运行无快照 → 仅汇总（行数信息），不报错。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}]))

    # 制造一次失败运行：数据源不存在 → sql_source 报错
    bad_dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查库",
                "config": {"datasource_id": 999, "sql": "SELECT 1"},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "对比测试流程", "description": "", "dsl": bad_dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    # K2：执行失败不再抛 400——200 返回 error 原文 + 节点级状态
    assert r.status_code == 200, r.text
    assert "数据源 #999 不存在" in r.json()["error"]

    r = client.get("/api/runs", headers=_auth(token))
    runs = r.json()["items"]
    assert runs[0]["has_snapshot"] is False  # 失败运行无快照
    new_id, old_id = runs[0]["id"], runs[1]["id"]

    r = client.get(f"/api/runs/{new_id}/diff?against={old_id}", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["full"] is False
    assert body["summary"]["added"] is None
    assert body["rows"] == []
    assert body["note"]


def test_diff_api_over_limit_summary_only(client):
    """超过 1 万行：直接构造快照落库 → diff 仅给汇总 + 列变化。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))

    from app import db as db_module
    from app.models import FlowRun

    big_old = _snap([{"id": i, "v": i} for i in range(DIFF_LIMIT + 1)])
    big_new = _snap([{"id": i, "v": i * 10} for i in range(DIFF_LIMIT + 1)])
    with db_module.SessionLocal() as db:
        old_run = FlowRun(flow_id=flow_id, version="draft", source="debug", status="ok", row_count=DIFF_LIMIT + 1, result_snapshot=big_old)
        new_run = FlowRun(flow_id=flow_id, version="draft", source="debug", status="ok", row_count=DIFF_LIMIT + 1, result_snapshot=big_new)
        db.add_all([old_run, new_run])
        db.commit()
        old_id, new_id = old_run.id, new_run.id

    r = client.get(f"/api/runs/{new_id}/diff?against={old_id}", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    s = body["summary"]
    assert s["full"] is False
    assert s["old_row_count"] == DIFF_LIMIT + 1
    assert s["new_row_count"] == DIFF_LIMIT + 1
    assert s["col_changed"] == ["v"]
    assert body["rows"] == []
    assert "1 万行" in body["note"]


def test_diff_api_permission_isolated(client):
    """普通用户只能对比自己流程的运行（他人运行 404）。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}, {"id": 2}]))

    # 建第二个普通用户及其流程
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alice123", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "alice", "password": "alice123"})
    at = r.json()["access_token"]
    other_flow = _create_flow(client, at, _constant_flow_dsl([{"id": 9}]))
    _debug_run(client, at, other_flow, _constant_flow_dsl([{"id": 9}]))

    runs = client.get("/api/runs", headers=_auth(at)).json()["items"]
    assert len(runs) == 1  # alice 只看得到自己的

    # alice 尝试对比 admin 的两次运行 → 404（不可见）
    admin_runs = client.get("/api/runs", headers=_auth(token)).json()["items"]
    new_id, old_id = admin_runs[0]["id"], admin_runs[1]["id"]
    r = client.get(f"/api/runs/{new_id}/diff?against={old_id}", headers=_auth(at))
    assert r.status_code == 404
