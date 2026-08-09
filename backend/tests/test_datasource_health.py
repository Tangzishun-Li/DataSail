"""H3 数据源健康状态测试：POST /api/datasources/{ds_id}/test 结果落库。

覆盖：测试成功后 last_tested_at / last_test_ok 正确、失败后同样记录（400）、
从未测试为 None、列表响应带两字段、鉴权与归属隔离。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def good_db(tmp_path):
    """可连接的 sqlite 外部库。"""
    db_path = tmp_path / "good.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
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


def _create_sqlite_ds(client, token, path, name="健康测试库"):
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": str(path)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _list_one(client, token, ds_id: int) -> dict:
    r = client.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200
    return next(ds for ds in r.json() if ds["id"] == ds_id)


def test_untested_fields_are_none(client, good_db):
    """从未测试过：last_tested_at / last_test_ok 均为 None（列表响应带字段）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)

    ds = _list_one(client, token, ds_id)
    assert "last_tested_at" in ds and ds["last_tested_at"] is None
    assert "last_test_ok" in ds and ds["last_test_ok"] is None


def test_test_success_persists(client, good_db):
    """测试成功：响应带 ok=True / tested_at；列表里 last_test_ok=True、时间已落库。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["message"]
    assert body["tested_at"]  # 非空 ISO 时间

    ds = _list_one(client, token, ds_id)
    assert ds["last_test_ok"] is True
    assert ds["last_tested_at"] == body["tested_at"]
    # 时间可解析且是最近的时间（不是 1970 之类的默认值）
    parsed = datetime.fromisoformat(ds["last_tested_at"])
    assert parsed.year >= 2024


def test_test_failure_persists(client, tmp_path):
    """测试失败：400 且 detail 结构化（message/ok/tested_at）；列表里 last_test_ok=False。"""
    token = _login(client)
    # sqlite 对不存在的文件会自动建库，用「不存在的目录下的路径」触发真实连接失败
    ds_id = _create_sqlite_ds(client, token, tmp_path / "no_such_dir" / "x.db")

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["ok"] is False
    assert "message" in detail and detail["message"]
    assert detail["tested_at"]  # 失败也记录时间

    ds = _list_one(client, token, ds_id)
    assert ds["last_test_ok"] is False
    assert ds["last_tested_at"] == detail["tested_at"]


def test_retest_flips_state(client, good_db, tmp_path):
    """先成功再改坏路径再测试：状态从 ok 翻转为失败（持续故障可发现）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 200
    assert _list_one(client, token, ds_id)["last_test_ok"] is True

    # 改坏路径
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"path": str(tmp_path / "no_such_dir" / "y.db")}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 400
    assert _list_one(client, token, ds_id)["last_test_ok"] is False


def test_test_requires_auth(client):
    r = client.post("/api/datasources/1/test")
    assert r.status_code == 401


def test_test_not_found(client, good_db):
    token = _login(client)
    r = client.post("/api/datasources/999/test", headers=_auth(token))
    assert r.status_code == 404


def test_test_owner_isolation(client, good_db):
    """普通用户不能测试他人的数据源（404），不影响自身数据源。"""
    token = _login(client)  # admin
    admin_ds = _create_sqlite_ds(client, token, good_db, name="管理员库")

    r = client.post(
        "/api/users", json={"username": "alice", "password": "pw123456"}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    token2 = client.post(
        "/api/auth/login", json={"username": "alice", "password": "pw123456"}
    ).json()["access_token"]

    r = client.post(f"/api/datasources/{admin_ds}/test", headers=_auth(token2))
    assert r.status_code == 404

    alice_ds = _create_sqlite_ds(client, token2, good_db, name="alice 的库")
    r = client.post(f"/api/datasources/{alice_ds}/test", headers=_auth(token2))
    assert r.status_code == 200
    assert _list_one(client, token2, alice_ds)["last_test_ok"] is True
