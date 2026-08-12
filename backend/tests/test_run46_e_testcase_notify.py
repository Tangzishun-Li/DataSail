"""Run46-E 测试用例回归失败站内通知（回归资产可感知）。

覆盖验收逐条（后端可测部分；前端「类型开关关闭后不显示」为 Run31-E 既有
localStorage 过滤语义，由冒烟脚本 e2e_run46_e_smoke.py 覆盖——后端写入链路
不受前端开关影响，与既有各 kind 同口径）：
- 批量回归（run-all）有失败/错误用例 → 站内通知写入：kind=testcase_failed、
  title 含流程名、body 含「失败 N/总 M」+ 失败用例名列表、flow_id 关联；
- 全绿 → 不通知；
- 单用例运行失败（与期望不符 / 执行错误两条路径）→ 同样通知；
- 1h 去重：同 kind+title 窗口内反复失败不重复写入（run-all 与单用例互相去重）；
- body 用例名最多列 5 个，超出追加「等 K 个」（K=剩余未列出数）；
- 类型注册：通知中心 kind 筛选 / 未读计数端点认得 testcase_failed。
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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client, token, name: str = "Run46E 回归流程") -> int:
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


def _make_failing_flow(client, token, name: str = "Run46E 必失败流程") -> int:
    """SQL 引用不存在的数据源 → 每次运行必然执行错误（error 路径）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_case(client, token, flow_id: int, name: str, expected: dict | None) -> int:
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": name, "params": {}, "expected": expected},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


GOOD_EXP = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}
BAD_EXP = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3}


def _notices(client, token, kind: str = "testcase_failed") -> list[dict]:
    """全部 testcase_failed 通知（新 → 旧）。"""
    r = client.get(f"/api/notifications?kind={kind}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------------- 1) 批量回归有失败 → 通知写入 ----------------

def test_run_all_with_failures_writes_notification(client):
    """run-all 通过/失败混合：失败 1/2 → 站内通知写入（kind/title/body/flow_id）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _create_case(client, token, flow_id, "应通过", GOOD_EXP)
    _create_case(client, token, flow_id, "应失败", BAD_EXP)

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["passed"] == 1 and r.json()["failed"] == 1, r.json()

    items = _notices(client, token)
    assert len(items) == 1, items
    n = items[0]
    assert n["kind"] == "testcase_failed"
    assert "Run46E 回归流程" in n["title"]  # title 含流程名
    assert "失败 1/2" in n["body"]
    assert "应失败" in n["body"] and "应通过" not in n["body"]
    assert n["flow_id"] == flow_id
    assert n["read"] is False


# ---------------- 2) 全绿 → 不通知 ----------------

def test_run_all_all_green_no_notification(client):
    """全部用例通过：不写任何 testcase_failed 通知。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _create_case(client, token, flow_id, "基准1", GOOD_EXP)
    _create_case(client, token, flow_id, "基准2", GOOD_EXP)

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["failed"] == 0

    items = _notices(client, token)
    assert items == [], items
    # 未读角标也不应被污染
    r = client.get("/api/notifications/unread-count?kind=testcase_failed", headers=_auth(token))
    assert r.json()["count"] == 0


# ---------------- 3) 单用例运行失败 → 通知 ----------------

def test_single_case_compare_fail_notifies(client):
    """单用例运行与期望不符（行数不一致）→ 通知写入。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "单跑失败", BAD_EXP)

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is False

    items = _notices(client, token)
    assert len(items) == 1, items
    n = items[0]
    assert "Run46E 回归流程" in n["title"]
    assert "失败 1/1" in n["body"]
    assert "单跑失败" in n["body"]
    assert n["flow_id"] == flow_id


def test_single_case_run_error_notifies(client):
    """单用例运行执行错误（error 路径）→ 同样通知。"""
    token = _login(client)
    flow_id = _make_failing_flow(client, token)
    case_id = _create_case(client, token, flow_id, "执行报错", None)

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is False and r.json()["error"]

    items = _notices(client, token)
    assert len(items) == 1, items
    assert "失败 1/1" in items[0]["body"] and "执行报错" in items[0]["body"]


def test_single_case_pass_no_notification(client):
    """单用例运行通过：不通知。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "单跑通过", GOOD_EXP)

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200 and r.json()["pass"] is True
    assert _notices(client, token) == []


# ---------------- 4) 1h 去重 ----------------

def test_dedupe_within_1h_window(client):
    """同 kind+title 1 小时内反复失败：只写一条（run-all 与单用例互相去重）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    bad_id = _create_case(client, token, flow_id, "应失败", BAD_EXP)

    # 第一次 run-all 失败 → 通知 1 条
    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.json()["failed"] == 1
    assert len(_notices(client, token)) == 1

    # 窗口内再次 run-all 失败 → 不重复写入
    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.json()["failed"] == 1
    assert len(_notices(client, token)) == 1

    # 窗口内单用例运行失败（同 kind+title）→ 同样被去重吞掉
    r = client.post(f"/api/testcases/{bad_id}/run", headers=_auth(token))
    assert r.json()["pass"] is False
    assert len(_notices(client, token)) == 1

    # 不同流程失败（title 不同）→ 不受影响，各写一条
    flow2 = _make_flow(client, token, name="Run46E 另一流程")
    _create_case(client, token, flow2, "另一个失败", BAD_EXP)
    r = client.post(f"/api/flows/{flow2}/testcases/run-all", headers=_auth(token))
    assert r.json()["failed"] == 1
    items = _notices(client, token)
    assert len(items) == 2, items
    assert {n["flow_id"] for n in items} == {flow_id, flow2}


# ---------------- 5) 失败用例名最多列 5 个 ----------------

def test_body_lists_at_most_5_names(client):
    """失败 7 个：body 只列前 5 个 + 「等 2 个」。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    names = [f"失败用例{i}" for i in range(7)]
    for nm in names:
        _create_case(client, token, flow_id, nm, BAD_EXP)

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.json()["failed"] == 7

    items = _notices(client, token)
    assert len(items) == 1
    body = items[0]["body"]
    assert "失败 7/7" in body
    for nm in names[:5]:
        assert nm in body
    assert "等 2 个" in body
    assert "失败用例6" not in body  # 第 6、7 个只进省略计数


# ---------------- 6) 类型注册：通知中心筛选 / 未读计数认得新 kind ----------------

def test_kind_registered_for_filter_and_unread(client):
    """VALID_KINDS 白名单含 testcase_failed：kind 筛选列表 / 未读计数端点不 400。"""
    token = _login(client)
    r = client.get("/api/notifications?kind=testcase_failed", headers=_auth(token))
    assert r.status_code == 200
    r = client.get("/api/notifications/unread-count?kind=testcase_failed", headers=_auth(token))
    assert r.status_code == 200

    # 实际写入后：未读计数 1，标记已读后归零
    flow_id = _make_flow(client, token)
    _create_case(client, token, flow_id, "应失败", BAD_EXP)
    client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    r = client.get("/api/notifications/unread-count?kind=testcase_failed", headers=_auth(token))
    assert r.json()["count"] == 1

    nid = _notices(client, token)[0]["id"]
    r = client.post(f"/api/notifications/{nid}/read", headers=_auth(token))
    assert r.status_code == 200
    r = client.get("/api/notifications/unread-count?kind=testcase_failed", headers=_auth(token))
    assert r.json()["count"] == 0
