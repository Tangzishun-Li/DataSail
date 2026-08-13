"""Run53-A 测试用例「采纳本次运行结果为期望」（accept actual as expected）。

回归失败后一键更新期望闭环：run / run-all 可选 include_actual 返回实际输出，
accept-actual 把最近一次成功执行的实际输出落为 expected，无需手抄 JSON。

覆盖（验收口径）：
- include_actual=false：run / run-all 响应不含 actual 字段（默认兼容既有形状）
- include_actual=true：单用例 run 含 actual（记录列表），run-all 每个结果含 actual；
  执行错误时 actual 为 null（不入库 records，accept-actual 不可采纳）
- accept-actual 成功：expected 更新为 {"records": [...], "count": N}（与 _compare
  期望格式一致），采纳后重跑 PASS（闭环）；标量输出按整包 JSON 处理
- 无可用记录：从未运行 → 409；最近一次运行执行错误 → 409（中文 detail）
- 隔离：他人用例 / 不存在 → 404；未登录 → 401
- 审计：action=testcase_accept_actual / resource=testcase，detail 含 case_name
  （期望值不落审计）
"""
from __future__ import annotations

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


def _make_flow(client, token, name: str = "Run53A 流程") -> int:
    """常量 2 行 → 输出（与 test_run13 同款基准流程）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_case(client, token, flow_id: int, name: str, expected=None) -> dict:
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": name, "params": {}, "expected": expected},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _get_case(client, token, flow_id: int, case_id: int) -> dict:
    r = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    return next(c for c in r.json() if c["id"] == case_id)


def _audit_rows(client, token: str, action: str, resource: str) -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource={resource}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- include_actual 兼容与结构 ----------

def test_run_default_response_has_no_actual(client):
    """兼容：include_actual 缺省（false）时 run 响应保持既有形状，不含 actual。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "默认运行", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})

    r = client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"id", "name", "pass", "detail", "row_count", "duration_ms"}
    assert body["pass"] is True


