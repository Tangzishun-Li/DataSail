"""API 集成测试：SQLite 模拟外部库 + httpx 测试客户端。

覆盖：登录 JWT → 建数据源 → 建流程 → 发布 → 创建 API Key → 调开放端口。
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
    """用临时 SQLite 元数据库 + 临时外部库，构建测试客户端。"""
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


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {
                "id": "n2",
                "type": "transform",
                "label": "过滤",
                "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]},
            },
            {
                "id": "n3",
                "type": "output",
                "label": "输出",
                "config": {
                    "fields": [
                        {"field": "name", "as": "customerName"},
                        {"field": "amount", "as": "total"},
                    ]
                },
            },
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


# ---------- 鉴权 ----------

def test_login_wrong_password(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401


def test_protected_route_needs_token(client):
    r = client.get("/api/flows")
    assert r.status_code == 401


# ---------- 数据源 ----------

def test_create_and_list_datasource(client, external_db):
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={
            "name": "本地示例库",
            "db_type": "sqlite",
            "options": {"path": str(external_db)},
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["id"]
    assert "password" not in r.json()

    r = client.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()) == 1
    assert r.json()[0]["name"] == "本地示例库"

    # 测试连接
    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_datasource_password_encrypted_at_rest(client, external_db, tmp_path):
    """密码必须 Fernet 加密存储，不能明文。"""
    token = _login(client)
    client.post(
        "/api/datasources",
        json={
            "name": "带密码库",
            "db_type": "postgresql",
            "host": "10.0.0.1",
            "port": 5432,
            "database": "mydb",
            "username": "app",
            "password": "SuperSecret!",
        },
        headers=_auth(token),
    )
    from app.db import SessionLocal
    from app.models import DataSource

    with SessionLocal() as db:
        ds = db.query(DataSource).first()
        assert ds.password_encrypted != "SuperSecret!"
        assert "SuperSecret" not in ds.password_encrypted


def test_datasource_patch_update_and_password_semantics(client):
    """PATCH：改主机/端口等字段；密码留空 = 保持不变，填新密码 = 重新加密；不回显密文。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/datasources",
        json={
            "name": "编辑前",
            "db_type": "postgresql",
            "host": "10.0.0.1",
            "port": 5432,
            "database": "mydb",
            "username": "app",
            "password": "OldPass!",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["id"]

    # 1) 密码留空 → 其余字段更新，密码保持原加密值
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"name": "编辑后", "host": "10.0.0.2", "port": 5433, "password": ""},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "编辑后"
    assert body["host"] == "10.0.0.2"
    assert body["port"] == 5433
    assert "password" not in body

    from app.db import SessionLocal
    from app.models import DataSource

    with SessionLocal() as db:
        ds = db.get(DataSource, ds_id)
        assert ds.password_encrypted  # 仍是加密后的旧密码
        assert "OldPass" not in ds.password_encrypted

    # 2) 填新密码 → 重新加密存储
    r = client.patch(f"/api/datasources/{ds_id}", json={"password": "NewPass!"}, headers=headers)
    assert r.status_code == 200
    with SessionLocal() as db:
        ds = db.get(DataSource, ds_id)
        assert "NewPass" not in ds.password_encrypted

    # 3) 只传一个字段 → 其他字段不受影响
    r = client.patch(f"/api/datasources/{ds_id}", json={"username": "root"}, headers=headers)
    assert r.status_code == 200
    assert r.json()["username"] == "root"
    assert r.json()["host"] == "10.0.0.2"
    assert r.json()["name"] == "编辑后"

    # 4) 非法 db_type / 不存在的数据源 → 422 / 404
    assert client.patch(f"/api/datasources/{ds_id}", json={"db_type": "oracle"}, headers=headers).status_code == 422
    assert client.patch("/api/datasources/99999", json={"name": "x"}, headers=headers).status_code == 404


