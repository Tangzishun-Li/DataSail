"""Run40-D 数据源方言扩展：SQL Server（mssql+pymssql）测试。

覆盖：
1) build_engine_from_record URL 构建：端口缺省 1433、charset=utf8、
   login_timeout 对齐 W1 护栏（options.connect_timeout 自定义值/缺省/脏值回退）、
   用户名/密码/库名特殊字符 quote_plus 转义（密码不回显明文）；
2) 引擎与 inspector 适配：mssql 方言正确加载，inspect 走通用路径；
3) API：db_type=mssql 创建 201 且原样回显，非法 db_type 422（create/patch 双路径）；
4) 表结构浏览：无真实库时 GET /api/datasources/{id}/tables 返回 400 可读错误而非 500；
5) 真实连接集成测试：无 MSSQL_TEST_DSN 环境变量时跳过（pytest.mark.skipif）。
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.datasource import DEFAULT_CONNECT_TIMEOUT, build_engine_from_record
from app.models import DataSource
from app.security import encrypt_secret

MSSQL_TEST_DSN = os.environ.get("MSSQL_TEST_DSN", "")

# ---------- 引擎 URL 组装 ----------


def _ds(db_type: str = "mssql", **kw) -> DataSource:
    base = dict(
        name="库", db_type=db_type, host="mssql.example.com", database="db",
        username="u", password_encrypted=None, options={},
    )
    base.update(kw)
    return DataSource(**base)


def _engine(ds) -> Engine:
    return build_engine_from_record(ds)


def test_mssql_url_default_port_1433():
    """端口缺省 1433；URL 形态 mssql+pymssql://user:pass@host:1433/db?charset=utf8&login_timeout=…"""
    url = str(_engine(_ds(port=0)).url)
    assert url.startswith("mssql+pymssql://")
    assert "mssql.example.com:1433/db" in url
    assert "charset=utf8" in url
    assert f"login_timeout={DEFAULT_CONNECT_TIMEOUT}" in url


def test_mssql_url_custom_port():
    url = str(_engine(_ds(port=14330)).url)
    assert "mssql.example.com:14330/db" in url


def test_mssql_url_custom_login_timeout():
    """options.connect_timeout=30 → login_timeout=30（pymssql 等价参数，覆盖登录阶段）。"""
    url = str(_engine(_ds(options={"connect_timeout": 30})).url)
    assert "login_timeout=30" in url


def test_mssql_url_default_login_timeout():
    url = str(_engine(_ds(options={})).url)
    assert f"login_timeout={DEFAULT_CONNECT_TIMEOUT}" in url


@pytest.mark.parametrize("dirty", ["abc", 0, -5, 3.5, True, None])
def test_mssql_url_dirty_connect_timeout_falls_back(dirty):
    """存量/直写库脏值防御性回退默认（与 mysql/pg 同语义）。"""
    url = str(_engine(_ds(options={"connect_timeout": dirty})).url)
    assert f"login_timeout={DEFAULT_CONNECT_TIMEOUT}" in url


def test_mssql_url_password_special_chars_escaped():
    """密码含 @ : / % 等特殊字符：quote_plus 编码后进 URL，明文不回显。"""
    pwd = "p@ss:w/rd%1"
    engine = _engine(_ds(password_encrypted=encrypt_secret(pwd)))
    assert "p%40ss%3Aw%2Frd%251" in engine.url.render_as_string(hide_password=False)
    assert "p@ss" not in str(engine.url)  # 默认渲染打码，不泄露明文


def test_mssql_url_username_database_escaped():
    """用户名含 @、库名含空格：均 quote_plus 编码（避免解析错位）。"""
    engine = _engine(_ds(username="u@ser", database="my db"))
    assert "u%40ser" in engine.url.render_as_string(hide_password=False)
    assert "my+db" in str(engine.url)
    assert engine.url.password == ""


