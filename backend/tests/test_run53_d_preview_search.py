"""Run53-D 表数据预览搜索过滤测试：GET /api/datasources/{id}/tables/{table}/preview?keyword=…

覆盖：keyword 命中行过滤正确（含跨列匹配）+ 过滤后 total；%/_ 与反斜杠通配符
转义按字面量（防通配符注入）；大小写不敏感；空串/纯空白=不过滤；keyword 超长 422；
limit 501 422（上限 200→500）；无命中空 rows + total 0；mssql LIKE/TOP 与
postgresql ILIKE 方言分支 mock（参数化绑定断言）；越权 404；未登录 401；
纯 SELECT 不落运行历史（FlowRun 行数 + stats.overview summary.runs 均不增）。
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    """数据源样例库：常规表 + 含通配符字符（%/_)与反斜杠的行 + 空表。"""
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
        INSERT INTO customers VALUES (4, 'alice2', 50.0, 'Guangzhou');
        CREATE TABLE wc (
            id INTEGER PRIMARY KEY,
            code TEXT,
            note TEXT
        );
        INSERT INTO wc VALUES (1, '100%', 'alpha');
        INSERT INTO wc VALUES (2, '50%_off', 'beta');
        INSERT INTO wc VALUES (3, 'x\\y', 'gamma');
        INSERT INTO wc VALUES (4, 'plain', '100%');
        INSERT INTO wc VALUES (5, 'Aoff', 'delta');
        CREATE TABLE empty_tbl (id INTEGER PRIMARY KEY, label TEXT);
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


def _create_sqlite_ds(client, token, path, name="搜索过滤示例库"):
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": str(path)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _preview(client, token, ds_id, table, **params):
    return client.get(
        f"/api/datasources/{ds_id}/tables/{table}/preview",
        params=params,
        headers=_auth(token),
    )


def test_keyword_filters_rows_and_total(client, external_db):
    """keyword 命中行过滤正确：仅返回匹配行，total 为过滤后行数（与过滤语义一致）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "customers", keyword="ali")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [row[1] for row in body["rows"]] == ["Alice", "alice2"]  # 大小写不敏感 + 跨列 name 命中
    assert body["total"] == 2
    assert [c["name"] for c in body["columns"]] == ["id", "name", "amount", "city"]  # 列头不变

    # 跨列匹配：city 列命中
    r2 = _preview(client, token, ds_id, "customers", keyword="beijing")
    assert r2.status_code == 200
    assert [row[1] for row in r2.json()["rows"]] == ["Alice", "Carol"]
    assert r2.json()["total"] == 2

    # 数值列命中（amount 1200 含 "200"）
    r3 = _preview(client, token, ds_id, "customers", keyword="200")
    assert r3.status_code == 200
    assert [row[1] for row in r3.json()["rows"]] == ["Alice"]
    assert r3.json()["total"] == 1


def test_keyword_case_insensitive(client, external_db):
    """sqlite LIKE 对 ASCII 大小写不敏感（等效 ILIKE 语义）：ALICE 命中 Alice/alice2。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "customers", keyword="ALICE")
    assert r.status_code == 200, r.text
    names = [row[1] for row in r.json()["rows"]]
    assert names == ["Alice", "alice2"]
    assert r.json()["total"] == 2


def test_keyword_percent_escaped(client, external_db):
    """% 转义生效：搜「100%」只命中字面含 100% 的行；搜「1%0」不因 % 当通配符而误命中。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "wc", keyword="100%")
    assert r.status_code == 200, r.text
    assert [row[0] for row in r.json()["rows"]] == [1, 4]
    assert r.json()["total"] == 2

    # 若 % 未转义，「1%0」会匹配「100%」（1 + 任意串 + 0）；转义后应零命中
    r2 = _preview(client, token, ds_id, "wc", keyword="1%0")
    assert r2.status_code == 200
    assert r2.json()["rows"] == []
    assert r2.json()["total"] == 0


def test_keyword_underscore_escaped(client, external_db):
    """_ 转义生效：搜「_off」只命中字面含 _off 的行；若未转义会连 'Aoff' 一起命中。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "wc", keyword="_off")
    assert r.status_code == 200, r.text
    assert [row[0] for row in r.json()["rows"]] == [2]  # 仅 '50%_off'（字面 _off），不含 'Aoff'
    assert r.json()["total"] == 1


def test_keyword_backslash_escaped(client, external_db):
    """反斜杠转义生效：搜「x\\y」只命中字面含 x\\y 的行（未转义时 \\y 会被 ESCAPE 吞成 y）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "wc", keyword="x\\y")
    assert r.status_code == 200, r.text
    assert [row[0] for row in r.json()["rows"]] == [3]
    assert r.json()["total"] == 1


