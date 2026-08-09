"""H2 使用审计：API Key last_used_at / last_used_source。

- 新建未使用：列表 last_used_at 为 None（前端显示「从未使用」）
- 调一次开放端口（Bearer Key）后：last_used_at 非空、last_used_source == "open"
- 连续调用：last_used_at 单调递增（时间戳不回退）
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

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
                "type": "output",
                "label": "输出",
                "config": {"mapping": {"count": {"type": "count", "node": "n1"}}},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_published_flow(client, headers, external_db) -> int:
    """建数据源(外部库) → 建流程 → 发布，返回 flow_id。"""
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/flows", json={"name": "北京大客户", "dsl": _make_flow_dsl()}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 200, r.text
    return flow_id


def _list_keys(client, headers) -> list[dict]:
    r = client.get("/api/apikeys", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_unused_key_last_used_at_is_none(client, external_db):
    """H2：新建未使用的 Key → last_used_at 为 None（前端显示「从未使用」）。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _create_published_flow(client, headers, external_db)

    r = client.post(
        "/api/apikeys",
        json={"name": "未使用Key", "flow_id": flow_id},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    unused_id = r.json()["id"]
    # 创建响应（ApiKeyOut 派生）也应带字段且为 None
    assert r.json()["last_used_at"] is None
    assert r.json()["last_used_source"] is None

    keys = _list_keys(client, headers)
    item = next(k for k in keys if k["id"] == unused_id)
    assert item["last_used_at"] is None
    assert item["last_used_source"] is None


def test_last_used_at_updates_after_open_call(client, external_db):
    """H2：调一次开放端口 → last_used_at 非空且 source=open；连续调用单调递增。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _create_published_flow(client, headers, external_db)

    r = client.post(
        "/api/apikeys",
        json={"name": "使用中Key", "flow_id": flow_id},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    raw_key = r.json()["key"]

    def _used_at() -> str | None:
        item = next(k for k in _list_keys(client, headers) if k["name"] == "使用中Key")
        return item["last_used_at"]

    assert _used_at() is None  # 调用前仍未使用

    def _call_open() -> None:
        r = client.post(
            f"/api/open/{flow_id}/v1",
            json={"city": "Beijing"},
            headers={"Authorization": f"Bearer {raw_key}"},
        )
        assert r.status_code == 200, r.text

    _call_open()
    first = _used_at()
    assert first is not None, "调用一次开放端口后 last_used_at 应为非空"
    first_dt = datetime.fromisoformat(first)

    _call_open()
    second = _used_at()
    assert second is not None
    second_dt = datetime.fromisoformat(second)
    assert second_dt >= first_dt, "连续调用 last_used_at 应单调递增（不回退）"

    item = next(k for k in _list_keys(client, headers) if k["name"] == "使用中Key")
    assert item["last_used_source"] == "open"
