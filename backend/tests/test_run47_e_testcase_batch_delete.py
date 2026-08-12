"""Run47-E 测试用例批量管理——批量删除 / 清空（回归资产治理）。

覆盖：
- POST /api/flows/{flow_id}/testcases/batch-delete：ids 数组逐条校验归属；
  不存在 → skipped(not_found)；属于其他流程 / 他人创建的用例 → skipped(forbidden)；
  同请求重复 id 只处理一次；返回 {deleted, skipped}
- 隔离：他人流程 batch-delete / 清空 → 404；未登录 → 401；流程不存在 → 404
- 审计：每条删除落一行（action=testcase_delete / resource=testcase，
  detail 含 flow_id + batch=True）；清空汇总一行（resource=flow + clear_all=True）
- DELETE /api/flows/{flow_id}/testcases 清空：全删 / 空流程幂等 {deleted: 0}
- 边界：ids 缺失 / 空数组 → 422
- 与 Run45-C 导入兼容：导入 → 批量清理 → 清空重建（资产治理闭环）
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


def _make_flow(client, token, name: str = "Run47E 流程") -> int:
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


# ---------- 批量删除：正常路径 / 逐条校验 / 重复 id ----------

def test_batch_delete_removes_selected(client):
    """batch-delete 删除选中用例，未选中的保留；返回 {deleted, skipped}。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    c1 = _create_case(client, token, flow_id, "A")
    c2 = _create_case(client, token, flow_id, "B")
    c3 = _create_case(client, token, flow_id, "C")

    r = client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete",
        json={"ids": [c1["id"], c2["id"]]},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "skipped": []}, r.text

    left = _list_cases(client, token, flow_id)
    assert [c["name"] for c in left] == ["C"]


def test_batch_delete_skips_not_found_and_foreign(client):
    """不存在 id → not_found；其他流程的用例 id → forbidden；均静默跳过并报告。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "主流程")
    other_id = _make_flow(client, token, "另一流程")
    c1 = _create_case(client, token, flow_id, "A")
    c2 = _create_case(client, token, other_id, "别家")

    r = client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete",
        json={"ids": [c1["id"], c2["id"], 999999]},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] == 1, body
    reasons = {s["id"]: s["reason"] for s in body["skipped"]}
    assert reasons[c2["id"]] == "forbidden"
    assert reasons[999999] == "not_found"

    # 本流程仅 A 被删；别家流程用例不受影响
    assert len(_list_cases(client, token, flow_id)) == 0
    assert len(_list_cases(client, token, other_id)) == 1


def test_batch_delete_duplicate_ids_processed_once(client):
    """同请求内重复 id 只处理一次（不重复计数、不重复审计）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    c1 = _create_case(client, token, flow_id, "A")

    r = client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete",
        json={"ids": [c1["id"], c1["id"], c1["id"]]},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}, r.text
    # 审计只落一行
    assert len(_audit_rows(client, token, "testcase_delete", "testcase")) == 1


def test_batch_delete_skips_others_case_in_same_flow(client):
    """同流程内他人创建的用例：普通用户批量删除时 skipped(forbidden)。"""
    token = _login(client)
    bob = _create_user(client, token, "bob47e")
    bob_token = _login(client, "bob47e", "pass123456")

    # 管理员往 bob 流程塞一条（owner=admin）
    bob_flow = _make_flow(client, bob_token, "bob流程")
    c_own = _create_case(client, bob_token, bob_flow, "自己的")
    r = client.post(
        f"/api/flows/{bob_flow}/testcases",
        json={"name": "管理员塞的", "params": {}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    c_admin = r.json()

    r = client.post(
        f"/api/flows/{bob_flow}/testcases/batch-delete",
        json={"ids": [c_own["id"], c_admin["id"]]},
        headers=_auth(bob_token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] == 1, body
    assert body["skipped"] == [{"id": c_admin["id"], "reason": "forbidden"}], body

    # 管理员（is_admin）批量删除剩余那条：不受他人用例归属限制
    r = client.post(
        f"/api/flows/{bob_flow}/testcases/batch-delete",
        json={"ids": [c_admin["id"]]},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}, r.text


def test_batch_delete_bad_shape_422(client):
    """ids 缺失 / 空数组 → 422。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    assert client.post(f"/api/flows/{flow_id}/testcases/batch-delete", json={}, headers=_auth(token)).status_code == 422
    assert client.post(f"/api/flows/{flow_id}/testcases/batch-delete", json={"ids": []}, headers=_auth(token)).status_code == 422
    assert client.post(f"/api/flows/{flow_id}/testcases/batch-delete", json={"ids": "x"}, headers=_auth(token)).status_code == 422


# ---------- 隔离：他人流程 404 / 未登录 401 ----------

def test_batch_delete_isolation_and_401(client):
    """他人流程 batch-delete → 404（不泄露存在性）；未登录 → 401；流程不存在 → 404。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "管理员流程")
    alice = _create_user(client, token, "alice47e")
    alice_token = _login(client, "alice47e", "pass123456")
    c1 = _create_case(client, token, flow_id, "A")

    r = client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete",
        json={"ids": [c1["id"]]},
        headers=_auth(alice_token),
    )
    assert r.status_code == 404, r.text

    assert client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete", json={"ids": [c1["id"]]}
    ).status_code == 401
    assert client.post(
        "/api/flows/99999/testcases/batch-delete", json={"ids": [c1["id"]]}, headers=_auth(token)
    ).status_code == 404