@pytest.mark.parametrize("kw", ["", "   "])
def test_keyword_empty_or_whitespace_no_filter(client, external_db, kw):
    """空串 / 纯空白 keyword = 不过滤（与缺省行为一致）：全量行 + 全量 total。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "customers", keyword=kw)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["rows"]) == 4
    assert body["total"] == 4


def test_keyword_too_long_422(client, external_db):
    """keyword 超 200 字符 → 422（max_length 校验）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "customers", keyword="x" * 201)
    assert r.status_code == 422, f"应 422，实际 {r.status_code}: {r.text[:200]}"


def test_keyword_limit_501_422(client, external_db):
    """limit 上限调整后：501 超上限（>500）→ 422；500 恰好合法。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "customers", limit=501)
    assert r.status_code == 422, f"limit=501 应 422，实际 {r.status_code}: {r.text[:200]}"

    r2 = _preview(client, token, ds_id, "customers", limit=500)
    assert r2.status_code == 200, r2.text
    assert len(r2.json()["rows"]) == 4


def test_keyword_no_match_empty_rows_total0(client, external_db):
    """无命中：rows 空数组 + total 0（前端据此渲染「没有匹配的数据」空态）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    r = _preview(client, token, ds_id, "customers", keyword="zzz不存在")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows"] == []
    assert body["total"] == 0
    assert [c["name"] for c in body["columns"]] == ["id", "name", "amount", "city"]  # 列头仍返回


def test_preview_does_not_write_run_history(client, external_db):
    """纯 SELECT 不落运行历史：预览（含 keyword 过滤）前后 FlowRun 行数与 stats.overview 均不增。"""
    from app import db as db_module
    from app.models import FlowRun

    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, external_db)

    # 造一条运行历史基线（保证断言不是「本来就没数据」的假绿）
    with db_module.SessionLocal() as db:
        db.add(FlowRun(flow_id=None, version="v1", source="open", status="ok"))
        db.commit()
        before = db.query(FlowRun).count()
    assert before == 1

    st = client.get("/api/stats/overview?days=7", headers=_auth(token))
    assert st.status_code == 200, st.text
    runs_before = st.json()["summary"]["runs"]

    r1 = _preview(client, token, ds_id, "customers", keyword="ali")
    r2 = _preview(client, token, ds_id, "customers")
    r3 = _preview(client, token, ds_id, "wc", keyword="100%")
    assert r1.status_code == r2.status_code == r3.status_code == 200

    with db_module.SessionLocal() as db:
        after = db.query(FlowRun).count()
    assert after == before  # 预览不新增运行历史

    st2 = client.get("/api/stats/overview?days=7", headers=_auth(token))
    assert st2.json()["summary"]["runs"] == runs_before  # stats 口径亦不增


def test_preview_keyword_owner_isolation_404(client, external_db):
    """越权：普通用户带 keyword 预览他人数据源的表 → 404（归属校验与无 keyword 一致）。"""
    token = _login(client)  # admin
    admin_ds = _create_sqlite_ds(client, token, external_db, name="管理员的库")

    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pw123456"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    token2 = client.post("/api/auth/login", json={"username": "alice", "password": "pw123456"}).json()["access_token"]

    r = _preview(client, token2, admin_ds, "customers", keyword="ali")
    assert r.status_code == 404

    # alice 自己的数据源可正常过滤
    alice_ds = _create_sqlite_ds(client, token2, external_db, name="alice 的库")
    r2 = _preview(client, token2, alice_ds, "customers", keyword="ali")
    assert r2.status_code == 200, r2.text
    assert r2.json()["total"] == 2


def test_preview_keyword_requires_auth(client, external_db):
    """未登录带 keyword 预览 → 401。"""
    r = client.get("/api/datasources/1/tables/customers/preview", params={"keyword": "ali"})
    assert r.status_code == 401