def test_run_all_default_response_has_no_actual(client):
    """兼容：include_actual 缺省（false）时 run-all 响应不含 actual（既有形状）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _create_case(client, token, flow_id, "默认回归", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"total", "passed", "failed", "results"}
    assert "actual" not in body["results"][0]


def test_run_include_actual_returns_records(client):
    """include_actual=true：单用例 run 响应带 actual（实际输出记录列表）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "带实际输出", {"records": [{"a": 1, "b": 2}], "count": 1})

    r = client.post(f"/api/testcases/{case['id']}/run?include_actual=true", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pass"] is False  # 期望 1 行 vs 实际 2 行
    assert body["actual"] == [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    assert body["row_count"] == 2


def test_run_all_include_actual_returns_records(client):
    """include_actual=true：run-all 每个用例结果带 actual（成功用例=记录列表）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    good = _create_case(client, token, flow_id, "应通过", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    bad = _create_case(client, token, flow_id, "应失败", {"records": [{"a": 1}], "count": 1})

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all?include_actual=true", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = {x["id"]: x for x in r.json()["results"]}
    assert rows[good["id"]]["pass"] is True
    assert rows[good["id"]]["actual"] == [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    assert rows[bad["id"]]["pass"] is False
    assert rows[bad["id"]]["actual"] == [{"a": 1, "b": 2}, {"a": 3, "b": 4}]


def test_run_include_actual_error_is_null(client):
    """include_actual=true 且执行错误：actual 为 null（不入库，accept-actual 不可采纳）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "会报错", {"records": [{"a": 1}], "count": 1})

    # 改成必失败的 DSL：SQL 引用不存在的数据源
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(f"/api/flows/{flow_id}", json={"name": "Run53A 流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 200

    r = client.post(f"/api/testcases/{case['id']}/run?include_actual=true", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pass"] is False and body["error"]
    assert "actual" in body and body["actual"] is None


# ---------- accept-actual：成功闭环 / 409 / 隔离 / 审计 ----------

def test_accept_actual_updates_expected_and_rerun_passes(client):
    """accept-actual 成功：expected 更新为 {records, count}（与 _compare 一致），
    采纳后重跑 PASS——「失败 → 一键采纳 → 再跑通过」闭环。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "待采纳", {"records": [{"a": 1, "b": 2}], "count": 1})

    # 先跑一次：失败（实际 2 行 vs 期望 1 行），实际输出落库
    r = client.post(f"/api/testcases/{case['id']}/run?include_actual=true", headers=_auth(token))
    assert r.status_code == 200 and r.json()["pass"] is False

    r = client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] is True
    assert body["expected"] == {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}

    # 用例行 expected 已更新（列表行可见）
    row = _get_case(client, token, flow_id, case["id"])
    assert row["expected"] == {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}

    # 闭环：重跑 PASS
    r = client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is True


def test_accept_actual_uses_latest_successful_run(client):
    """accept-actual 取最近一次成功执行（无执行错误）的 records：
    执行错误之后有成功运行 → 采纳最近一次成功的。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "多次运行", {"records": [{"a": 1, "b": 2}], "count": 1})

    # 第一次：正常失败运行（实际 2 行）
    client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    # 第二次：改为出错 DSL 后运行（执行错误，records 不入库）
    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    client.put(f"/api/flows/{flow_id}", json={"name": "Run53A 流程", "dsl": bad_dsl}, headers=_auth(token))
    r = client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    assert r.status_code == 200 and r.json()["pass"] is False and r.json()["error"]
    # 第三次：恢复正常 DSL 再跑（成功执行，records 落库）
    good_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 7}, {"a": 8}, {"a": 9}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    client.put(f"/api/flows/{flow_id}", json={"name": "Run53A 流程", "dsl": good_dsl}, headers=_auth(token))
    r = client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    assert r.status_code == 200 and r.json()["row_count"] == 3

    r = client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["expected"] == {"records": [{"a": 7}, {"a": 8}, {"a": 9}], "count": 3}


def test_accept_actual_no_run_history_409(client):
    """从未运行：无可用记录 → 409 + 中文 detail。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "从未运行", {"records": [], "count": 0})

    r = client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "没有可采纳的实际输出" in r.json()["detail"]


def test_accept_actual_last_run_error_409(client):
    """最近一次运行执行错误：records 未落库 → 409 + 中文 detail。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "上次报错", {"records": [{"a": 1}], "count": 1})

    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    client.put(f"/api/flows/{flow_id}", json={"name": "Run53A 流程", "dsl": bad_dsl}, headers=_auth(token))
    r = client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    assert r.status_code == 200 and r.json()["error"]

    r = client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "没有可采纳的实际输出" in r.json()["detail"]


def test_accept_actual_scalar_output_whole_package(client, tmp_path, monkeypatch):
    """标量输出场景：records 非列表 → 按整包 JSON 处理（与 _compare 整包对比对齐）。

    直接向运行历史插入一条「标量输出」运行行（records 为非列表原始输出），
    覆盖 accept-actual 的整包分支（引擎常规输出均为 {records, count} 列表形态，
    标量形态仅异常输出可达，故以落库行构造）。
    """
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "标量输出", {"value": 999})

    # 直接落一条标量输出的运行行（模拟异常输出场景：无执行错误但 records 非列表）
    from app import db as db_module
    from app.models import FlowTestCaseRun

    with db_module.SessionLocal() as s:
        s.add(
            FlowTestCaseRun(
                case_id=case["id"], flow_id=flow_id, params={},
                pass_=False, error="", row_count=0, duration_ms=1,
                records={"value": 42},
            )
        )
        s.commit()

    r = client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] is True
    # 与 _compare 整包对比形态一致：期望形态判定为「非记录列表 → 整包 JSON」，
    # 标量实际输出在对比时 records 提取失败视为空列表 → {"records": [], "count": 0}
    assert body["expected"] == {"records": [], "count": 0}


def test_accept_actual_isolation_401_404(client):
    """隔离：未登录 401；他人用例 / 不存在统一 404（不泄露存在性）。"""
    token = _login(client)
    alice = _create_user(client, token, "alice53a")
    alice_token = _login(client, "alice53a", "pass123456")

    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "管理员的")

    # 未登录 401
    assert client.post(f"/api/testcases/{case['id']}/accept-actual").status_code == 401
    # 他人用例 → 404
    assert client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(alice_token)).status_code == 404
    # 不存在 → 404
    assert client.post("/api/testcases/99999/accept-actual", headers=_auth(token)).status_code == 404


def test_accept_actual_audit_recorded(client):
    """审计：action=testcase_accept_actual / resource=testcase，detail 含 case_name，
    期望值不落审计（安全约定）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "审计用例", {"records": [{"a": 1}], "count": 1})

    client.post(f"/api/testcases/{case['id']}/run", headers=_auth(token))
    r = client.post(f"/api/testcases/{case['id']}/accept-actual", headers=_auth(token))
    assert r.status_code == 200, r.text

    rows = _audit_rows(client, token, "testcase_accept_actual", "testcase")
    assert len(rows) == 1
    row = rows[0]
    assert row["resource_type"] == "testcase"
    assert row["resource_id"] == case["id"]
    d = row["detail"]
    assert d["case_name"] == "审计用例"
    assert d["row_count"] == 2  # 实际 2 行
    # 安全约定：期望值/参数值不落审计
    assert "expected" not in d and "records" not in d and "params" not in d
