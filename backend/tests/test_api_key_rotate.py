"""O7 API Key 轮换（rotate）集成测试。

覆盖：旧密钥体轮换后立即失效（开放端口 401）、新密钥体可用、元数据
（名称/作用域/限流/过期/启停）与使用审计（id / last_used_at）保留、
被禁用 Key 也可轮换（轮换 ≠ 启用）、越权 404、审计落 rotate 记录。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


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


def _create_key(client, headers, **overrides) -> dict:
    body = {"name": "轮换测试Key", "flow_id": None, "rate_limit_per_minute": 60}
    body.update(overrides)
    r = client.post("/api/apikeys", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _rotate(client, headers, key_id: int):
    return client.post(f"/api/apikeys/{key_id}/rotate", headers=headers)


def _list_keys(client, headers) -> list[dict]:
    r = client.get("/api/apikeys", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _call_open(client, flow_id: int, raw_key: str):
    return client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing"},
        headers={"Authorization": f"Bearer {raw_key}"},
    )


def test_rotate_old_key_invalid_new_key_works(client, external_db):
    """O7：轮换后旧密钥体立即失效（开放端口 401），新密钥体可用（200）。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _create_published_flow(client, headers, external_db)

    created = _create_key(client, headers, flow_id=flow_id)
    old_key = created["key"]

    # 轮换前旧 Key 可用
    assert _call_open(client, flow_id, old_key).status_code == 200

    r = _rotate(client, headers, created["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    new_key = body["key"]
    assert new_key != old_key
    assert body["id"] == created["id"]  # 同一条记录，id 不变
    assert body["key_prefix"] != created["key_prefix"]  # 密钥体已换

    # 旧密钥体立即失效；新密钥体可用
    assert _call_open(client, flow_id, old_key).status_code == 401
    assert _call_open(client, flow_id, new_key).status_code == 200


def test_rotate_preserves_metadata_and_last_used_at(client, external_db):
    """O7：轮换保留 名称/作用域/限流/过期/启停 与 last_used_at（审计连续性）。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _create_published_flow(client, headers, external_db)
    expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()

    created = _create_key(
        client,
        headers,
        name="生产Key",
        flow_id=flow_id,
        rate_limit_per_minute=5,
        expires_at=expires_at,
    )
    raw_key = created["key"]
    # 先真实调用一次开放端口，让 last_used_at 落库
    assert _call_open(client, flow_id, raw_key).status_code == 200

    r = _rotate(client, headers, created["id"])
    assert r.status_code == 200, r.text
    rotated = r.json()
    # 响应元数据与创建时一致（expires_at 时间戳语义一致）
    assert rotated["name"] == "生产Key"
    assert rotated["flow_id"] == flow_id
    assert rotated["rate_limit_per_minute"] == 5
    assert rotated["enabled"] is True
    assert rotated["expires_at"] is not None

    item = next(k for k in _list_keys(client, headers) if k["id"] == created["id"])
    assert item["name"] == "生产Key"
    assert item["flow_id"] == flow_id
    assert item["rate_limit_per_minute"] == 5
    assert item["enabled"] is True
    assert item["expires_at"] is not None
    # 轮换不清使用审计：last_used_at 保留（与调用后一致，非空）
    assert item["last_used_at"] is not None
    assert item["last_used_source"] == "open"


def test_rotate_disabled_key_allowed_and_stays_disabled(client, external_db):
    """O7 边界：被禁用的 Key 也可轮换（轮换 ≠ 启用），轮换后仍保持禁用。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = _create_published_flow(client, headers, external_db)

    created = _create_key(client, headers, flow_id=flow_id)
    r = client.patch(f"/api/apikeys/{created['id']}?enabled=false", headers=headers)
    assert r.status_code == 200, r.text

    r = _rotate(client, headers, created["id"])
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    assert r.json()["key"] != created["key"]

    item = next(k for k in _list_keys(client, headers) if k["id"] == created["id"])
    assert item["enabled"] is False


def test_rotate_other_users_key_404(client):
    """O7 越权：普通用户轮换别人的 Key → 404（不泄露存在性）。"""
    admin_token = _login(client)
    admin_headers = _auth(admin_token)
    _create_user(client, admin_token, "u2")
    u2_token = _login(client, "u2", "pass123456")
    u2_headers = _auth(u2_token)

    created = _create_key(client, admin_headers)
    # 普通用户看不到/轮换不了管理员的 Key
    r = _rotate(client, u2_headers, created["id"])
    assert r.status_code == 404
    # 自己创建的 Key 可正常轮换
    own = _create_key(client, u2_headers, name="u2的Key")
    assert _rotate(client, u2_headers, own["id"]).status_code == 200
    # 不存在的 Key 同样 404
    assert _rotate(client, admin_headers, 99999).status_code == 404


def test_rotate_writes_audit_record(client):
    """O7：轮换落审计（action=rotate, resource_type=api_key），且不落 Key 明文。"""
    token = _login(client)
    headers = _auth(token)

    created = _create_key(client, headers, name="审计Key")
    r = _rotate(client, headers, created["id"])
    assert r.status_code == 200, r.text
    new_key = r.json()["key"]

    r = client.get("/api/admin/audit-logs?action=rotate&resource=api_key", headers=headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) >= 1
    rec = items[0]
    assert rec["action"] == "rotate"
    assert rec["resource_type"] == "api_key"
    assert rec["resource_id"] == created["id"]
    assert rec["detail"].get("name") == "审计Key"
    # Key 明文绝不落审计
    blob = str(items)
    assert created["key"] not in blob and new_key not in blob