def test_preview_keyword_mssql_like_top_branch(monkeypatch):
    """mssql 方言：SELECT TOP n + LIKE（非 ILIKE）+ ESCAPE；keyword 参数化绑定、total 用 COUNT 同 WHERE。"""
    from app import datasource as ds_mod

    executed: list[tuple[str, dict]] = []

    class FakeResult:
        def fetchall(self):
            return [("r1",)]

        def scalar_one(self):
            return 2

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt, params=None):
            executed.append((str(stmt), dict(params or {})))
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
        lambda ds: [{"name": "orders", "row_count": 3, "columns": [{"name": "id", "type": "INT"}, {"name": "note", "type": "TEXT"}]}],
    )

    result = ds_mod.preview_table_rows(None, "orders", 7, keyword="abc")
    select_sql, count_sql = executed[0][0], executed[1][0]
    assert select_sql == 'SELECT TOP 7 * FROM "orders" WHERE "id" LIKE :kw ESCAPE \'\\\' OR "note" LIKE :kw ESCAPE \'\\\''
    assert count_sql == 'SELECT COUNT(*) FROM "orders" WHERE "id" LIKE :kw ESCAPE \'\\\' OR "note" LIKE :kw ESCAPE \'\\\''
    # 参数化绑定：keyword 只出现在绑定参数里，绝不字符串拼接进 SQL
    assert all(params == {"kw": "%abc%"} for _, params in executed)
    assert result["rows"] == [["r1"]]
    assert result["total"] == 2  # 过滤后 COUNT 口径


def test_preview_keyword_postgresql_ilike_branch(monkeypatch):
    """postgresql 方言：ILIKE（大小写不敏感）+ ESCAPE + 参数化绑定。"""
    from app import datasource as ds_mod

    executed: list[tuple[str, dict]] = []

    class FakeResult:
        def fetchall(self):
            return []

        def scalar_one(self):
            return 1

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt, params=None):
            executed.append((str(stmt), dict(params or {})))
            return FakeResult()

    class FakeEngine:
        dialect = SimpleNamespace(
            name="postgresql",
            identifier_preparer=SimpleNamespace(quote=lambda s: f'"{s}"'),
        )

        def connect(self):
            return FakeConn()

    monkeypatch.setattr(ds_mod, "build_engine_from_record", lambda ds: FakeEngine())
    monkeypatch.setattr(
        ds_mod,
        "list_table_structure",
        lambda ds: [{"name": "orders", "row_count": 3, "columns": [{"name": "note", "type": "TEXT"}]}],
    )

    ds_mod.preview_table_rows(None, "orders", 5, keyword="abc")
    assert executed[0][0] == 'SELECT * FROM "orders" WHERE "note" ILIKE :kw ESCAPE \'\\\' LIMIT 5'
    assert executed[1][0] == 'SELECT COUNT(*) FROM "orders" WHERE "note" ILIKE :kw ESCAPE \'\\\''
    assert all(params == {"kw": "%abc%"} for _, params in executed)


def test_preview_keyword_mysql_like_escape_literal(monkeypatch):
    """mysql 方言：LIKE + ESCAPE '\\\\'（MySQL 字符串字面量需双反斜杠）+ LIMIT。"""
    from app import datasource as ds_mod

    executed: list[tuple[str, dict]] = []

    class FakeResult:
        def fetchall(self):
            return []

        def scalar_one(self):
            return 0

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt, params=None):
            executed.append((str(stmt), dict(params or {})))
            return FakeResult()

    class FakeEngine:
        dialect = SimpleNamespace(
            name="mysql",
            identifier_preparer=SimpleNamespace(quote=lambda s: f"`{s}`"),
        )

        def connect(self):
            return FakeConn()

    monkeypatch.setattr(ds_mod, "build_engine_from_record", lambda ds: FakeEngine())
    monkeypatch.setattr(
        ds_mod,
        "list_table_structure",
        lambda ds: [{"name": "orders", "row_count": 3, "columns": [{"name": "note", "type": "TEXT"}]}],
    )

    ds_mod.preview_table_rows(None, "orders", 5, keyword="100%")
    # mysql 文本转义：'\\' 在 SQL 文本中表示单个反斜杠；kw 中 % 转义为 \%
    assert executed[0][0] == "SELECT * FROM `orders` WHERE `note` LIKE :kw ESCAPE '\\\\' LIMIT 5"
    assert executed[1][0] == "SELECT COUNT(*) FROM `orders` WHERE `note` LIKE :kw ESCAPE '\\\\'"
    assert executed[0][1] == {"kw": "%100\\%%"}
