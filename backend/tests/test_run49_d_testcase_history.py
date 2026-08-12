"""Run49-D 测试用例运行历史：FlowTestCaseRun 表（每次 run / run-all 落一条，回归可追溯）。

覆盖（验收口径）：
- 单用例运行 / 一键回归：每次执行各落一条历史（同一事务，成功/失败/异常均插入）
- 历史内容正确：pass / error（执行错误原文或对比失败差异摘要）/ row_count / duration_ms / params 快照
- 倒序 + limit 分页（默认 20，上限 100）
- 按流程聚合端点：runs 带 case_name，total 计数正确
- case 删除 → 历史级联清理（ORM cascade，SQLite 无 FK 级联）
- 越权 / 不存在统一 404（他人用例看不到历史，不泄露存在性）
- 旧接口响应结构不变：run / run-all 响应字段与 W3 完全一致（只加历史表写入，不改响应）
"""
from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine  # noqa: F401  # 与 test_run13 保持一致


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


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _make_flow(client, token) -> int:
    """常量 2 行 → 输出（与 test_run13 同款基准流程）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "Run49D 回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_case(client, token, flow_id: int, name: str, expected: dict | None, params: dict | None = None) -> int:
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": name, "params": params or {}, "expected": expected},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _runs(client, token, case_id: int, limit: int | None = None) -> list[dict]:
    url = f"/api/testcases/{case_id}/runs"
    if limit is not None:
        url += f"?limit={limit}"
    r = client.get(url, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 单用例运行 ----------

def test_single_run_records_history(client):
    """单用例 run 一次落一条历史：pass=True、row_count=2、error 为空、params 快照一致。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "基准", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}, {"k": "v1"})

    assert _runs(client, token, case_id) == []  # 未跑过：空历史

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is True

    runs = _runs(client, token, case_id)
    assert len(runs) == 1
    h = runs[0]
    assert h["pass"] is True
    assert h["error"] == ""
    assert h["row_count"] == 2
    assert h["duration_ms"] >= 0
    assert h["params"] == {"k": "v1"}  # 执行时参数快照
    assert h["case_id"] == case_id and h["flow_id"] == flow_id
    assert datetime.fromisoformat(h["created_at"]).year >= 2024

    # 再跑一次 → 历史 2 条，倒序（最新在前）
    client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    runs = _runs(client, token, case_id)
    assert len(runs) == 2
    assert runs[0]["id"] > runs[1]["id"]


def test_single_run_comparison_failure_records_error_detail(client):
    """对比失败：历史 pass=False，error 存首条差异摘要（「每次差异多少」可追溯）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "应失败", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3})

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["pass"] is False

    h = _runs(client, token, case_id)[0]
    assert h["pass"] is False
    assert "行数不一致" in h["error"]  # 差异摘要落 error
    assert h["row_count"] == 2  # 实际行数


def test_single_run_execution_error_records_history(client):
    """执行异常：历史 pass=False，error 存执行错误原文，row_count=0。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "会报错", {"records": [{"a": 1}], "count": 1})

    # 改成必失败的 DSL：SQL 引用不存在的数据源
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(f"/api/flows/{flow_id}", json={"name": "Run49D 回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 200

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["pass"] is False
    assert r.json()["error"]

    h = _runs(client, token, case_id)[0]
    assert h["pass"] is False
    assert h["error"]  # 错误原文落库
    assert h["row_count"] == 0


# ---------- 一键回归 ----------

def test_run_all_records_history_for_each_case(client):
    """run-all：每个用例各落一条历史（同一事务）；通过/失败内容各自正确。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    good_id = _create_case(client, token, flow_id, "应通过", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    bad_id = _create_case(client, token, flow_id, "应失败", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3})

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["passed"] == 1 and r.json()["failed"] == 1

    good = _runs(client, token, good_id)
    bad = _runs(client, token, bad_id)
    assert len(good) == 1 and len(bad) == 1
    assert good[0]["pass"] is True and good[0]["error"] == "" and good[0]["row_count"] == 2
    assert bad[0]["pass"] is False and "行数不一致" in bad[0]["error"] and bad[0]["row_count"] == 2

    # 二次回归 → 各用例历史累计 2 条（只增不删）
    client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert len(_runs(client, token, good_id)) == 2
    assert len(_runs(client, token, bad_id)) == 2


# ---------- 倒序 / 分页 / 聚合 ----------

def test_history_desc_pagination(client):
    """limit 生效：倒序返回最近 N 条；limit=1 只回最新；超上限截断到 100 不报错。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "多跑", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})

    for _ in range(5):
        client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))

    runs = _runs(client, token, case_id)
    assert len(runs) == 5
    ids = [h["id"] for h in runs]
    assert ids == sorted(ids, reverse=True)  # 严格倒序

    one = _runs(client, token, case_id, limit=1)
    assert len(one) == 1 and one[0]["id"] == ids[0]  # limit=1 取最新

    # 超上限截断不报错
    r = client.get(f"/api/testcases/{case_id}/runs?limit=9999", headers=_auth(token))
    assert r.status_code == 200 and len(r.json()) == 5


