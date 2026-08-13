"""Run52-A 执行计划 API 测试：POST /api/datasources/{id}/explain。

覆盖：sqlite EXPLAIN QUERY PLAN 返回 4 列且 detail 含表扫描信息 / EXPLAIN 前缀
可接受 / 首 token 非 SELECT 422 / 空 sql 422 / 未登录 401 / 越权 404 /
不存在数据源 404 / mssql 422 / limit 截断 / 语法错误 400 / WITH 合法。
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
        CREATE INDEX idx_customers_city ON customers(city);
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


def test_explain_sqlite_plan_contains_table_scan(client, external_db):
    """sqlite EXPLAIN QUERY PLAN：4 列 id/parent/notused/detail，detail 含表扫描信息。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.post(
        f"/api/datasources/{ds_id}/explain",
        json={"sql": "SELECT * FROM customers WHERE city = 'Beijing'"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["columns"] == ["id", "parent", "notused", "detail"]
    assert len(plan["rows"]) >= 1
    detail = "\n".join(str(row[3]) for row in plan["rows"])
    assert "customers" in detail
    # 无索引等值过滤走 SCAN，city 上有索引应出现 SEARCH（表名 + 扫描信息都在 detail）
    assert "SCAN customers" in detail or "SEARCH customers" in detail


def test_explain_accepts_explain_prefix(client, external_db):
    """用户直接贴 EXPLAIN 前缀也接受：剥离后仍按 SELECT 校验，输出不变。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    for sql in ("EXPLAIN SELECT * FROM customers", "explain query plan SELECT * FROM customers"):
        r = client.post(
            f"/api/datasources/{ds_id}/explain",
            json={"sql": sql},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        assert r.json()["columns"] == ["id", "parent", "notused", "detail"]


def test_explain_rejects_non_select_first_token(client, external_db):
    """首 token 非 SELECT 系（DELETE / INSERT）→ 422（复用 sqlguard）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    for sql in (
        "DELETE FROM customers WHERE id = 1",
        "INSERT INTO customers (name) VALUES ('x')",
        "DROP TABLE customers",
    ):
        r = client.post(
            f"/api/datasources/{ds_id}/explain",
            json={"sql": sql},
            headers=_auth(token),
        )
        assert r.status_code == 422, f"{sql}: {r.text}"


def test_explain_empty_sql_422(client, external_db):
    """空 sql / 纯空白 → 422（sqlguard「SQL 不能为空」）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    for sql in ("", "   "):
        r = client.post(
            f"/api/datasources/{ds_id}/explain",
            json={"sql": sql},
            headers=_auth(token),
        )
        assert r.status_code == 422, f"{sql!r}: {r.text}"
    # 缺 sql 字段 → pydantic 422
    r = client.post(f"/api/datasources/{ds_id}/explain", json={}, headers=_auth(token))
    assert r.status_code == 422


def test_explain_requires_auth(client, external_db):
    r = client.post("/api/datasources/1/explain", json={"sql": "SELECT 1"})
    assert r.status_code == 401


def test_explain_not_found(client, external_db):
    token = _login(client)
    r = client.post(
        "/api/datasources/999/explain", json={"sql": "SELECT 1"}, headers=_auth(token)
    )
    assert r.status_code == 404


def test_explain_owner_isolation(client, external_db):
    """普通用户只能 explain 自己的数据源（越权 404，与 /tables 同口径）。"""
    token = _login(client)  # admin
    admin_ds = _create_sqlite_ds(client, token, external_db, name="管理员的库")

    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pw123456"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    token2 = client.post(
        "/api/auth/login", json={"username": "alice", "password": "pw123456"}
    ).json()["access_token"]

    r = client.post(
        f"/api/datasources/{admin_ds}/explain",
        json={"sql": "SELECT 1"},
        headers=_auth(token2),
    )
    assert r.status_code == 404

    alice_ds = _create_sqlite_ds(client, token2, external_db, name="alice 的库")
    r = client.post(
        f"/api/datasources/{alice_ds}/explain",
        json={"sql": "SELECT 1"},
        headers=_auth(token2),
    )
    assert r.status_code == 200


def test_explain_mssql_unsupported(client, external_db):
    """mssql 无直接等价 → 422（不尝试连接）。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={
            "name": "mssql 示例",
            "db_type": "mssql",
            "host": "127.0.0.1",
            "port": 1433,
            "database": "x",
            "username": "sa",
            "password": "x",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["id"]

    r = client.post(
        f"/api/datasources/{ds_id}/explain",
        json={"sql": "SELECT 1"},
        headers=_auth(token),
    )
    assert r.status_code == 422
    assert "EXPLAIN" in r.json()["detail"]


def test_explain_limit_truncates_rows(client, external_db):
    """limit=1 → 只返回 1 行；limit 缺省用默认 200。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.post(
        f"/api/datasources/{ds_id}/explain",
        json={"sql": "SELECT * FROM customers", "limit": 1},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert len(r.json()["rows"]) == 1

    r = client.post(
        f"/api/datasources/{ds_id}/explain",
        json={"sql": "SELECT * FROM customers"},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert len(r.json()["rows"]) >= 1


def test_explain_syntax_error_400(client, external_db):
    """SQL 语法错误 → 400（错误原文可读，不 500）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.post(
        f"/api/datasources/{ds_id}/explain",
        json={"sql": "SELECT FROM customers"},
        headers=_auth(token),
    )
    assert r.status_code == 400
    assert "OperationalError" in r.json()["detail"]


def test_explain_with_cte_allowed(client, external_db):
    """WITH 开头（SELECT 系）合法：CTE 计划同样返回。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.post(
        f"/api/datasources/{ds_id}/explain",
        json={"sql": "WITH c AS (SELECT id FROM customers) SELECT * FROM c"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    detail = "\n".join(str(row[3]) for row in r.json()["rows"])
    assert "customers" in detail
