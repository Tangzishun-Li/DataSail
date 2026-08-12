"""D1 OpenAPI 文档生成 + 登录态直调开放端口：单元/集成测试。

覆盖：
- openapi.json 结构与内容（参数 schema 来自 start 节点、示例值来自默认值、响应 schema 来自 output 字段）
- 鉴权三态：API Key / 登录态 JWT / 无凭证 401
- 作用域 Key 越权 403、登录态跨用户越权 404
- 无参数流程：openapi.json 无请求体参数、直接调用成功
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
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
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


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow_dsl() -> dict:
    """带 start 节点（string 必填 + integer 默认值 + boolean 默认值）的流程。"""
    return {
        "nodes": [
            {
                "id": "n0",
                "type": "start",
                "label": "开始",
                "config": {
                    "params": [
                        {"name": "city", "type": "string", "required": True, "description": "城市"},
                        {"name": "min_amount", "type": "integer", "required": False, "default": 100, "description": "最小金额"},
                        {"name": "only_top", "type": "boolean", "required": False, "default": False, "description": "只看头部"},
                    ]
                },
            },
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}",
                    "params": {"city": "input.city", "min_amount": "input.min_amount"},
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]},
            },
        ],
        "edges": [
            {"id": "e1", "source": "n0", "target": "n1"},
            {"id": "e2", "source": "n1", "target": "n2"},
        ],
    }


def _make_no_param_dsl() -> dict:
    """无 start 节点的流程：常量 → 输出，验证「无参数流程也能调」。"""
    return {
        "nodes": [
            {
                "id": "c1",
                "type": "constant",
                "label": "常量",
                "config": {
                    "fields": ["name", "value"],
                    "rows": [{"name": "alpha", "value": 1}, {"name": "beta", "value": 2}],
                },
            },
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "o1"}],
    }


def _setup(client, external_db, dsl=None) -> tuple[str, int, str]:
    """登录 + 数据源 + 流程 + 发布 v1 + 创建 Key。返回 (raw_key, flow_id, token)。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": dsl or _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    return r.json()["key"], flow_id, token


def _create_user(client, admin_token: str, username: str, password: str) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code in (200, 201), r.text
    return _login(client, username, password)


# ---------- openapi.json 文档 ----------