def test_flow_aggregated_runs(client):
    """按流程聚合：runs 跨用例混排倒序、带 case_name；total 为累计条数。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    c1 = _create_case(client, token, flow_id, "甲", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    c2 = _create_case(client, token, flow_id, "乙", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})

    client.post(f"/api/testcases/{c1}/run", headers=_auth(token))
    client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))

    r = client.get(f"/api/flows/{flow_id}/testcases/runs", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["flow_id"] == flow_id
    assert body["total"] == 3  # c1 单跑 1 + run-all 2
    assert len(body["runs"]) == 3
    ids = [h["id"] for h in body["runs"]]
    assert ids == sorted(ids, reverse=True)
    names = {h["case_name"] for h in body["runs"]}
    assert names == {"甲", "乙"}  # 每行带 case_name 供分组展示
    assert all(h["flow_id"] == flow_id for h in body["runs"])

    # 另一个流程的历史互不干扰
    other = _make_flow(client, token)
    r = client.get(f"/api/flows/{other}/testcases/runs", headers=_auth(token))
    assert r.status_code == 200 and r.json()["total"] == 0 and r.json()["runs"] == []


# ---------- 级联删除 / 越权 ----------

def test_delete_case_cascades_history(client):
    """case 删除 → 历史级联清理（ORM cascade）：runs 端点 404，直接查表 0 行。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "待删", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert len(_runs(client, token, case_id)) == 1

    r = client.delete(f"/api/testcases/{case_id}", headers=_auth(token))
    assert r.status_code == 204

    # 用例没了 → 历史端点 404（不泄露存在性）
    r = client.get(f"/api/testcases/{case_id}/runs", headers=_auth(token))
    assert r.status_code == 404

    # 物理验证：表里 0 行残留
    from app import db as db_module
    from app.models import FlowTestCaseRun

    with db_module.SessionLocal() as db:
        assert db.query(FlowTestCaseRun).filter(FlowTestCaseRun.case_id == case_id).count() == 0


def test_cross_user_history_404(client):
    """越权：他人用例的 runs / 他人流程的聚合 runs 统一 404（不泄露存在性）。"""
    admin_token = _login(client)
    alice = _create_user(client, admin_token, "alice49d")
    alice_token = _login(client, "alice49d", "pass123456")

    flow_id = _make_flow(client, admin_token)
    case_id = _create_case(client, admin_token, flow_id, "管理员的", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    client.post(f"/api/testcases/{case_id}/run", headers=_auth(admin_token))

    r = client.get(f"/api/testcases/{case_id}/runs", headers=_auth(alice_token))
    assert r.status_code == 404
    r = client.get(f"/api/flows/{flow_id}/testcases/runs", headers=_auth(alice_token))
    assert r.status_code == 404
    r = client.get("/api/testcases/99999/runs", headers=_auth(admin_token))
    assert r.status_code == 404


# ---------- 旧接口响应结构不变 ----------

def test_legacy_responses_unchanged(client):
    """run / run-all 响应字段与 W3 完全一致（历史只增表写入，不改响应契约）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    good_id = _create_case(client, token, flow_id, "应通过", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    bad_id = _create_case(client, token, flow_id, "应失败", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3})

    r = client.post(f"/api/testcases/{good_id}/run", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == {"id", "name", "pass", "detail", "row_count", "duration_ms"}
    assert body["detail"]  # 对比通过有 detail（如「2 行完全一致」）

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == {"total", "passed", "failed", "results"}
    assert len(body["results"]) == 2
    for res in body["results"]:
        # 通过：id/name/pass/detail/row_count/duration_ms；失败：id/name/pass/detail/row_count/duration_ms
        assert set(res.keys()) == {"id", "name", "pass", "detail", "row_count", "duration_ms"}

    # 列表接口结构同样不变（W3 字段仍在）
    r = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200
    row = next(x for x in r.json() if x["id"] == good_id)
    assert set(row.keys()) == {"id", "flow_id", "name", "params", "expected", "last_pass", "last_run_at", "created_at", "updated_at"}
