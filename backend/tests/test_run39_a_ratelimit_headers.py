"""Run39-A 开放端口限流响应头规范化：429 Retry-After + X-RateLimit-Limit/Remaining 全量。

覆盖（对照验收清单）：
- 限流拒绝 429：响应头含 Retry-After（数字 ≥0）、X-RateLimit-Limit（存在）、
  X-RateLimit-Remaining=0，且保留 X-DataSail-Run-Id（落库行为不变）；
- 成功响应（默认 JSON / stream=1 两条路径）：X-RateLimit-Limit 与
  X-RateLimit-Remaining 同时存在且数值正确（limit - 已消耗）；
- 来源 IP 白名单拒绝 403：回显 X-RateLimit-Limit/Remaining（peek 不消耗额度）；
- 不限流 Key（rate_limit_per_minute=0）：成功响应不带 X-RateLimit-* 头（无配额可报）。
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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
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
                    "sql": "SELECT name, amount FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"mapping": {"count": {"type": "count", "node": "n1"}}},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup(client, external_db, token: str, limit: int = 60, allow_ips=None) -> tuple[str, int]:
    """登录后：数据源 + 流程 + 发布 v1 + 创建 Key。返回 (raw_key, flow_id)。"""
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": _make_flow_dsl()}, headers=_auth(token))
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    body = {"name": "限流头Key", "flow_id": flow_id, "rate_limit_per_minute": limit}
    if allow_ips is not None:
        body["allow_ips"] = allow_ips
    r = client.post("/api/apikeys", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["key"], flow_id


def _open_call(client, raw_key: str, flow_id: int, path_suffix: str = ""):
    headers = {"Authorization": f"Bearer {raw_key}"}
    return client.post(f"/api/open/{flow_id}/v1{path_suffix}", json={"city": "Beijing"}, headers=headers)


# ---------- 429 限流拒绝头 ----------

def test_429_headers_complete(client, external_db):
    """限流拒绝 429：Retry-After 数字 ≥0 + X-RateLimit-Limit 存在 + Remaining=0 + run_id 保留。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, limit=1)

    r1 = _open_call(client, raw_key, flow_id)
    assert r1.status_code == 200, r1.text
    # 首次调用后：Limit=1 / Remaining=0（唯一额度已消耗）
    assert r1.headers["X-RateLimit-Limit"] == "1"
    assert r1.headers["X-RateLimit-Remaining"] == "0"

    r2 = _open_call(client, raw_key, flow_id)
    assert r2.status_code == 429, r2.text
    # Run39-A 核心：Retry-After 为数字 ≥0（当前窗口剩余秒数）
    retry_after = r2.headers.get("Retry-After")
    assert retry_after is not None, "429 响应缺少 Retry-After"
    assert retry_after.isdigit() and int(retry_after) >= 0, f"Retry-After 非数字或 <0: {retry_after!r}"
    assert r2.headers["X-RateLimit-Limit"] == "1"
    assert r2.headers["X-RateLimit-Remaining"] == "0"
    # N4 兼容：run_id 响应头保留，限流记录照旧落库
    rl_run_id = int(r2.headers["X-DataSail-Run-Id"])
    assert rl_run_id > 0
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=_auth(token)).json()
    assert any(it["status"] == "rate_limited" and it["id"] == rl_run_id for it in runs["items"])


# ---------- 成功响应头 ----------

def test_success_headers_include_limit_and_remaining(client, external_db):
    """成功响应（默认 JSON）：X-RateLimit-Limit 与 Remaining 同处组装、数值正确。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, limit=60)

    r = _open_call(client, raw_key, flow_id)
    assert r.status_code == 200, r.text
    assert r.headers["X-RateLimit-Limit"] == "60"
    # 本调用消耗 1 次：Remaining = 60 - 1 = 59
    assert r.headers["X-RateLimit-Remaining"] == "59"

    # 再调一次 → 58（数值递减，证明头是真实剩余而非固定值）
    r2 = _open_call(client, raw_key, flow_id)
    assert r2.status_code == 200, r2.text
    assert r2.headers["X-RateLimit-Remaining"] == "58"


def test_success_stream_headers_include_limit_and_remaining(client, external_db):
    """成功响应（stream=1 流式路径）：同样携带 X-RateLimit-Limit/Remaining。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, limit=60)

    r = _open_call(client, raw_key, flow_id, path_suffix="?stream=1")
    assert r.status_code == 200, r.text
    assert r.headers["X-RateLimit-Limit"] == "60"
    assert r.headers["X-RateLimit-Remaining"] == "59"


def test_unlimited_key_no_ratelimit_headers(client, external_db):
    """不限流 Key（limit=0）：无配额可报，成功响应不带 X-RateLimit-* 头。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, limit=0)

    r = _open_call(client, raw_key, flow_id)
    assert r.status_code == 200, r.text
    assert "X-RateLimit-Limit" not in r.headers
    assert "X-RateLimit-Remaining" not in r.headers


# ---------- 401/403 拒绝路径 ----------

def test_whitelist_403_headers(client, external_db):
    """来源 IP 白名单拒绝 403：回显 X-RateLimit-Limit/Remaining（peek 不消耗）+ run_id。"""
    token = _login(client)
    # 白名单仅允许 10.99.0.0/16；TestClient 直连来源非 IP 字面量 → 拒绝
    raw_key, flow_id = _setup(client, external_db, token, limit=60, allow_ips=["10.99.0.0/16"])

    r = _open_call(client, raw_key, flow_id)
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "来源 IP 不在白名单"
    # 拒绝发生在限流计数前：额度未被消耗，Remaining 报当前剩余（满额 60）
    assert r.headers["X-RateLimit-Limit"] == "60"
    assert r.headers["X-RateLimit-Remaining"] == "60"
    assert int(r.headers["X-DataSail-Run-Id"]) > 0


def test_invalid_key_401_no_ratelimit_headers(client):
    """无效 Key 401：Key 未知无法提供额度，无 X-RateLimit-* 头（可空，保持一致性）。"""
    r = client.post(
        "/api/open/1/v1",
        json={"city": "Beijing"},
        headers={"Authorization": "Bearer invalid-key-xxxx"},
    )
    assert r.status_code == 401, r.text
    assert "X-RateLimit-Limit" not in r.headers
    assert "X-RateLimit-Remaining" not in r.headers
