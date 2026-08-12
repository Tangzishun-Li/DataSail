"""Run32-D 开放端口调用审计集成测试。

覆盖三路：成功（IP/Key/flow/status/耗时落库）、失败（鉴权失败按 IP 节流、
执行错误 status=error、限流拒绝 status=rate_limited）、节流（高频连调
N 次不产生 N 条——同调用方+流程每分钟最多 1 条，鉴权失败同 IP 每分钟最多 1 条）。
"""

from __future__ import annotations

import hashlib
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


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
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
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup(client, external_db, key_name: str = "审计key", rate_limit: int = 60) -> tuple[str, int, str]:
    """登录 + 数据源 + 流程 + 发布 v1 + 创建 Key。返回 (raw_key, flow_id, token)。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": key_name, "flow_id": flow_id, "rate_limit_per_minute": rate_limit},
        headers=headers,
    )
    return r.json()["key"], flow_id, token


def _audit(client, token: str, **params) -> list[dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- ① 成功路径 ----------

def test_open_execute_success_audited(client, external_db):
    """验收①：API Key 调一次 execute 成功，audit_logs 新增一条含 IP/Key/flow/status/耗时。"""
    raw_key, flow_id, token = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}

    r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100}, headers=h)
    assert r.status_code == 200, r.text

    items = _audit(client, token, action="open_execute", resource="open")
    assert len(items) == 1
    row = items[0]
    assert row["resource_id"] == flow_id
    assert row["user_id"] is None  # Key 调用不归属任何用户
    d = row["detail"]
    assert d["ip"] == "testclient"  # TestClient 环境 client.host
    assert d["key_id"] > 0
    assert d["key_name"] == "审计key"
    assert d["status"] == "success"
    assert isinstance(d["duration_ms"], int) and d["duration_ms"] >= 0
    assert d["version"] == "v1"
    assert row["ip"] == "testclient"


def test_open_execute_login_user_audited(client, external_db):
    """登录态（JWT）调用：审计行归属用户（user_id 非空，username 冗余进 detail）。"""
    _, flow_id, token = _setup(client, external_db)

    r = client.post(
        f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100}, headers=_auth(token)
    )
    assert r.status_code == 200, r.text

    items = _audit(client, token, action="open_execute")
    row = [i for i in items if i["detail"].get("status") == "success"][0]
    assert row["user_id"] is not None
    assert row["detail"]["username"] == "admin"
    assert "key_id" not in row["detail"]  # 登录态无 Key 信息


# ---------- ② 失败路径 ----------

def test_open_auth_fail_wrong_key_audited(client, external_db):
    """验收②：错误 Key 调用失败也记录（action=open_auth_fail，IP 必记）。"""
    _, flow_id, token = _setup(client, external_db)

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": "Bearer ds_live_wrong_key_000"},
    )
    assert r.status_code == 401

    items = _audit(client, token, action="open_auth_fail")
    assert len(items) == 1
    row = items[0]
    assert row["resource_type"] == "open"
    assert row["resource_id"] == flow_id
    assert row["detail"]["ip"] == "testclient"
    assert row["detail"]["reason"]
    assert row["ip"] == "testclient"


def test_open_auth_fail_missing_key_audited(client, external_db):
    """缺凭证（无 Authorization 头）同样留痕。"""
    _, flow_id, token = _setup(client, external_db)

    r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100})
    assert r.status_code == 401

    items = _audit(client, token, action="open_auth_fail")
    assert len(items) == 1
    assert items[0]["detail"]["reason"] == "缺少 API Key 或登录凭证"


def test_open_execute_error_audited(client, external_db):
    """执行错误（引擎 400）：status=error 落审计。"""
    raw_key, flow_id, token = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}

    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=h)  # 缺参数 → 400
    assert r.status_code == 400, r.text

    items = _audit(client, token, action="open_execute")
    assert len(items) == 1
    assert items[0]["detail"]["status"] == "error"
    assert items[0]["detail"]["ip"] == "testclient"
    assert items[0]["detail"]["key_id"] > 0


def test_open_rate_limited_audited(client, external_db):
    """限流拒绝（429）：status=rate_limited 落审计（节流桶未被占用时首条即记录）。

    预占 key 维度的请求限流额度（check_rate_limit 与请求同款通道），
    不碰审计节流桶，使真实请求成为本分钟第一条审计事件。
    """
    raw_key, flow_id, token = _setup(client, external_db, rate_limit=1)
    h = {"Authorization": f"Bearer {raw_key}"}

    from app.ratelimit import check_rate_limit

    check_rate_limit(f"key:{hashlib.sha256(raw_key.encode()).hexdigest()[:16]}", 1)

    r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100}, headers=h)
    assert r.status_code == 429, r.text

    items = _audit(client, token, action="open_execute")
    assert len(items) == 1
    assert items[0]["detail"]["status"] == "rate_limited"
    assert items[0]["detail"]["ip"] == "testclient"


# ---------- ③ 节流：高频连调不暴涨 ----------

def test_open_execute_throttled_high_frequency(client, external_db):
    """验收③：高频连调 N 次只产生 1 条（同 Key+flow 每分钟最多 1 条，上限语义明确）。"""
    raw_key, flow_id, token = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}

    for _ in range(5):
        r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100}, headers=h)
        assert r.status_code == 200, r.text

    items = _audit(client, token, action="open_execute")
    assert len(items) == 1, f"高频调用应节流为 1 条审计，实际 {len(items)} 条"
    assert items[0]["detail"]["status"] == "success"


def test_open_auth_fail_throttled_by_ip(client, external_db):
    """鉴权失败按 IP 节流：轮换错误 Key 连打只留 1 条（防恶意探测撑表）。"""
    _, flow_id, token = _setup(client, external_db)

    for i in range(3):
        r = client.post(
            f"/api/open/{flow_id}/v1",
            json={"city": "Beijing", "min_amount": 100},
            headers={"Authorization": f"Bearer ds_live_wrong_key_{i}"},
        )
        assert r.status_code == 401

    items = _audit(client, token, action="open_auth_fail")
    assert len(items) == 1
    assert items[0]["detail"]["ip"] == "testclient"


# ---------- 其余同文件路由 ----------

def test_open_doc_audited(client, external_db):
    """openapi.json 文档访问落审计（action=open_doc，与执行同节流语义）。"""
    raw_key, flow_id, token = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}

    r = client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=h)
    assert r.status_code == 200, r.text
    # 同调用方+流程再调一次文档 → 仍只 1 条（节流生效）
    client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=h)

    items = _audit(client, token, action="open_doc")
    assert len(items) == 1
    assert items[0]["detail"]["status"] == "success"
    assert items[0]["detail"]["key_id"] > 0
    assert items[0]["detail"]["version"] == "v1"
