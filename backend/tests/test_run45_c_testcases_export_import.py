"""Run45-C 测试用例集导出 / 导入——回归资产跨实例迁移。

覆盖：
- GET  /api/flows/{flow_id}/testcases/export：形状（flow_id/flow_name/
  exported_at/schema_version=1/cases），cases 仅业务字段（无 id/created_at/
  last_pass 等实例态字段）；无用例返回 cases: [] 不 404
- 隔离：他人流程导出/导入 → 404；未登录 → 401
- POST /api/flows/{flow_id}/testcases/import：仅 {cases: [...]} 或 export 全形状；
  按名 upsert（同名覆盖更新 params/expected）；非法单条跳过不阻断整批，
  errors 带 name+reason；审计 action=testcases_import / resource=flow 落库
- 边界：cases 非数组 / 缺少 cases → 422；expected 支持列表（与 create 一致）
"""
from __future__ import annotations

import json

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


def _make_flow(client, token, name: str = "Run45C 流程") -> int:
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


def _audit_rows(client, token: str, action: str, resource: str = "flow") -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource={resource}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 导出：形状 / 实例态字段剥离 / 空集 ----------

def test_export_shape_strips_instance_fields(client):
    """导出形状：schema_version=1 + 业务字段全量；id/created_at/last_pass 等不出现。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "导出流程A")
    exp = {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}
    _create_case(client, token, flow_id, "基准", {"p": "x"}, exp)
    _create_case(client, token, flow_id, "无期望", {}, None)

    r = client.get(f"/api/flows/{flow_id}/testcases/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["flow_id"] == flow_id
    assert body["flow_name"] == "导出流程A"
    assert body["schema_version"] == 1
    assert body["exported_at"]
    assert len(body["cases"]) == 2

    c0, c1 = body["cases"]
    assert c0 == {"name": "基准", "params": {"p": "x"}, "expected": exp}
    assert c1 == {"name": "无期望", "params": {}, "expected": None}
    # 实例态字段一个都不能出现在导出里
    for key in ("id", "flow_id", "owner_id", "created_at", "updated_at", "last_pass", "last_run_at"):
        assert key not in c0, f"导出不应包含实例态字段 {key}"


def test_export_empty_flow_returns_empty_cases(client):
    """无用例流程：导出返回 cases: []，不 404。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    r = client.get(f"/api/flows/{flow_id}/testcases/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["cases"] == []


# ---------- 隔离：他人流程 404 / 未登录 401 ----------

def test_export_import_isolation_and_401(client):
    """普通用户无法导出/导入他人流程（404 不泄露存在性）；未登录 401。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "管理员流程")
    alice = _create_user(client, token, "alice45c")
    alice_token = _login(client, "alice45c", "pass123456")

    r = client.get(f"/api/flows/{flow_id}/testcases/export", headers=_auth(alice_token))
    assert r.status_code == 404, r.text
    r = client.post(
        f"/api/flows/{flow_id}/testcases/import",
        json={"cases": [{"name": "x", "params": {}}]},
        headers=_auth(alice_token),
    )
    assert r.status_code == 404, r.text

    # 未登录
    assert client.get(f"/api/flows/{flow_id}/testcases/export").status_code == 401
    assert client.post(f"/api/flows/{flow_id}/testcases/import", json={"cases": []}).status_code == 401

    # 不存在的流程同样 404
    assert client.get("/api/flows/99999/testcases/export", headers=_auth(token)).status_code == 404


# ---------- 导入：upsert 覆盖 / 非法跳过 / 形状 422 ----------

def test_import_creates_and_upserts(client):
    """导入=按名 upsert：新名创建；同名覆盖 params/expected；参数一致保留。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    # 先有一个同名用例（参数 v1）
    _create_case(client, token, flow_id, "基准", {"p": "v1"}, {"records": [{"a": 1}], "count": 1})

    payload = {
        "cases": [
            {"name": "基准", "params": {"p": "v2"}, "expected": {"records": [{"a": 2}], "count": 1}},  # 同名 → 覆盖
            {"name": "新用例", "params": {"k": 1}, "expected": {"records": [{"a": 1, "b": 2}], "count": 1}},  # 新建
            {"name": "列表期望", "params": {}, "expected": [{"a": 1}]},  # expected 列表（与 create 同款宽松）
        ]
    }
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"imported": 3, "skipped": 0, "errors": []}, r.text

    rows = {c["name"]: c for c in _list_cases(client, token, flow_id)}
    assert rows["基准"]["params"] == {"p": "v2"}  # 覆盖更新
    assert rows["基准"]["expected"] == {"records": [{"a": 2}], "count": 1}
    assert rows["新用例"]["params"] == {"k": 1}
    assert rows["列表期望"]["expected"] == [{"a": 1}]

    # 再导入一次（内容相同）→ 仍 3 条、值不变（恢复幂等）
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 3
    assert len(_list_cases(client, token, flow_id)) == 3


