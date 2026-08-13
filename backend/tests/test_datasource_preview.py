"""Run52-B 表数据预览 API 测试：GET /api/datasources/{id}/tables/{table}/preview。

覆盖：预览行数/列头/总行数、列类型（datetime/blob 转字符串）、limit 默认与
上限 422、表名不在白名单 422、越权/不存在数据源 404、白名单命中但表已不存在
404（竞态）、mssql TOP 方言分支 mock、未登录 401、空表空行。
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    """数据源样例库：常规表 + 特殊表名（含空格）+ 空表 + 类型多样的表。"""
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
        CREATE TABLE empty_tbl (id INTEGER PRIMARY KEY, label TEXT);
        CREATE TABLE typed (
            id INTEGER PRIMARY KEY,
            ts DATETIME,
            blob_col BLOB,
            ratio REAL
        );
        INSERT INTO typed VALUES (1, '2024-06-01 10:20:30', x'00ff10', 1.5);
        INSERT INTO typed VALUES (2, '2024-06-02 11:22:33', x'616263', 2.25);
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


def test_preview_rows_columns_total(client, external_db):
    """默认 limit 50：返回列头（name/type）+ 前 50 行 + 总行数（复用 /tables COUNT 口径）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables/customers/preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["name"] for c in body["columns"]] == ["id", "name", "amount", "city"]
    assert body["columns"][1]["type"] == "TEXT"
    assert body["total"] == 3
    assert body["rows"] == [[1, "Alice", 1200.0, "Beijing"], [2, "Bob", 300.0, "Shanghai"], [3, "Carol", 880.0, "Beijing"]]

    # 特殊表名（含空格）也能预览：引号转义生效
    r2 = client.get(f"/api/datasources/{ds_id}/tables/order%20detail/preview", headers=_auth(token))
    assert r2.status_code == 200, r2.text
    assert r2.json()["rows"] == [[1, "x"]]


def test_preview_custom_limit(client, external_db):
    """limit 参数生效：取前 N 行（N < 总行数）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables/customers/preview?limit=2", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["rows"]) == 2
    assert body["rows"][0][1] == "Alice"
    assert body["total"] == 3  # total 始终是表总行数，不受 limit 影响


@pytest.mark.parametrize("bad", [0, -1, 501, 1000])
def test_preview_limit_out_of_range_422(client, external_db, bad):
    """limit 超范围（<1 或 >500）→ 422（Run53-D 上限 200 → 500）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables/customers/preview?limit={bad}", headers=_auth(token))
    assert r.status_code == 422, f"limit={bad} 应 422，实际 {r.status_code}: {r.text[:200]}"


def test_preview_column_types_serialized(client, external_db):
    """datetime/blob 等不可 JSON 序列化值转字符串（bytes 按 UTF-8 解码）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables/typed/preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["name"] for c in body["columns"]] == ["id", "ts", "blob_col", "ratio"]
    row1 = body["rows"][0]
    assert row1[1] == "2024-06-01 10:20:30"  # datetime 列 → 字符串
    # blob：合法 UTF-8 解码为原字符串；非法字节序列兜底 str()（JSON 安全，引擎缓存层同款）
    assert row1[2] == "b'\\x00\\xff\\x10'"
    assert row1[3] == 1.5  # 数值原样保留
    assert body["rows"][1][2] == "abc"


def test_preview_empty_table(client, external_db):
    """空表：rows 为空数组、total=0（空态由前端渲染「表为空」）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables/empty_tbl/preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows"] == []
    assert body["total"] == 0
    assert [c["name"] for c in body["columns"]] == ["id", "label"]


