"""Run23-E API Key 批量管理集成测试。

覆盖（对照验收清单）：
- 批量启停成功：{updated, deleted, skipped} 计数正确、状态实际翻转、审计落库
- 批量删除成功：列表减、{deleted} 计数正确、审计落库
- 越权/不存在跳过：普通用户批量操作他人 Key / 幽灵 id → skipped 计数、数据不动
- 管理员可批量操作任意 Key
- 空 ids → 400；batch-toggle 缺 enabled → 400
- 审计 detail 只记名称不落 Key 明文（与单条端点同一安全约定）
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    meta_db = tmp_path / "ext.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY);")
    conn.commit()
    conn.close()
    return meta_db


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


def _make_key(client, token: str, name: str) -> int:
    r = client.post("/api/apikeys", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _audit_items(client, token: str, **params) -> list[dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_batch_toggle_updates_and_audits(client):
    """批量禁用 2 个 Key：{updated: 2, skipped: 0}、状态翻转、审计 action=batch_toggle_key 落 2 条。"""
    admin = _login(client, "admin", "admin123")
    k1 = _make_key(client, admin, "批量启停A")
    k2 = _make_key(client, admin, "批量启停B")

    r = client.post("/api/keys/batch-toggle", json={"ids": [k1, k2], "enabled": False}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "deleted": 0, "skipped": 0}

    listed = {k["id"]: k for k in client.get("/api/apikeys", headers=_auth(admin)).json()}
    assert listed[k1]["enabled"] is False and listed[k2]["enabled"] is False

    rows = _audit_items(client, admin, action="batch_toggle_key")
    assert len(rows) == 2, [x["detail"] for x in rows]
    assert {x["resource_id"] for x in rows} == {k1, k2}
    assert all(x["detail"].get("enabled") is False for x in rows)

    # 再批量启用（含一个已处于目标状态的 id 去重）→ 仍计 updated=2，但只写 2 条新审计
    r = client.post(
        "/api/keys/batch-toggle",
        json={"ids": [k1, k1, k2], "enabled": True},
        headers=_auth(admin),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "deleted": 0, "skipped": 0}
    listed = {k["id"]: k for k in client.get("/api/apikeys", headers=_auth(admin)).json()}
    assert listed[k1]["enabled"] is True and listed[k2]["enabled"] is True
    assert len(_audit_items(client, admin, action="batch_toggle_key")) == 4


def test_batch_delete_removes_and_audits(client):
    """批量删除 2 个 Key：{deleted: 2, skipped: 0}、列表只剩 1、审计 action=batch_delete_key 落 2 条。"""
    admin = _login(client, "admin", "admin123")
    k1 = _make_key(client, admin, "批量删除A")
    k2 = _make_key(client, admin, "批量删除B")
    k3 = _make_key(client, admin, "批量删除C")

    r = client.post("/api/keys/batch-delete", json={"ids": [k1, k3]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "deleted": 2, "skipped": 0}

    listed = [k["id"] for k in client.get("/api/apikeys", headers=_auth(admin)).json()]
    assert listed == [k2]

    rows = _audit_items(client, admin, action="batch_delete_key")
    assert len(rows) == 2
    assert {x["resource_id"] for x in rows} == {k1, k3}
    # 审计 detail 只记名称，不落 Key 明文/前缀
    for x in rows:
        assert "key" not in x["detail"] and "key_prefix" not in x["detail"]
        assert x["detail"]["name"]


def test_batch_skips_foreign_and_missing(client):
    """普通用户批量操作他人 Key / 幽灵 id → skipped 计数且数据不动；管理员可跨用户操作。"""
    admin = _login(client, "admin", "admin123")
    u1 = _make_user(client, admin, "batchuser1")
    u2 = _make_user(client, admin, "batchuser2")
    a_key = _make_key(client, u1, "甲之Key")
    b_key = _make_key(client, u2, "乙之Key")

    # 甲批量删除 [自己的 Key, 乙的 Key, 不存在的 99999] → 只删自己的
    r = client.post(
        "/api/keys/batch-delete",
        json={"ids": [a_key, b_key, 99999]},
        headers=_auth(u1),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "deleted": 1, "skipped": 2}

    listed = [k["id"] for k in client.get("/api/apikeys", headers=_auth(admin)).json()]
    assert listed == [b_key]

    # 乙批量启停甲的 Key（已删，走不存在分支）→ skipped
    r = client.post("/api/keys/batch-toggle", json={"ids": [a_key], "enabled": False}, headers=_auth(u2))
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "deleted": 0, "skipped": 1}

    # 管理员批量删除乙的 Key → 成功（管理员全量）
    r = client.post("/api/keys/batch-delete", json={"ids": [b_key]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "deleted": 1, "skipped": 0}
    assert client.get("/api/apikeys", headers=_auth(admin)).json() == []


def test_batch_empty_ids_400(client):
    """空 ids → 400（两个端点一致）。"""
    admin = _login(client, "admin", "admin123")
    r = client.post("/api/keys/batch-delete", json={"ids": []}, headers=_auth(admin))
    assert r.status_code == 400
    assert "ids" in r.json()["detail"]
    r = client.post("/api/keys/batch-toggle", json={"ids": []}, headers=_auth(admin))
    assert r.status_code == 400


def test_batch_toggle_requires_enabled(client):
    """batch-toggle 缺 enabled → 400；batch-delete 不依赖 enabled。"""
    admin = _login(client, "admin", "admin123")
    k1 = _make_key(client, admin, "缺参Key")
    r = client.post("/api/keys/batch-toggle", json={"ids": [k1]}, headers=_auth(admin))
    assert r.status_code == 400
    assert "enabled" in r.json()["detail"]
    # batch-delete 带不带 enabled 都按删除处理（忽略该字段）
    r = client.post("/api/keys/batch-delete", json={"ids": [k1], "enabled": False}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "deleted": 1, "skipped": 0}
