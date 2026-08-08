"""A7 代码质量审计——安全/健壮性/边界回归用例。

覆盖本轮修复：
1. SQL 只读守卫：SELECT ... INTO <table>（MySQL 建表写操作）必须拦截，
   且不误伤字符串字面量 / 注释 / 别名里的 into。
2. 数据源连接串：用户名/密码/库名含特殊字符（@ : / %）时 URL 编码，
   不再解析错位、不再把密码片段带进异常信息。
3. 数据源引用缺失：safe_connection_provider 给出友好报错（开放端口 400），
   而不是 KeyError 裸崩。
4. 越权：账号被禁用后其 API Key 立即失效（开放端口 403）。
5. CORS：通配来源不允许携带凭据；显式来源列表才允许。
6. JWT：默认密钥 >= 32 字节（RFC 7518 最低要求）；过期时间走配置项。
7. 边界：空流程名回退「未命名流程」。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.engine.sqlguard import validate_readonly_sql
from app.routers import deps
from app.security import create_access_token, decode_token


@pytest.fixture()
def external_db(tmp_path):
    """小型 SQLite 外部库，模拟用户要连的业务库。"""
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a'), (2, 'b');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _make_flow_dsl(datasource_id: int = 1) -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查",
                "config": {"datasource_id": datasource_id, "sql": "SELECT 1 AS x", "params": {}},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_ds(client, token: str, name: str = "库", path: str = "/tmp/x.db") -> int:
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": path}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_flow(client, token: str, name: str = "流程", datasource_id: int = 1) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": _make_flow_dsl(datasource_id)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------- 1) SQL 守卫：SELECT INTO 建表写操作 ----------

def test_sqlguard_blocks_select_into_table():
    """MySQL SELECT ... INTO <table> 会建表/写数据，必须拦截。"""
    for sql in (
        "SELECT * INTO backup_orders FROM orders",
        "WITH x AS (SELECT 1) SELECT * INTO t FROM x",
        "SELECT id, name INTO new_tbl FROM t WHERE 1=1",
    ):
        with pytest.raises(Exception, match="写操作关键字"):
            validate_readonly_sql(sql)


def test_sqlguard_does_not_block_into_in_literals_comments_aliases():
    """字符串字面量 / 注释 / 列别名里的 into 不是关键字，不应误伤。"""
    for sql in (
        "SELECT 'into' AS x",
        "-- convert into x\nSELECT 1",
        "SELECT 1 AS into_col",
        "SELECT * FROM t WHERE name = 'into the wild'",
    ):
        validate_readonly_sql(sql)  # 不抛异常即通过


# ---------- 2) 数据源连接串 URL 编码 ----------

def test_datasource_url_encodes_special_chars(monkeypatch):
    """密码/用户名/库名含 @ : / % 时必须 URL 编码，不能解析错位或把密码带进异常。"""
    from cryptography.fernet import Fernet

    from app.config import get_fernet_key
    from app.datasource import build_engine_from_record

    class DS:
        db_type = "mysql"
        host = "db.example.com"
        port = 3306
        username = "u@ser"
        database = "my/db"
        options = {}

    ds = DS()
    ds.password_encrypted = Fernet(get_fernet_key()).encrypt(b"p@ss:wo/rd%").decode()

    engine = build_engine_from_record(ds)  # 以前这里直接 ValueError
    rendered = engine.url.render_as_string(hide_password=False)
    assert "u%40ser" in rendered, "用户名未 URL 编码"
    assert "p%40ss%3Awo%2Frd%25" in rendered, "密码未 URL 编码"
    assert "my%2Fdb" in rendered, "库名未 URL 编码"


# ---------- 3) 数据源引用缺失：友好报错 ----------

def test_safe_connection_provider_friendly_error():
    from app.datasource import safe_connection_provider

    provider = safe_connection_provider({1: object()})
    with pytest.raises(RuntimeError, match="数据源 #99 不存在或无权访问"):
        provider(99)


def test_open_api_missing_datasource_friendly_error(client, external_db):
    """发布后的流程引用了已删除的数据源：开放端口应 400 友好报错，而非 500。"""
    token = _admin_token(client)
    headers = _auth(token)
    _make_ds(client, token, path=str(external_db))  # ds id=1 存在
    flow_id = _make_flow(client, token, datasource_id=999)  # 引用不存在的 ds
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)

    r = client.post(
        "/api/apikeys",
        json={"name": "k", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 400, r.text
    assert "数据源 #999 不存在或无权访问" in r.json()["detail"]


# ---------- 4) 越权：禁用用户的 API Key 立即失效 ----------

def test_disabled_user_api_key_rejected(client, external_db):
    """用户被禁用后，其 API Key 不能再调开放端口。"""
    admin = _admin_token(client)
    # 管理员建普通用户
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    alice_id = r.json()["id"]
    alice = _login(client, "alice", "pass123456")

    # alice 建数据源 + 流程 + 发布 + 建 Key
    _make_ds(client, alice, path=str(external_db))
    flow_id = _make_flow(client, alice)
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(alice))
    r = client.post(
        "/api/apikeys",
        json={"name": "alice-key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=_auth(alice),
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    # 禁用前：可用
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=h)
    assert r.status_code == 200, r.text

    # 管理员禁用 alice
    r = client.patch(f"/api/users/{alice_id}", json={"is_active": False}, headers=_auth(admin))
    assert r.status_code == 200, r.text

    # 禁用后：Key 必须失效（越权通道关闭）
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=h)
    assert r.status_code == 403, r.text


# ---------- 5) CORS：通配来源不允许凭据 ----------

def test_cors_config_logic(monkeypatch):
    from app.config import settings
    from app.main import _cors_config

    monkeypatch.setattr(settings, "cors_origins", "")
    assert _cors_config() == (["*"], False)

    monkeypatch.setattr(settings, "cors_origins", "*")
    assert _cors_config() == (["*"], False)

    monkeypatch.setattr(settings, "cors_origins", "https://a.example, https://b.example")
    origins, creds = _cors_config()
    assert origins == ["https://a.example", "https://b.example"]
    assert creds is True


# ---------- 6) JWT：默认密钥长度 + 过期时间配置 ----------

def test_jwt_default_secret_meets_rfc7518_minimum():
    """HS256 密钥必须 >= 32 字节（RFC 7518 §3.2），默认值也要达标。"""
    from app.config import Settings

    default_secret = Settings.model_fields["jwt_secret"].default
    assert len(default_secret.encode()) >= 32


def test_jwt_expiry_honors_setting(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "jwt_expire_minutes", 1)
    token = create_access_token(1, "u")
    payload = decode_token(token)
    assert payload is not None
    exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
    delta = exp - datetime.now(timezone.utc)
    assert timedelta(seconds=30) < delta <= timedelta(minutes=2)


# ---------- 7) 边界：空流程名回退 ----------

def test_create_flow_empty_name_fallback(client):
    token = _admin_token(client)
    r = client.post(
        "/api/flows",
        json={"name": "   ", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "未命名流程"


# ---------- 8) 数据源密码不回显 ----------

def test_datasource_out_never_exposes_password(client):
    """创建数据源后返回的 payload 不能包含密码字段/密文。"""
    from cryptography.fernet import Fernet

    from app.config import get_fernet_key

    token = _admin_token(client)
    payload = {
        "name": "库",
        "db_type": "sqlite",
        "options": {"path": "/tmp/x.db"},
        "password": "top-secret-123",
    }
    r = client.post("/api/datasources", json=payload, headers=_auth(token))
    assert r.status_code == 201, r.text
    body = r.json()
    assert "password" not in body
    assert "password_encrypted" not in body
    assert "top-secret-123" not in repr(body)
    # 库里存的必须是密文而非明文
    from app.models import DataSource

    from app.db import SessionLocal

    with SessionLocal() as db:
        ds = db.get(DataSource, body["id"])
        assert ds.password_encrypted and ds.password_encrypted != "top-secret-123"
        assert Fernet(get_fernet_key()).decrypt(ds.password_encrypted.encode()).decode() == "top-secret-123"
