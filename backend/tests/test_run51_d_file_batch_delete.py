"""Run51-D 文件资产多选批量删除——POST /api/files/batch-delete。

覆盖：
- 全删成功：无引用文件全部删除，返回 {deleted, skipped, details}，列表与 stats 同步；
- 部分引用跳过：被 excel_source 引用的文件默认 skipped(referenced)，force=true
  同单删语义可强删；引用计数不受影响（文件删除后流程仍在）；
- 他人文件跳过：普通用户对他人文件 skipped(forbidden)，管理员可删任意用户文件；
- 校验：空数组 422 / 无 body 422 / 超过 100 个 422；未登录 401；
- 边界：不存在的 id skipped(not_found)；同请求重复 id 只处理一次；
- 审计：每个被删文件落一行 action=file_delete / resource=file / batch=True，
  detail 带 deleted/skipped 计数（对齐 Run47-E testcases batch-delete 先例）。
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


def _csv_bytes(text: str = "name,amount\nAlice,100\nBob,200.5\n") -> bytes:
    return text.encode("utf-8")


def _upload(client, token: str, filename: str = "数据.csv", content: bytes | None = None) -> dict:
    r = client.post(
        "/api/files",
        files={"file": (filename, content if content is not None else _csv_bytes(), "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _excel_flow_dsl(file_id) -> dict:
    """excel_source → 输出 的流程 DSL（file_id 支持数字或字符串存法）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "数据.csv"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _batch_delete(client, token: str, ids: list[int], force: bool = False) -> dict:
    body: dict = {"ids": ids}
    if force:
        body["force"] = True
    r = client.post("/api/files/batch-delete", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _list_ids(client, token: str) -> list[int]:
    r = client.get("/api/files", headers=_auth(token))
    assert r.status_code == 200, r.text
    return [f["id"] for f in r.json()]


# ---------- 全删成功 ----------

def test_batch_delete_all_success(client):
    """三个无引用文件一次删光：deleted=3 / skipped=0 / details=[]；列表与 stats 同步。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")
    fb = _upload(client, token, "B.csv")
    fc = _upload(client, token, "C.csv")

    r = _batch_delete(client, token, [fa["id"], fb["id"], fc["id"]])
    assert r == {"deleted": 3, "skipped": 0, "details": []}

    assert _list_ids(client, token) == []
    st = client.get("/api/files/stats", headers=_auth(token)).json()
    assert st["count"] == 0
    assert st["total_bytes"] == 0
    assert st["orphan_count"] == 0


def test_batch_delete_partial_referenced_skipped(client):
    """混合批次：被引用的文件默认 skipped(referenced) 且明细带文件名；force=true 同单删语义可强删。"""
    token = _login(client)
    fa = _upload(client, token, "引用A.csv")
    fb = _upload(client, token, "孤儿B.csv")
    r = client.post("/api/flows", json={"name": "引用A", "dsl": _excel_flow_dsl(fa["id"])}, headers=_auth(token))
    assert r.status_code == 201, r.text

    r = _batch_delete(client, token, [fa["id"], fb["id"]])
    assert r["deleted"] == 1
    assert r["skipped"] == 1
    assert r["details"] == [{"id": fa["id"], "filename": "引用A.csv", "reason": "referenced"}]

    # 被引用的文件原样保留，引用计数不变；孤儿已删
    assert _list_ids(client, token) == [fa["id"]]
    lst = client.get("/api/files", headers=_auth(token)).json()
    assert lst[0]["ref_count"] == 1

    # force=true：引用文件也可批量强删（引用它的流程运行时才报错，同单删语义）
    r = _batch_delete(client, token, [fa["id"]], force=True)
    assert r == {"deleted": 1, "skipped": 0, "details": []}
    assert _list_ids(client, token) == []


def test_batch_delete_others_file_skipped(client):
    """归属隔离：普通用户批量删到他人文件 → skipped(forbidden) 不影响自己的批次；
    管理员 can_access 全量 → 可删他人文件。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "bob51d")
    bob_token = _login(client, "bob51d", "pass123456")

    fa = _upload(client, admin_token, "admin.csv")
    fb = _upload(client, bob_token, "bob.csv")

    # bob 的批次混入 admin 的文件：admin 的跳过，自己的删除
    r = _batch_delete(client, bob_token, [fa["id"], fb["id"]])
    assert r["deleted"] == 1
    assert r["skipped"] == 1
    assert r["details"] == [{"id": fa["id"], "filename": "admin.csv", "reason": "forbidden"}]
    assert _list_ids(client, bob_token) == []
    assert _list_ids(client, admin_token) == [fa["id"]]

    # 管理员批量删他人文件：can_access 全量 → 直接删除
    r = _batch_delete(client, admin_token, [fa["id"]])
    assert r == {"deleted": 1, "skipped": 0, "details": []}
    assert _list_ids(client, admin_token) == []


# ---------- 校验：空数组 / 无 body / 超限 / 未登录 ----------

def test_batch_delete_empty_and_missing_body_422(client):
    """空数组 422；无 body 422（缺字段由 FastAPI 校验）；超过 100 个 422。"""
    token = _login(client)

    r = client.post("/api/files/batch-delete", json={"ids": []}, headers=_auth(token))
    assert r.status_code == 422

    r = client.post("/api/files/batch-delete", headers=_auth(token))
    assert r.status_code == 422

    r = client.post("/api/files/batch-delete", json={"ids": list(range(101))}, headers=_auth(token))
    assert r.status_code == 422
    assert "100" in r.json()["detail"]


def test_batch_delete_requires_auth(client):
    """未登录 → 401（无 body 时 FastAPI 先过鉴权）。"""
    assert client.post("/api/files/batch-delete", json={"ids": [1]}).status_code == 401


# ---------- 边界：不存在 / 重复 id ----------

def test_batch_delete_not_found_and_duplicate_ids(client):
    """不存在的 id → skipped(not_found, filename=None) 且不影响其他项；
    同请求重复 id 只处理一次（deleted 不重复计数）。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")

    r = _batch_delete(client, token, [fa["id"], fa["id"], 999999])
    assert r["deleted"] == 1
    assert r["skipped"] == 1
    assert r["details"] == [{"id": 999999, "filename": None, "reason": "not_found"}]
    assert _list_ids(client, token) == []


# ---------- 审计 ----------

def test_batch_delete_audit_rows(client):
    """审计：每个被删文件落一行 action=file_delete / resource=file / batch=True，
    detail 带 deleted/skipped 计数与 force 标志；跳过项不落行。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")
    fb = _upload(client, token, "B.csv")
    r = client.post("/api/flows", json={"name": "引用A", "dsl": _excel_flow_dsl(fa["id"])}, headers=_auth(token))
    assert r.status_code == 201, r.text

    _batch_delete(client, token, [fa["id"], fb["id"]])  # fa 被引用跳过，fb 删除

    r = client.get("/api/admin/audit-logs?action=file_delete&resource=file", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = r.json()["items"]
    assert len(rows) == 1  # 只给真正删除的文件落行
    row = rows[0]
    assert row["resource_type"] == "file"
    assert row["resource_id"] == fb["id"]
    d = row["detail"]
    assert d["batch"] is True
    assert d["deleted"] == 1
    assert d["skipped"] == 1
    assert d["force"] is False
    assert d["username"] == "admin"