def test_mssql_engine_dialect_and_inspector_path():
    """mssql 方言正确加载，reflection 能力挂载在方言上（inspector 只是通用包装）。

    注：SQLAlchemy 2.0 的 inspect(engine) 会立即建连，无真实库时走 API 层 400
    （见 test_tables_endpoint_mssql_400_not_500）；此处仅做方言注册级断言。
    """
    engine = _engine(_ds())
    assert engine.dialect.name == "mssql"
    # 通用路径依赖的方言侧能力：表名/列名 reflection 由 mssql 方言实现
    assert hasattr(engine.dialect, "get_table_names")
    assert hasattr(engine.dialect, "get_columns")


def test_mssql_url_unsupported_type_raises():
    with pytest.raises(ValueError):
        _engine(_ds(db_type="oracle"))


# ---------- API 校验 ----------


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


def test_create_mssql_201_and_echo(client):
    """db_type 枚举含 mssql：创建成功且原样回显。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={
            "name": "ERP库", "db_type": "mssql", "host": "10.0.0.8",
            "port": 1433, "database": "erp", "username": "sa", "password": "p@ss",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["db_type"] == "mssql"
    assert body["port"] == 1433


@pytest.mark.parametrize("bad", ["oracle", "MSSQL", "mssql ", "db2"])
def test_create_invalid_db_type_422(client, bad):
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "坏库", "db_type": bad, "host": "h", "database": "d"},
        headers=_auth(token),
    )
    assert r.status_code == 422, f"{bad!r} 应 422，实际 {r.status_code}: {r.text[:200]}"


def test_patch_db_type_mssql_200(client):
    token = _login(client)
    created = client.post(
        "/api/datasources",
        json={"name": "先建", "db_type": "mysql", "host": "h", "database": "d"},
        headers=_auth(token),
    ).json()
    r = client.patch(
        f"/api/datasources/{created['id']}",
        json={"db_type": "mssql", "port": 1433},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["db_type"] == "mssql"


def test_patch_invalid_db_type_422(client):
    token = _login(client)
    created = client.post(
        "/api/datasources",
        json={"name": "先建2", "db_type": "mysql", "host": "h", "database": "d"},
        headers=_auth(token),
    ).json()
    r = client.patch(
        f"/api/datasources/{created['id']}",
        json={"db_type": "oracle"},
        headers=_auth(token),
    )
    assert r.status_code == 422, f"应 422，实际 {r.status_code}: {r.text[:200]}"


def test_tables_endpoint_mssql_400_not_500(client):
    """表结构浏览通用路径对 mssql 的适配：无真实库时 400 可读错误（连接失败提示），非 500。"""
    token = _login(client)
    created = client.post(
        "/api/datasources",
        json={
            "name": "假MSSQL", "db_type": "mssql", "host": "127.0.0.1",
            "port": 1433, "database": "db", "username": "sa",
            "options": {"connect_timeout": 3},
        },
        headers=_auth(token),
    ).json()
    r = client.get(f"/api/datasources/{created['id']}/tables", headers=_auth(token))
    assert r.status_code == 400, f"应 400，实际 {r.status_code}: {r.text[:300]}"
    detail = r.json()["detail"]
    assert isinstance(detail, str) and detail, "应带可读错误信息"
    assert "500" not in str(r.status_code)


# ---------- 真实连接集成测试（无 MSSQL_TEST_DSN 时跳过） ----------


@pytest.mark.skipif(not MSSQL_TEST_DSN, reason="MSSQL_TEST_DSN 未设置，跳过真实连接集成测试")
def test_real_mssql_connection():
    """真实 SQL Server 连接（MSSQL_TEST_DSN 形如 mssql+pymssql://user:pass@host:1433/db）。

    URL 构建/配置校验已由单测覆盖；此用例仅在有真实库的环境（CI secret）验证端到端：
    引擎构建 → SELECT 1 → 表结构浏览。
    """
    from sqlalchemy.engine import make_url

    from app.datasource import list_table_structure, test_connection

    u = make_url(MSSQL_TEST_DSN)
    ds = _ds(
        host=u.host or "127.0.0.1",
        port=u.port or 1433,
        database=u.database or "master",
        username=u.username or "",
        password_encrypted=encrypt_secret(u.password or ""),
        options={"connect_timeout": 10},
    )
    ok, msg = test_connection(ds)
    assert ok, msg
    tables = list_table_structure(ds)
    assert isinstance(tables, list)
