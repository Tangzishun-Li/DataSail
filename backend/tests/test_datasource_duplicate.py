"""Run31-F 数据源复制（快速克隆）：字段复制 / 密码留空 / 名称后缀 / 覆盖改名 / 404 / 权限 / 审计 / 健康状态不复制。

覆盖验收标准：非敏感配置全量复制、password_encrypted 为空、name 自动加
「（副本）」后缀且可被请求体覆盖、不存在 id 404、权限与创建一致
（get_owned_or_404：非拥有者普通用户 404，管理员可复制他人数据源）。
"""
from __future__ import annotations

import sqlite3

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


@pytest.fixture()
def meta_db_path(tmp_path):
    return tmp_path / "meta.db"


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(client, token, **over):
    body = {
        "name": "订单库",
        "db_type": "mysql",
        "host": "db.internal",
        "port": 3306,
        "database": "orders",
        "username": "reader",
        "password": "s3cret-pass",
        "options": {"charset": "utf8mb4"},
        "tags": ["测试"],
    }
    body.update(over)
    r = client.post("/api/datasources", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _dup(client, token, ds_id: int, body=None):
    return client.post(f"/api/datasources/{ds_id}/duplicate", json=body, headers=_auth(token))


def test_duplicate_copies_all_fields_with_suffix(client):
    """非敏感配置全量复制 + name 自动加「（副本）」后缀；响应不含密码字段。"""
    token = _login(client)
    ds = _create(client, token)

    r = _dup(client, token, ds["id"])
    assert r.status_code == 201, r.text
    copy = r.json()

    assert copy["id"] != ds["id"]
    assert copy["name"] == "订单库（副本）"
    assert copy["db_type"] == "mysql"
    assert copy["host"] == "db.internal"
    assert copy["port"] == 3306
    assert copy["database"] == "orders"
    assert copy["username"] == "reader"
    assert copy["options"] == {"charset": "utf8mb4"}
    assert copy["tags"] == ["测试"]
    assert copy["owner_id"] == ds["owner_id"]
    assert "password" not in copy
    assert "password_encrypted" not in copy

    # 列表出现副本
    listed = client.get("/api/datasources", headers=_auth(token)).json()
    names = [x["name"] for x in listed]
    assert "订单库（副本）" in names


def test_duplicate_password_not_copied(client, meta_db_path):
    """副本密码必须为空（源密码 Fernet 密文不回拷）；健康状态也不复制。"""
    token = _login(client)
    ds = _create(client, token)

    r = _dup(client, token, ds["id"])
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    conn = sqlite3.connect(meta_db_path)
    try:
        row = conn.execute(
            "SELECT password_encrypted, last_tested_at, last_test_ok FROM datasources WHERE id = ?",
            (copy_id,),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert row[0] == ""  # 密码留空
    assert row[1] is None and row[2] is None  # 副本默认未测试


def test_duplicate_health_state_not_copied(client):
    """源数据源测试过（健康状态落库）→ 副本仍为未测试。"""
    token = _login(client)
    db_path = "/tmp/run31f_test_health.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    try:
        ds = _create(client, token, name="健康库", db_type="sqlite", options={"path": db_path})
        r = client.post(f"/api/datasources/{ds['id']}/test", headers=_auth(token))
        assert r.status_code == 200, r.text

        copy = _dup(client, token, ds["id"]).json()
        assert copy["last_tested_at"] is None
        assert copy["last_test_ok"] is None
    finally:
        import os

        for p in (db_path, db_path + "-wal", db_path + "-shm"):
            if os.path.exists(p):
                os.remove(p)


def test_duplicate_name_override(client):
    """请求体 name 覆盖默认后缀名。"""
    token = _login(client)
    ds = _create(client, token)

    r = _dup(client, token, ds["id"], {"name": "测试环境订单库"})
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "测试环境订单库"


@pytest.mark.parametrize("bad", [{"name": ""}, {"name": "  "}])
def test_duplicate_name_override_invalid_422(client, bad):
    """name 覆盖为空/纯空白 → 422（缺省后缀才是默认行为）。"""
    token = _login(client)
    ds = _create(client, token)
    r = _dup(client, token, ds["id"], bad)
    assert r.status_code == 422, r.text


def test_duplicate_name_override_null_uses_default_suffix(client):
    """显式传 null = 视为缺省 → 自动加「（副本）」后缀。"""
    token = _login(client)
    ds = _create(client, token)
    r = _dup(client, token, ds["id"], {"name": None})
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "订单库（副本）"


def test_duplicate_not_found_404(client):
    token = _login(client)
    r = _dup(client, token, 99999)
    assert r.status_code == 404


def test_duplicate_requires_auth(client):
    r = client.post("/api/datasources/1/duplicate")
    assert r.status_code == 401


def test_duplicate_permission_non_owner_404(client):
    """普通用户不能复制他人数据源（404 不泄露存在性）；管理员可以。"""
    admin_token = _login(client)
    ds = _create(client, admin_token, name="管理员的库")

    # 建普通用户 alice
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    alice_token = r.json()["access_token"]

    # alice 复制管理员的库 → 404
    r = _dup(client, alice_token, ds["id"])
    assert r.status_code == 404

    # alice 复制自己的库 → 201，owner 是 alice
    mine = _create(client, alice_token, name="alice 的库")
    r = _dup(client, alice_token, mine["id"])
    assert r.status_code == 201
    assert r.json()["owner_id"] == mine["owner_id"]

    # 管理员复制 alice 的库 → 201，owner 是管理员（与创建语义一致）
    r = _dup(client, admin_token, mine["id"])
    assert r.status_code == 201
    assert r.json()["owner_id"] == ds["owner_id"]


def test_duplicate_audited(client):
    """复制落审计：action=duplicate，detail 含 source_id 与副本名（不含密码）。"""
    token = _login(client)
    ds = _create(client, token)
    copy = _dup(client, token, ds["id"]).json()

    r = client.get("/api/admin/audit-logs?resource=datasource&action=duplicate", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["resource_id"] == copy["id"]
    assert items[0]["detail"]["source_id"] == ds["id"]
    assert items[0]["detail"]["name"] == "订单库（副本）"
    assert "password" not in str(items[0]["detail"])


def test_duplicate_sqlite_options_copied(client):
    """sqlite 数据源（options.path 承载连接信息）同样全量复制。"""
    token = _login(client)
    ds = _create(client, token, name="本地库", db_type="sqlite", host="", port=0,
                 database="", username="", password="", options={"path": "/tmp/run31f.db"})

    copy = _dup(client, token, ds["id"]).json()
    assert copy["name"] == "本地库（副本）"
    assert copy["db_type"] == "sqlite"
    assert copy["options"] == {"path": "/tmp/run31f.db"}
    assert copy["host"] == ""
