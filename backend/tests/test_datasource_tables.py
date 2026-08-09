"""表结构 API 测试：GET /api/datasources/{id}/tables。

覆盖：表/字段/类型/主键/行数、鉴权、归属隔离、连接失败、特殊表名引号转义。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            amount REAL,
            city TEXT
        );
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
        CREATE TABLE "order detail" (order_id INTEGER PRIMARY KEY, note TEXT);
        INSERT INTO "order detail" VALUES (1, 'x');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _create_sqlite_ds(client, token, path, name="本地示例库"):
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": str(path)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_tables_list_structure(client, external_db):
    """三库方言统一走 SQLAlchemy Inspector：sqlite 至少能列出表/字段/类型/主键/行数。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables", headers=_auth(token))
    assert r.status_code == 200, r.text
    tables = {t["name"]: t for t in r.json()["tables"]}

    assert set(tables) == {"customers", "order detail"}
    cust = tables["customers"]
    assert cust["row_count"] == 3
    cols = {c["name"]: c for c in cust["columns"]}
    assert list(cols) == ["id", "name", "amount", "city"]  # 保持定义顺序
    assert cols["id"]["primary_key"] is True
    assert cols["id"]["type"] == "INTEGER"
    assert cols["name"]["nullable"] is False
    assert cols["amount"]["type"] == "REAL"
    assert cols["city"]["nullable"] is True

    # 特殊表名（含空格）也能列出，且行数统计正确（引号转义生效）
    odd = tables["order detail"]
    assert odd["row_count"] == 1
    assert [c["name"] for c in odd["columns"]] == ["order_id", "note"]


def test_tables_requires_auth(client, external_db):
    r = client.get("/api/datasources/1/tables")
    assert r.status_code == 401


def test_tables_not_found(client, external_db):
    token = _login(client)
    r = client.get("/api/datasources/999/tables", headers=_auth(token))
    assert r.status_code == 404


def test_tables_owner_isolation(client, external_db):
    """普通用户只能看自己的数据源表结构。"""
    token = _login(client)  # admin
    admin_ds = _create_sqlite_ds(client, token, external_db, name="管理员的库")

    # 注册一个普通用户
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pw123456"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    token2 = client.post("/api/auth/login", json={"username": "alice", "password": "pw123456"}).json()["access_token"]

    # alice 看不到 admin 的数据源 → 404
    r = client.get(f"/api/datasources/{admin_ds}/tables", headers=_auth(token2))
    assert r.status_code == 404

    # alice 自己的数据源可以看到
    alice_ds = _create_sqlite_ds(client, token2, external_db, name="alice 的库")
    r = client.get(f"/api/datasources/{alice_ds}/tables", headers=_auth(token2))
    assert r.status_code == 200
    assert "customers" in {t["name"] for t in r.json()["tables"]}


def test_tables_connection_failure(client, tmp_path):
    """连接失败的数据源 → 400（错误信息可读）。sqlite 对不存在的文件会自动建库，
    因此用「不存在的目录下的路径」触发真实连接失败。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, tmp_path / "no_such_dir" / "x.db")
    r = client.get(f"/api/datasources/{ds_id}/tables", headers=_auth(token))
    assert r.status_code == 400
    assert "Error" in r.json()["detail"] or "error" in r.json()["detail"].lower()


def test_tables_empty_db(client, tmp_path):
    """空库返回空表清单（不报错）。"""
    token = _login(client)
    db_path = tmp_path / "empty.db"
    sqlite3.connect(db_path).close()
    ds_id = _create_sqlite_ds(client, token, db_path)
    r = client.get(f"/api/datasources/{ds_id}/tables", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["tables"] == []
