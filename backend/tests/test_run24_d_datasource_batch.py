"""Run24-D 数据源批量删除集成测试。

覆盖（对照验收清单）：
- 批量删除成功：{deleted, skipped: []} 计数正确、列表实际减少、审计落库（batch=True）
- 越权/不存在跳过：普通用户批量操作他人数据源 / 幽灵 id → skipped 带 reason、数据不动
- 管理员可批量删除任意数据源
- 同一请求内重复 id 去重（只处理一次，不重复计数）
- 空 ids → 400
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client, token: str, username: str, is_admin: bool = False) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, "pass123456")


def _make_ds(client, token: str, name: str) -> int:
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": f"/tmp/run24d_{name}.db"}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _list_ids(client, token: str) -> list[int]:
    r = client.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200, r.text
    return [ds["id"] for ds in r.json()]


def _audit_items(client, token: str, **params) -> list[dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_batch_delete_removes_and_audits(client):
    """批量删除 2 个数据源：{deleted: 2, skipped: []}、列表只剩 1、审计落 2 条（batch=True）。"""
    admin = _login(client, "admin", "admin123")
    d1 = _make_ds(client, admin, "批量删除A")
    d2 = _make_ds(client, admin, "批量删除B")
    d3 = _make_ds(client, admin, "批量删除C")

    r = client.post("/api/datasources/batch-delete", json={"ids": [d1, d3]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "skipped": []}

    assert _list_ids(client, admin) == [d2]

    rows = _audit_items(client, admin, action="delete", resource_type="datasource")
    assert len(rows) == 2, [x["detail"] for x in rows]
    assert {x["resource_id"] for x in rows} == {d1, d3}
    assert all(x["detail"].get("batch") is True for x in rows)


def test_batch_delete_skips_forbidden_and_missing(client):
    """普通用户批量删除 [自己的, 管理员的, 幽灵 id]：deleted=1、skipped=2 带 reason、他人数据不动。"""
    admin = _login(client, "admin", "admin123")
    alice = _make_user(client, admin, "alice")

    admin_ds = _make_ds(client, admin, "管理员库")
    alice_ds = _make_ds(client, alice, "alice 的库")
    ghost = 999999

    r = client.post(
        "/api/datasources/batch-delete",
        json={"ids": [alice_ds, admin_ds, ghost]},
        headers=_auth(alice),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] == 1
    assert body["skipped"] == [
        {"id": admin_ds, "reason": "forbidden"},
        {"id": ghost, "reason": "not_found"},
    ]

    # 管理员的库原封不动；alice 自己的库已删
    assert admin_ds in _list_ids(client, admin)
    assert alice_ds not in _list_ids(client, alice)
    # 越权/不存在不落审计（只落真实删除）
    rows = _audit_items(client, admin, action="delete", resource_type="datasource")
    assert [x["resource_id"] for x in rows] == [alice_ds]


def test_batch_delete_admin_can_delete_any(client):
    """管理员批量删除普通用户的数据源：正常删除不跳过。"""
    admin = _login(client, "admin", "admin123")
    alice = _make_user(client, admin, "alice")
    alice_ds = _make_ds(client, alice, "alice 的库")

    r = client.post("/api/datasources/batch-delete", json={"ids": [alice_ds]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    assert alice_ds not in _list_ids(client, alice)


def test_batch_delete_duplicate_ids_dedup(client):
    """同一请求内重复 id：只删一次，{deleted: 1, skipped: []}。"""
    admin = _login(client, "admin", "admin123")
    d1 = _make_ds(client, admin, "去重库")

    r = client.post("/api/datasources/batch-delete", json={"ids": [d1, d1, d1]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    assert d1 not in _list_ids(client, admin)


def test_batch_delete_empty_ids_400(client):
    """空 ids → 400。"""
    admin = _login(client, "admin", "admin123")
    r = client.post("/api/datasources/batch-delete", json={"ids": []}, headers=_auth(admin))
    assert r.status_code == 400


def test_batch_delete_requires_auth(client):
    r = client.post("/api/datasources/batch-delete", json={"ids": [1]})
    assert r.status_code == 401
