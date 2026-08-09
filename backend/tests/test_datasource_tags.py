"""F4 数据源标签：tags 增改查 + 非法类型 422 + 存量库补列迁移。

覆盖：创建带标签 / 缺省 [] / 列表返回 / PATCH 改标签 / PATCH 不带 tags 不变 /
PATCH null 不变 / 非字符串数组与字符串 422 / 存量库（无 tags 列）迁移补列。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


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


def _create(client, token, **over):
    body = {"name": "订单库", "db_type": "sqlite", "options": {"path": "/tmp/x.db"}}
    body.update(over)
    r = client.post("/api/datasources", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def test_create_with_tags_roundtrip(client):
    """创建带标签 → 响应与列表都返回 tags；空标签数组默认 []。"""
    token = _login(client)
    ds = _create(client, token, tags=["测试", "订单域"])
    assert ds["tags"] == ["测试", "订单域"]

    listed = client.get("/api/datasources", headers=_auth(token)).json()
    assert listed[0]["tags"] == ["测试", "订单域"]

    # 不带 tags → 默认 []
    plain = _create(client, token, name="无标签库")
    assert plain["tags"] == []


def test_patch_tags(client):
    """编辑：改标签生效；PATCH 不带 tags / 传 null → 标签不变。"""
    token = _login(client)
    ds = _create(client, token, tags=["测试"])

    r = client.patch(f"/api/datasources/{ds['id']}", json={"tags": ["生产"]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["生产"]

    # 不带 tags → 不变
    r = client.patch(f"/api/datasources/{ds['id']}", json={"name": "改名"}, headers=_auth(token))
    assert r.json()["tags"] == ["生产"]
    assert r.json()["name"] == "改名"

    # null → 不变（不被置成 NULL）
    r = client.patch(f"/api/datasources/{ds['id']}", json={"tags": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["生产"]

    # 空数组 → 清空
    r = client.patch(f"/api/datasources/{ds['id']}", json={"tags": []}, headers=_auth(token))
    assert r.json()["tags"] == []


@pytest.mark.parametrize(
    "bad_tags",
    [
        "测试",  # 字符串整体
        123,  # 数字
        ["测试", 1],  # 数组含非字符串元素
        ["a", None],
    ],
)
def test_create_invalid_tags_422(client, bad_tags):
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "坏标签", "db_type": "sqlite", "tags": bad_tags},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("bad_tags", ["测试", ["a", 2], [True]])
def test_patch_invalid_tags_422(client, bad_tags):
    token = _login(client)
    ds = _create(client, token)
    r = client.patch(
        f"/api/datasources/{ds['id']}", json={"tags": bad_tags}, headers=_auth(token)
    )
    assert r.status_code == 422, r.text


def test_existing_db_migrates_tags_column(tmp_path, monkeypatch):
    """存量库（无 tags 列）init_db 后自动补列，旧数据 tags 为 NULL → 响应序列化为 []。

    模拟：先用旧版 schema 建表（datasources 无 tags），插入一条存量记录，
    再走当前 init_db 迁移，验证列被补上且列表接口不 500。
    """
    import sqlite3

    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
            nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
            created_at DATETIME
        );
        CREATE TABLE datasources (
            id INTEGER PRIMARY KEY, name VARCHAR(128), db_type VARCHAR(16),
            host VARCHAR(128), port INTEGER, database VARCHAR(128), username VARCHAR(128),
            password_encrypted TEXT, options JSON, owner_id INTEGER, created_at DATETIME
        );
        INSERT INTO datasources (id, name, db_type, host, port, database, username, password_encrypted, options)
        VALUES (1, '存量旧库', 'sqlite', '', 0, '', '', '', '{}');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    client = TestClient(app)
    token = _login(client)

    # 存量行 tags 为 NULL：响应应序列化为 []（不 500）
    r = client.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["name"] == "存量旧库"
    assert rows[0]["tags"] == []

    # 迁移后的库可以正常打标签
    r = client.post(
        "/api/datasources",
        json={"name": "新库", "db_type": "sqlite", "tags": ["存量迁移后"]},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["tags"] == ["存量迁移后"]