def test_import_accepts_full_export_shape(client):
    """请求体可直接用 export 的完整形状（含 flow_id/exported_at 等头字段）。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "回环流程")
    _create_case(client, token, flow_id, "A", {"p": 1}, {"records": [{"a": 1}], "count": 1})

    exported = client.get(f"/api/flows/{flow_id}/testcases/export", headers=_auth(token)).json()
    exported["cases"].append({"name": "B", "params": {"q": 2}, "expected": None})
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=exported, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 2
    names = {c["name"] for c in _list_cases(client, token, flow_id)}
    assert names == {"A", "B"}


def test_import_invalid_rows_skipped_not_breaking_batch(client):
    """非法单条跳过并记 errors（name 空 / params 非对象 / 条目非对象），有效行照常导入。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    payload = {
        "cases": [
            {"name": "", "params": {}},  # name 空 → 跳过
            {"name": "坏参数", "params": "not-an-object"},  # params 非对象 → 跳过
            "not-a-dict",  # 条目非对象 → 跳过
            {"name": " 好用例 ", "params": {"p": 1}, "expected": {"records": [{"a": 1}], "count": 1}},  # 有效，name 会 strip
        ]
    }
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1, body
    assert body["skipped"] == 3, body
    assert len(body["errors"]) == 3
    assert body["errors"][0] == {"name": "", "reason": "用例名称不能为空"}
    assert body["errors"][1] == {"name": "坏参数", "reason": "params 必须是 JSON 对象"}
    assert body["errors"][2] == {"name": "", "reason": "用例必须是 JSON 对象"}

    rows = _list_cases(client, token, flow_id)
    assert len(rows) == 1 and rows[0]["name"] == "好用例"  # strip 后入库


def test_import_duplicate_names_within_payload_last_wins(client):
    """同一请求内重复名：后到覆盖先到（顺序 upsert），计数都算 imported。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    payload = {
        "cases": [
            {"name": "D", "params": {"v": 1}},
            {"name": "D", "params": {"v": 2}},
        ]
    }
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 2
    rows = _list_cases(client, token, flow_id)
    assert len(rows) == 1 and rows[0]["params"] == {"v": 2}


def test_import_bad_shape_422(client):
    """cases 缺失 / 非数组 → 422；空 cases 是无害空操作。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    assert client.post(f"/api/flows/{flow_id}/testcases/import", json={}, headers=_auth(token)).status_code == 422
    assert client.post(f"/api/flows/{flow_id}/testcases/import", json={"cases": {"a": 1}}, headers=_auth(token)).status_code == 422
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json={"cases": []}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"imported": 0, "skipped": 0, "errors": []}


# ---------- 审计落库 ----------

def test_import_audit_written(client):
    """导入成功落审计 action=testcases_import / resource=flow，detail 含数量与失败原因分布。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "审计流程")
    payload = {
        "cases": [
            {"name": "A", "params": {"p": 1}},
            {"name": "", "params": {}},
        ]
    }
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text

    rows = _audit_rows(client, token, "testcases_import")
    assert len(rows) == 1
    row = rows[0]
    assert row["resource_id"] == flow_id
    assert row["detail"]["imported"] == 1
    assert row["detail"]["skipped"] == 1
    assert row["detail"]["error_reasons"] == ["用例名称不能为空"]
    # 参数值不落审计
    assert "params" not in json.dumps(row["detail"])