# ---------- 审计落库 ----------

def test_batch_delete_audit_written(client):
    """每条删除落一行审计：action=testcase_delete / resource=testcase / batch=True。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "审计流程")
    c1 = _create_case(client, token, flow_id, "A")
    c2 = _create_case(client, token, flow_id, "B")

    r = client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete",
        json={"ids": [c1["id"], c2["id"], 12345]},  # 含一条跳过
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == 2

    rows = _audit_rows(client, token, "testcase_delete", "testcase")
    assert len(rows) == 2  # 只给真正删除的落审计
    ids = {row["resource_id"] for row in rows}
    assert ids == {c1["id"], c2["id"]}
    for row in rows:
        assert row["resource_type"] == "testcase"
        assert row["detail"]["batch"] is True
        assert row["detail"]["flow_id"] == flow_id


# ---------- 清空端点 ----------

def test_clear_all_deletes_everything(client):
    """DELETE /api/flows/{flow_id}/testcases 清空全部；空流程幂等返回 {deleted: 0}。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "清空流程")
    _create_case(client, token, flow_id, "A")
    _create_case(client, token, flow_id, "B")
    _create_case(client, token, flow_id, "C")

    r = client.delete(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 3}, r.text
    assert _list_cases(client, token, flow_id) == []

    # 空流程再清空：幂等
    r = client.delete(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 0}, r.text


def test_clear_all_isolation_audit(client):
    """清空：他人流程 404；未登录 401；审计汇总一行（resource=flow + clear_all=True）。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "清空审计流程")
    _create_case(client, token, flow_id, "A")
    _create_case(client, token, flow_id, "B")
    alice = _create_user(client, token, "carol47e")
    alice_token = _login(client, "carol47e", "pass123456")

    assert client.delete(f"/api/flows/{flow_id}/testcases", headers=_auth(alice_token)).status_code == 404
    assert client.delete(f"/api/flows/{flow_id}/testcases").status_code == 401
    assert client.delete("/api/flows/99999/testcases", headers=_auth(token)).status_code == 404

    r = client.delete(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200 and r.json() == {"deleted": 2}, r.text

    rows = _audit_rows(client, token, "testcase_delete", "flow")
    assert len(rows) == 1
    row = rows[0]
    assert row["resource_id"] == flow_id
    # write_audit 兜底补 username；其余字段与调用方传入一致
    assert row["detail"]["count"] == 2
    assert row["detail"]["batch"] is True
    assert row["detail"]["clear_all"] is True


# ---------- 与 Run45-C 导入兼容：资产治理闭环 ----------

def test_import_then_batch_cleanup_loop(client):
    """导入（Run45-C）→ 批量删除清理 → 清空重建：资产治理闭环。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "闭环流程")

    payload = {
        "cases": [
            {"name": "基准", "params": {"p": 1}, "expected": {"records": [{"a": 1}], "count": 1}},
            {"name": "新用例", "params": {"k": 1}, "expected": None},
            {"name": "临时用例", "params": {"t": 1}, "expected": None},
        ]
    }
    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 3

    rows = _list_cases(client, token, flow_id)
    assert len(rows) == 3

    # 批量删除 2 条（模拟清理过期用例）
    ids = [c["id"] for c in rows if c["name"] != "基准"]
    r = client.post(
        f"/api/flows/{flow_id}/testcases/batch-delete",
        json={"ids": ids},
        headers=_auth(token),
    )
    assert r.status_code == 200 and r.json()["deleted"] == 2, r.text
    assert [c["name"] for c in _list_cases(client, token, flow_id)] == ["基准"]

    # 清空重建：全部删掉后重新导入
    r = client.delete(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200 and r.json()["deleted"] == 1, r.text
    assert _list_cases(client, token, flow_id) == []

    r = client.post(f"/api/flows/{flow_id}/testcases/import", json=payload, headers=_auth(token))
    assert r.status_code == 200 and r.json()["imported"] == 3, r.text
    assert len(_list_cases(client, token, flow_id)) == 3
