"""Run50-D 测试用例复制——复制为「{原名} 副本」，params/expected 深拷贝，相似断言快速派生。

覆盖（验收口径）：
- POST /api/flows/{flow_id}/testcases/{case_id}/duplicate：201 返回新用例行，
  名称为「{原名} 副本」，params/expected 深拷贝（嵌套结构互不影响），
  last_pass/last_run_at 重置（副本从未跑过），created_at 刷新为新时刻，
  原用例行不被触碰
- 隔离：他人用例 / 他人流程 → 404；流程不存在 / 用例不存在 → 404；
  用例不属于该流程 → 404；未登录 → 401
- 审计：action=duplicate / resource=testcase，detail 含 {case_name, new_id}，
  source_id 与 flow_id 一并记录（params/expected 值不落审计）
- 命名冲突：允许重名（与流程复制 duplicate 语义一致，不强制唯一）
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


def _make_flow(client, token, name: str = "Run50D 流程") -> int:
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


def _create_case(client, token, flow_id: int, name: str, params: dict | None = None, expected=None) -> dict:
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": name, "params": params or {}, "expected": expected},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _list_cases(client, token, flow_id: int) -> list[dict]:
    r = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _audit_rows(client, token: str, action: str, resource: str) -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource={resource}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 复制成功：字段齐全新行 ----------

def test_duplicate_creates_copy_with_suffix_and_full_fields(client):
    """复制成功：201 返回新行，名带「 副本」后缀，params/expected 完整携带，状态重置。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    params = {"region": "华东", "limit": 10}
    expected = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}
    orig = _create_case(client, token, flow_id, "基准断言", params, expected)

    r = client.post(
        f"/api/flows/{flow_id}/testcases/{orig['id']}/duplicate",
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    copy = r.json()

    # 新行字段齐整（与列表行同构）
    assert set(copy.keys()) == {"id", "flow_id", "name", "params", "expected", "last_pass", "last_run_at", "created_at", "updated_at"}
    assert copy["id"] != orig["id"]
    assert copy["flow_id"] == flow_id
    assert copy["name"] == "基准断言 副本"  # 「{原名} 副本」后缀
    assert copy["params"] == params
    assert copy["expected"] == expected
    # 副本从未跑过：结果字段重置
    assert copy["last_pass"] is None and copy["last_run_at"] is None
    # created_at 刷新为复制时刻（不等于原行）
    assert copy["created_at"] and copy["created_at"] != orig["created_at"]

    # 列表里出现两条：原行未被触碰，副本行在列
    rows = _list_cases(client, token, flow_id)
    assert len(rows) == 2
    orig_row = next(x for x in rows if x["id"] == orig["id"])
    copy_row = next(x for x in rows if x["id"] == copy["id"])
    assert orig_row == orig  # 原行完全不变
    assert copy_row["name"] == "基准断言 副本"


def test_duplicate_deep_copy_is_independent(client):
    """深拷贝：嵌套 params/expected 独立——改副本不影响原用例；expected=None 也复制为空。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    params = {"filters": {"min": 1, "tags": ["a", "b"]}, "list": [1, 2, 3]}
    expected = {"records": [{"a": 1, "b": [1, 2]}, {"a": 3, "b": [3]}], "count": 2}
    orig = _create_case(client, token, flow_id, "嵌套", params, expected)
    # 无期望的用例（expected=None）也应能复制
    plain = _create_case(client, token, flow_id, "无期望", {"k": 1}, None)

    r = client.post(f"/api/flows/{flow_id}/testcases/{orig['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["expected"] == expected and copy["params"] == params

    # 修改副本（改名 + 换参数 + 换期望）→ 原用例完全不受影响（深拷贝独立性）
    r = client.patch(
        f"/api/testcases/{copy['id']}",
        json={"name": "嵌套改版", "params": {"filters": {"min": 9, "tags": ["z"]}}, "expected": {"records": [], "count": 0}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    orig_after = next(x for x in _list_cases(client, token, flow_id) if x["id"] == orig["id"])
    assert orig_after["name"] == "嵌套"
    assert orig_after["params"] == params
    assert orig_after["expected"] == expected

    # expected=None 的用例：副本同样为 None
    r = client.post(f"/api/flows/{flow_id}/testcases/{plain['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["expected"] is None and r.json()["name"] == "无期望 副本"


# ---------- 隔离：越权 / 不存在统一 404 ----------

def test_duplicate_isolation_404(client):
    """隔离：他人用例/他人流程/不存在/不属于该流程统一 404；未登录 401。"""
    token = _login(client)
    alice = _create_user(client, token, "alice50d")
    alice_token = _login(client, "alice50d", "pass123456")

    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "管理员的")
    other_flow = _make_flow(client, token, "另一个流程")

    # 未登录 401
    assert client.post(f"/api/flows/{flow_id}/testcases/{case['id']}/duplicate").status_code == 401
    # 他人用例 → 404（alice 无权访问 admin 的流程与用例）
    assert client.post(
        f"/api/flows/{flow_id}/testcases/{case['id']}/duplicate", headers=_auth(alice_token)
    ).status_code == 404
    # 用例非本人创建（admin 建在 alice 自己流程里）→ alice 复制 404（用例归属隔离）
    alice_flow = _make_flow(client, alice_token, "alice 的流程")
    admin_case_in_alice_flow = _create_case(client, token, alice_flow, "admin 建的")
    assert client.post(
        f"/api/flows/{alice_flow}/testcases/{admin_case_in_alice_flow['id']}/duplicate",
        headers=_auth(alice_token),
    ).status_code == 404
    # 管理员可见全部（与 flows duplicate 同款权限语义）：复制他人用例成功
    alice_case = _create_case(client, alice_token, alice_flow, "alice 的用例")
    assert client.post(
        f"/api/flows/{alice_flow}/testcases/{alice_case['id']}/duplicate", headers=_auth(token)
    ).status_code == 201
    # 流程不存在 → 404
    assert client.post(
        f"/api/flows/99999/testcases/{case['id']}/duplicate", headers=_auth(token)
    ).status_code == 404
    # 用例不存在 → 404
    assert client.post(
        f"/api/flows/{flow_id}/testcases/99999/duplicate", headers=_auth(token)
    ).status_code == 404
    # 用例不属于该流程（同一用户的两个流程间串路径）→ 404
    assert client.post(
        f"/api/flows/{other_flow}/testcases/{case['id']}/duplicate", headers=_auth(token)
    ).status_code == 404


# ---------- 审计 ----------

def test_duplicate_audit_detail(client):
    """审计：action=duplicate / resource=testcase，detail 含 {case_name, new_id} + source_id/flow_id。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "审计流程")
    case = _create_case(client, token, flow_id, "待复制")

    r = client.post(f"/api/flows/{flow_id}/testcases/{case['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    new_id = r.json()["id"]

    rows = _audit_rows(client, token, "duplicate", "testcase")
    assert len(rows) == 1
    row = rows[0]
    assert row["resource_type"] == "testcase"
    assert row["resource_id"] == new_id  # 审计指向新副本
    d = row["detail"]
    assert d["case_name"] == "待复制 副本"
    assert d["new_id"] == new_id
    assert d["source_id"] == case["id"]
    assert d["flow_id"] == flow_id
    # 安全约定：params/expected 值不落审计
    assert "params" not in d and "expected" not in d


# ---------- 命名冲突：允许重名 ----------

def test_duplicate_allows_duplicate_names(client):
    """命名冲突：连续复制两次 → 两条同名「{原名} 副本」并存（不强制唯一，与流程复制一致）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case = _create_case(client, token, flow_id, "同名基准")

    r1 = client.post(f"/api/flows/{flow_id}/testcases/{case['id']}/duplicate", headers=_auth(token))
    r2 = client.post(f"/api/flows/{flow_id}/testcases/{case['id']}/duplicate", headers=_auth(token))
    assert r1.status_code == 201 and r2.status_code == 201, f"{r1.text} / {r2.text}"
    assert r1.json()["id"] != r2.json()["id"]

    rows = _list_cases(client, token, flow_id)
    copies = [x for x in rows if x["name"] == "同名基准 副本"]
    assert len(copies) == 2  # 重名共存
    assert len(rows) == 3