def test_preview_table_not_in_whitelist_422(client, external_db):
    """表名不在白名单（list_table_structure 未返回）→ 422，防注入。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = client.get(f"/api/datasources/{ds_id}/tables/users/preview", headers=_auth(token))
    assert r.status_code == 422, f"应 422，实际 {r.status_code}: {r.text[:300]}"
    assert "users" in r.json()["detail"]

    # 注入形态表名同样被白名单拦截（不是 SQL 报错而是 422）
    r2 = client.get(f"/api/datasources/{ds_id}/tables/customers%3B%20DROP%20TABLE%20customers/preview", headers=_auth(token))
    assert r2.status_code == 422, f"注入形态应 422，实际 {r2.status_code}: {r2.text[:200]}"


def test_preview_missing_table_404(client, external_db, monkeypatch):
    """白名单命中但查询时表已不存在（并发删除竞态）→ 404。"""
    from app import datasource as ds_mod

    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    # 模拟表结构快照里还有 ghost 表，但真实库中已被删掉
    monkeypatch.setattr(
        ds_mod,
        "list_table_structure",
        lambda ds: [{"name": "ghost", "row_count": 0, "columns": [{"name": "id", "type": "INTEGER"}]}],
    )
    r = client.get(f"/api/datasources/{ds_id}/tables/ghost/preview", headers=_auth(token))
    assert r.status_code == 404, f"应 404，实际 {r.status_code}: {r.text[:300]}"
    assert "ghost" in r.json()["detail"]


def test_preview_owner_isolation_404(client, external_db):
    """越权：普通用户预览他人数据源的表 → 404（与 /tables 同款归属校验）。"""
    token = _login(client)  # admin
    admin_ds = _create_sqlite_ds(client, token, external_db, name="管理员的库")

    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pw123456"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    token2 = client.post("/api/auth/login", json={"username": "alice", "password": "pw123456"}).json()["access_token"]

    r = client.get(f"/api/datasources/{admin_ds}/tables/customers/preview", headers=_auth(token2))
    assert r.status_code == 404

    # alice 自己的数据源可以预览
    alice_ds = _create_sqlite_ds(client, token2, external_db, name="alice 的库")
    r2 = client.get(f"/api/datasources/{alice_ds}/tables/customers/preview", headers=_auth(token2))
    assert r2.status_code == 200, r2.text
    assert len(r2.json()["rows"]) == 3


def test_preview_ds_not_found_404(client, external_db):
    token = _login(client)
    r = client.get("/api/datasources/999/tables/customers/preview", headers=_auth(token))
    assert r.status_code == 404


def test_preview_requires_auth(client, external_db):
    r = client.get("/api/datasources/1/tables/customers/preview")
    assert r.status_code == 401


def test_preview_mssql_top_branch(monkeypatch):
    """mssql 方言分支：SELECT TOP n 而非 LIMIT n（mock 引擎记录 SQL）。"""
    from app import datasource as ds_mod

    executed: list[str] = []

    class FakeResult:
        def fetchall(self):
            return []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt, params=None):
            executed.append(str(stmt))
            return FakeResult()

    class FakeEngine:
        dialect = SimpleNamespace(
            name="mssql",
            identifier_preparer=SimpleNamespace(quote=lambda s: f'"{s}"'),
        )

        def connect(self):
            return FakeConn()

    monkeypatch.setattr(ds_mod, "build_engine_from_record", lambda ds: FakeEngine())
    monkeypatch.setattr(
        ds_mod,
        "list_table_structure",
        lambda ds: [{"name": "orders", "row_count": 3, "columns": [{"name": "id", "type": "INT"}]}],
    )

    result = ds_mod.preview_table_rows(None, "orders", 7)
    assert executed == ['SELECT TOP 7 * FROM "orders"']
    assert result["total"] == 3
    assert result["columns"] == [{"name": "id", "type": "INT"}]

    # 非 mssql（sqlite 方言）走 LIMIT 分支
    executed.clear()
    monkeypatch.setattr(
        FakeEngine, "dialect", SimpleNamespace(name="sqlite", identifier_preparer=SimpleNamespace(quote=lambda s: f'"{s}"'))
    )
    result = ds_mod.preview_table_rows(None, "orders", 7)
    assert executed == ['SELECT * FROM "orders" LIMIT 7']
