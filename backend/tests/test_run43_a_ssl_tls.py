"""Run43-A 数据源连接 SSL/TLS 选项测试。

覆盖：
1) build_engine_from_record：ssl_mode 缺省 none 时 URL 与现有完全一致（回归，无任何
   ssl/sslmode/encrypt 参数）；mysql/postgres/mssql 各模式的 URL 参数断言；sqlite 忽略；
   ssl_ca 路径 URL 编码；
2) API 校验：create/patch 的 options.ssl_mode 合法值（none/require/verify-ca）通过、
   非法值 422 早拦截；ssl_ca 非空字符串校验；保存后 options 原样落库（前端写的是同一字段）。

驱动语义实测（pymysql 2.2.8 / psycopg 3.3.4 / pymssql 2.3.13 / SQLAlchemy 2.0.51）：
- mysql+pymysql：SQLAlchemy 把 ssl_ca/ssl_check_hostname 转成 ssl dict 传 pymysql；
  verify-ca = CERT_REQUIRED + 自定义 CA（不校验主机名）；require = ssl_verify_cert=0 → CERT_NONE。
- postgresql+psycopg：sslmode=require / verify-ca（带 sslrootcert）。
- mssql+pymssql：encrypt=yes（FreeTDS 无自定义 CA 参数，verify-ca 与 require 同 URL）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.datasource import build_engine_from_record
from app.models import DataSource

SSL_CA = "/etc/ssl/mysql-ca.pem"
SSL_CA_ENC = "%2Fetc%2Fssl%2Fmysql-ca.pem"


def _ds(db_type: str, **kw) -> DataSource:
    base = dict(
        name="库", db_type=db_type, host="127.0.0.1", database="db",
        username="u", password_encrypted=None, options={},
    )
    base.update(kw)
    return DataSource(**base)


def _url(ds) -> str:
    """真实 URL（不掩码密码），供回归断言与现有拼装逐字符比对。"""
    return str(build_engine_from_record(ds).url.render_as_string(hide_password=False))


# ---------- 回归：缺省 none 时 URL 与现有完全一致 ----------

def test_regression_mysql_default_url_unchanged():
    assert _url(_ds("mysql")) == (
        "mysql+pymysql://u:@127.0.0.1:3306/db?charset=utf8mb4&connect_timeout=10"
    )


def test_regression_postgresql_default_url_unchanged():
    assert _url(_ds("postgresql")) == (
        "postgresql+psycopg://u:@127.0.0.1:5432/db?connect_timeout=10"
    )


def test_regression_mssql_default_url_unchanged():
    assert _url(_ds("mssql")) == (
        "mssql+pymssql://u:@127.0.0.1:1433/db?charset=utf8&login_timeout=10"
    )


def test_regression_explicit_none_mysql():
    """显式 ssl_mode=none 与缺省同效果（不追加任何 SSL 参数）。"""
    url = _url(_ds("mysql", options={"ssl_mode": "none", "ssl_ca": SSL_CA}))
    assert "ssl" not in url and "sslmode" not in url


# ---------- mysql ----------

def test_mysql_require():
    url = _url(_ds("mysql", options={"ssl_mode": "require"}))
    assert "ssl_verify_cert=0" in url
    assert "ssl_ca=" not in url


def test_mysql_verify_ca():
    url = _url(_ds("mysql", options={"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}))
    assert f"ssl_ca={SSL_CA_ENC}" in url
    assert "ssl_check_hostname=false" in url


def test_mysql_verify_ca_without_ca_path():
    """verify-ca 但没给 ssl_ca（直写库脏值兜底）：退化为 require（加密不校验），
    避免空 ssl_ca= 被 SQLAlchemy 丢弃造成 CERT_NONE 静默降级的同时仍误导用户。"""
    url = _url(_ds("mysql", options={"ssl_mode": "verify-ca"}))
    assert "ssl_verify_cert=0" in url
    assert "ssl_ca=" not in url


def test_mysql_ssl_ca_url_encoded():
    """ssl_ca 路径含空格/特殊字符时 URL 编码（不破坏 query 解析）。"""
    url = _url(_ds("mysql", options={"ssl_mode": "verify-ca", "ssl_ca": "/etc/ssl/my ca.pem"}))
    assert "ssl_ca=%2Fetc%2Fssl%2Fmy+ca.pem" in url


def test_mysql_require_coexists_with_connect_timeout():
    url = _url(_ds("mysql", options={"ssl_mode": "require", "connect_timeout": 30}))
    assert "connect_timeout=30" in url and "ssl_verify_cert=0" in url


# ---------- postgresql ----------

def test_postgresql_require():
    url = _url(_ds("postgresql", options={"ssl_mode": "require"}))
    assert "sslmode=require" in url


def test_postgresql_verify_ca():
    url = _url(_ds("postgresql", options={"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}))
    assert "sslmode=verify-ca" in url
    assert f"sslrootcert={SSL_CA_ENC}" in url


# ---------- mssql ----------

def test_mssql_require_encrypt_yes():
    url = _url(_ds("mssql", options={"ssl_mode": "require"}))
    assert "encrypt=yes" in url


def test_mssql_verify_ca_encrypt_yes():
    """pymssql/FreeTDS 无自定义 CA 参数：verify-ca 与 require 同为 encrypt=yes。"""
    url = _url(_ds("mssql", options={"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}))
    assert "encrypt=yes" in url


# ---------- sqlite 忽略 ----------

def test_sqlite_ignores_ssl_options(tmp_path):
    path = tmp_path / "x.db"
    url = _url(_ds("sqlite", options={"path": str(path), "ssl_mode": "verify-ca", "ssl_ca": SSL_CA}))
    assert url == f"sqlite:///{path}"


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


def _create(client, token, **options):
    body = {"name": "SSL库", "db_type": "mysql", "host": "127.0.0.1", "database": "db", "options": options}
    return client.post("/api/datasources", json=body, headers=_auth(token))


@pytest.mark.parametrize("valid", [{"ssl_mode": "none"}, {"ssl_mode": "require"}, {"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}])
def test_create_accepts_valid_ssl_options(client, valid):
    token = _login(client)
    r = _create(client, token, **valid)
    assert r.status_code == 201, r.text
    for k, v in valid.items():
        assert r.json()["options"][k] == v


@pytest.mark.parametrize("invalid", [
    {"ssl_mode": "ssl"}, {"ssl_mode": "verify-full"}, {"ssl_mode": ""}, {"ssl_mode": 1}, {"ssl_mode": True},
])
def test_create_rejects_invalid_ssl_mode(client, invalid):
    token = _login(client)
    r = _create(client, token, **invalid)
    assert r.status_code == 422, f"{invalid!r} 应 422，实际 {r.status_code}: {r.text[:200]}"
    assert "ssl_mode" in r.text


@pytest.mark.parametrize("bad_ca", [{"ssl_ca": ""}, {"ssl_ca": "   "}, {"ssl_ca": 42}])
def test_create_rejects_invalid_ssl_ca(client, bad_ca):
    token = _login(client)
    r = _create(client, token, **bad_ca)
    assert r.status_code == 422, f"{bad_ca!r} 应 422，实际 {r.status_code}: {r.text[:200]}"
    assert "ssl_ca" in r.text


def test_create_verify_ca_without_ssl_ca_rejected(client):
    """verify-ca 必须带非空 ssl_ca：空 CA 会让 mysql 静默退化为不校验（安全降级），422 早拦截。"""
    token = _login(client)
    r = _create(client, token, ssl_mode="verify-ca")
    assert r.status_code == 422, f"应 422，实际 {r.status_code}: {r.text[:200]}"
    assert "ssl_ca" in r.text


def test_create_ssl_ca_without_mode_is_stored(client):
    """ssl_ca 不与 verify-ca 强绑定：仅 verify-ca 时生效，其余模式存了也不炸。"""
    token = _login(client)
    r = _create(client, token, ssl_ca=SSL_CA)
    assert r.status_code == 201, r.text
    assert r.json()["options"]["ssl_ca"] == SSL_CA


def test_patch_ssl_mode_and_ca(client):
    token = _login(client)
    ds_id = _create(client, token).json()["id"]
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["options"] == {"ssl_mode": "verify-ca", "ssl_ca": SSL_CA}


def test_patch_invalid_ssl_mode(client):
    token = _login(client)
    ds_id = _create(client, token).json()["id"]
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"ssl_mode": "tls"}},
        headers=_auth(token),
    )
    assert r.status_code == 422, f"应 422，实际 {r.status_code}: {r.text[:200]}"


def test_ssl_and_connect_timeout_coexist(client):
    """Run39-E 连接超时与 Run43-A SSL 同写一个 options：互不干扰。"""
    token = _login(client)
    r = _create(client, token, ssl_mode="require", connect_timeout=60)
    assert r.status_code == 201, r.text
    assert r.json()["options"]["ssl_mode"] == "require"
    assert r.json()["options"]["connect_timeout"] == 60


def test_sqlite_create_accepts_ssl_options(client):
    """sqlite 类型数据源也允许保存 SSL 选项（引擎侧忽略），列表透传不回丢。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "本地库", "db_type": "sqlite", "options": {"path": "/tmp/a.db", "ssl_mode": "require"}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["options"]["ssl_mode"] == "require"