def test_openapi_doc_structure(client, external_db):
    """结构完整性：路径/双 operation/请求 schema/响应 schema/安全方案。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}
    r = client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=h)
    assert r.status_code == 200, r.text
    doc = r.json()

    assert doc["openapi"].startswith("3.0")
    assert doc["info"]["title"].startswith("客户查询")
    assert doc["info"]["version"] == "v1"

    path = f"/api/open/{flow_id}/v1"
    assert path in doc["paths"]
    ops = doc["paths"][path]
    assert set(ops) >= {"post", "get", "parameters"}
    # 路径参数
    path_params = {p["name"] for p in ops["parameters"]}
    assert path_params == {"flow_id", "version"}

    # POST 请求体：参数 schema 来自 start 节点
    body = ops["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert set(body["properties"]) == {"city", "min_amount", "only_top"}
    assert body["required"] == ["city"]
    city = body["properties"]["city"]
    assert city["type"] == "string"
    assert city["description"] == "城市"
    # 默认值 → schema default + example
    assert body["properties"]["min_amount"] == {
        "type": "integer",
        "default": 100,
        "example": 100,
        "description": "最小金额",
    }
    assert body["properties"]["only_top"]["type"] == "boolean"
    assert body["properties"]["only_top"]["default"] is False

    # GET query 参数
    get_params = {p["name"]: p for p in ops["get"]["parameters"]}
    assert get_params["city"]["required"] is True
    assert get_params["city"]["in"] == "query"
    assert get_params["min_amount"]["schema"]["default"] == 100
    assert "page" in get_params and "page_size" in get_params and "format" in get_params

    # 响应 schema：来自 output 节点字段（as 别名）
    resp_schema = ops["post"]["responses"]["200"]["content"]["application/json"]["schema"]
    props = resp_schema["properties"]
    assert set(props) == {"result", "meta"}
    rec_props = props["result"]["properties"]["records"]["items"]["properties"]
    assert set(rec_props) == {"customerName", "total"}  # as 别名

    # 安全方案
    schemes = doc["components"]["securitySchemes"]
    assert schemes["ApiKeyBearer"]["type"] == "http"
    assert schemes["ApiKeyBearer"]["scheme"] == "bearer"
    assert schemes["ApiKeyHeader"]["name"] == "X-API-Key"
    assert doc["security"] == [{"ApiKeyBearer": []}, {"ApiKeyHeader": []}]


def test_openapi_doc_with_jwt(client, external_db):
    """登录态（JWT）也能取文档。"""
    _, flow_id, token = _setup(client, external_db)
    r = client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["info"]["version"] == "v1"


def test_openapi_doc_no_auth(client, external_db):
    _, flow_id, _ = _setup(client, external_db)
    r = client.get(f"/api/open/{flow_id}/v1/openapi.json")
    assert r.status_code == 401


def test_openapi_doc_scoped_key_rejected(client, external_db):
    """Key 绑定到别的流程 → 403。"""
    _, flow_id, token = _setup(client, external_db)
    headers = _auth(token)
    # 另一个流程 + 绑定它的 Key
    r = client.post("/api/flows", json={"name": "另一个", "dsl": _make_no_param_dsl()}, headers=headers)
    other_id = r.json()["id"]
    client.post(f"/api/flows/{other_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "绑别的", "flow_id": other_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    other_key = r.json()["key"]
    r = client.get(
        f"/api/open/{flow_id}/v1/openapi.json", headers={"Authorization": f"Bearer {other_key}"}
    )
    assert r.status_code == 403


def test_openapi_doc_ownership_404(client, external_db):
    """登录态跨用户：普通用户看不到别人的流程文档（404，不泄露存在性）。"""
    _, flow_id, token = _setup(client, external_db)
    other_token = _create_user(client, token, "alice", "alice123")
    r = client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=_auth(other_token))
    assert r.status_code == 404


def test_openapi_doc_missing_version(client, external_db):
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v99/openapi.json", headers={"Authorization": f"Bearer {raw_key}"}
    )
    assert r.status_code == 404


# ---------- 登录态直调开放端口（调试台路径） ----------

def test_open_call_with_jwt_post(client, external_db):
    """调试台用登录态 POST 调开放端口：真实执行并返回结果。"""
    _, flow_id, token = _setup(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 500},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["duration_ms"] >= 0
    assert body["result"]["count"] == 2  # Alice 1200 / Carol 880
    assert body["result"]["records"][0]["customerName"] == "Alice"


def test_open_call_with_jwt_get(client, external_db):
    """登录态 GET 直调：query string 即参数。"""
    _, flow_id, token = _setup(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=1200",
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["count"] == 1


def test_open_call_with_jwt_ownership(client, external_db):
    """登录态只能调自己的流程：跨用户 404。"""
    _, flow_id, token = _setup(client, external_db)
    other_token = _create_user(client, token, "alice", "alice123")
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers=_auth(other_token),
    )
    assert r.status_code == 404


def test_open_call_jwt_recorded_without_key(client, external_db):
    """登录态调用同样写运行历史（api_key_id 为空，source=open）。"""
    _, flow_id, token = _setup(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers=_auth(token),
    )
    assert r.status_code == 200
    runs = client.get(f"/api/runs?flow_id={flow_id}&source=open", headers=_auth(token)).json()
    assert runs["total"] >= 1
    assert runs["items"][0]["api_key_id"] is None
    assert runs["items"][0]["status"] == "ok"


# ---------- 无参数流程 ----------

def test_openapi_doc_no_param_flow(client, external_db):
    """无 start 节点：无请求体参数；响应 schema 为空对象；文档仍可导入。"""
    _, flow_id, token = _setup(client, external_db, dsl=_make_no_param_dsl())
    r = client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=_auth(token))
    assert r.status_code == 200, r.text
    doc = r.json()
    op = doc["paths"][f"/api/open/{flow_id}/v1"]
    assert "requestBody" not in op["post"]
    # GET 只剩分页/导出/流式/字段投影保留参数
    names = {p["name"] for p in op["get"]["parameters"]}
    assert names == {"page", "page_size", "format", "stream", "fields"}
    rec_props = op["post"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["result"]["properties"]["records"]["items"]
    assert "properties" not in rec_props  # output 未声明字段 → 任意对象


def test_open_no_param_flow_calls(client, external_db):
    """无参数流程：POST/GET 直接调用成功。"""
    _, flow_id, token = _setup(client, external_db, dsl=_make_no_param_dsl())
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["result"]["count"] == 2

    r = client.get(f"/api/open/{flow_id}/v1", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["result"]["records"][0]["name"] == "alpha"