def test_datasource_referencing_flows(client, external_db):
    """GET /{id}/flows 返回 DSL 中 sql_source 节点引用该数据源的流程。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    ds_id = r.json()["id"]

    dsl_ref = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查询", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM customers"}},
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "引用流程", "dsl": dsl_ref}, headers=headers)
    assert r.status_code == 201, r.text

    dsl_other = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1"}},
        ],
        "edges": [],
    }
    client.post("/api/flows", json={"name": "无关流程", "dsl": dsl_other}, headers=headers)

    r = client.get(f"/api/datasources/{ds_id}/flows", headers=headers)
    assert r.status_code == 200
    assert [f["name"] for f in r.json()] == ["引用流程"]

    # 不存在的数据源 → 404
    assert client.get("/api/datasources/99999/flows", headers=headers).status_code == 404


# ---------- 流程 + 发布 ----------

def test_empty_dsl_allowed_at_create_but_not_publish(client):
    """新建流程允许空 DSL（画布从零开始），「至少一个节点」校验推迟到发布/试运行。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post("/api/flows", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # 发布空流程 → 400（明确提示）
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 400
    assert "流程为空" in r.json()["detail"]

    # 试运行空流程 → 400（明确提示，而不是 422 校验失败）
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 400
    assert "流程为空" in r.json()["detail"]

    # 更新为空 DSL 同样允许（用户在画布删光节点后还能保存）
    r = client.put(f"/api/flows/{flow_id}", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=headers)
    assert r.status_code == 200, r.text


def test_flow_crud_publish_debug(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )

    # 创建流程
    r = client.post("/api/flows", json={"name": "北京大客户", "dsl": _make_flow_dsl()}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # debug run
    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"city": "Beijing"}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output"]["count"] == 2  # Alice 1200, Carol 880
    names = {rec["customerName"] for rec in data["output"]["records"]}
    assert names == {"Alice", "Carol"}
    assert "n1" in data["node_outputs"]  # 中间输出可见

    # 发布 v1
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v1"

    # 更新后发布 v2，v1 的 URL 不变
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    r = client.put(f"/api/flows/{flow_id}", json={"name": "北京大客户", "dsl": dsl2}, headers=headers)
    assert r.status_code == 200
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.json()["version"] == "v2"

    versions = client.get(f"/api/flows/{flow_id}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == ["v1", "v2"]


def test_invalid_dsl_rejected(client, external_db):
    token = _login(client)
    bad_dsl = {
        "nodes": [
            {"id": "a", "type": "transform", "config": {"operation": "compute", "expressions": []}},
            {"id": "b", "type": "transform", "config": {"operation": "compute", "expressions": []}},
        ],
        "edges": [
            {"id": "e1", "source": "a", "target": "b"},
            {"id": "e2", "source": "b", "target": "a"},  # 环
        ],
    }
    r = client.post("/api/flows", json={"name": "坏流程", "dsl": bad_dsl}, headers=_auth(token))
    assert r.status_code == 422


def test_flow_create_empty_dsl_ok(client, external_db):
    """P0-1 修复：新建流程允许空画布起步（「至少一个节点」校验推迟到发布/试运行）。"""
    token = _login(client)
    r = client.post("/api/flows", json={"name": "空画布", "dsl": {"nodes": [], "edges": []}}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    # 空流程可以保存（PUT 校验也放行空画布）
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "空画布", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 200
    # 但试运行仍会被拦截（校验后置，不是删除）：Run 12 双方合并后为空流程返回 400 提示
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 400
    assert "流程为空" in r.json()["detail"]


def test_flow_create_duplicate_ids_rejected(client, external_db):
    """空画布放行不能放松结构校验：节点 id 重复仍然拒绝。"""
    token = _login(client)
    dup_dsl = {
        "nodes": [
            {"id": "a", "type": "constant", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "a", "type": "constant", "config": {"fields": ["x"], "rows": [{"x": 2}]}},
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "重复id", "dsl": dup_dsl}, headers=_auth(token))
    assert r.status_code == 422


def test_write_sql_rejected_at_save(client, external_db):
    """写 SQL 必须在保存/发布时就被拦截，而不是等运行才失败。"""
    token = _login(client)
    bad_dsl = {
        "nodes": [
            {
                "id": "x",
                "type": "sql_source",
                "label": "x",
                "config": {"datasource_id": 1, "sql": "DELETE FROM users", "params": {}},
            }
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "恶意", "dsl": bad_dsl}, headers=_auth(token))
    assert r.status_code == 422
    assert "只允许 SELECT" in r.json()["detail"]


# ---------- 开放端口 ----------

def test_open_api_full_flow(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "北京大客户", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)

    # 创建 API Key（绑定该流程，限流 60/min）
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    raw_key = r.json()["key"]
    assert raw_key.startswith("ds_")

    # 调开放端口
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing"},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["count"] == 2
    assert result["records"][0]["customerName"] == "Alice"


def test_open_api_wrong_key(client, external_db):
    r = client.post(
        "/api/open/1/v1",
        json={},
        headers={"Authorization": "Bearer ds_invalid"},
    )
    assert r.status_code == 401


def test_open_api_scope_enforced(client, external_db):
    """Key 绑定 flow A，不能调 flow B。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    for name in ("流程A", "流程B"):
        r = client.post("/api/flows", json={"name": name, "dsl": _make_flow_dsl()}, headers=headers)
        client.post(f"/api/flows/{r.json()['id']}/publish", headers=headers)

    r = client.post(
        "/api/apikeys",
        json={"name": "仅A", "flow_id": 1, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    # 调 A：OK
    r = client.post("/api/open/1/v1", json={"city": "Beijing"}, headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 200
    # 调 B：403
    r = client.post("/api/open/2/v1", json={"city": "Beijing"}, headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 403


def test_open_api_rate_limit(client, external_db):
    """限流：60/min 的 key，第 61 次请求应 429。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "限流", "flow_id": flow_id, "rate_limit_per_minute": 3},
        headers=headers,
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    for i in range(3):
        r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
        assert r.status_code == 200, f"第 {i+1} 次应成功"
    r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
    assert r.status_code == 429


def test_open_api_expired_key(client, external_db):
    """过期 Key 拒绝。"""
    from datetime import datetime, timedelta, timezone

    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={
            "name": "过期",
            "flow_id": flow_id,
            "rate_limit_per_minute": 60,
            "expires_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        },
        headers=headers,
    )
    raw_key = r.json()["key"]
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 403


def test_open_api_version_isolation(client, external_db):
    """v1 与 v2 行为隔离：新版本不影响旧版本 URL。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1: amount>=500

    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "F", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v2: amount>=1000

    r = client.post(
        "/api/apikeys",
        json={"name": "k", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    r1 = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
    r2 = client.post(f"/api/open/{flow_id}/v2", json={"city": "Beijing"}, headers=h)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["result"]["count"] == 2  # v1: 1200 + 880
    assert r2.json()["result"]["count"] == 1  # v2: 只有 1200
    assert r1.json()["meta"]["version"] == "v1"
    assert r2.json()["meta"]["version"] == "v2"
