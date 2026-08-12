"""Run42-D 数据源测试历史：每次测试落 log 行，历史端点倒序返回，删除级联清理。

覆盖：成功/失败各插行（detail 失败含错误摘要、成功为空）、倒序 + limit、
失败 detail 截断保护、数据源删除级联清理 log、鉴权与归属隔离、DELETE 不提供。

风格照 test_datasource_health.py：隔离 meta 库 + TestClient + sqlite 外部库。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from sqlalchemy import text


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


def _create_sqlite_ds(client, token, path, name="历史测试库"):
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": str(path)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _history(client, token, ds_id: int, limit: int | None = None) -> list[dict]:
    url = f"/api/datasources/{ds_id}/test-history"
    if limit is not None:
        url += f"?limit={limit}"
    r = client.get(url, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _log_count(client) -> int:
    """直读 meta 库 log 表行数（TestClient 同库不同会话，绕 API 验证落库）。"""
    from app import db as db_module

    with db_module.engine.connect() as conn:
        return conn.execute(text("SELECT COUNT(*) FROM datasource_test_log")).scalar()


def test_success_appends_log_row(client, good_db):
    """测试成功：log 表 +1 行，ok=True、detail 为空串。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 200, r.text

    hist = _history(client, token, ds_id)
    assert len(hist) == 1
    row = hist[0]
    assert row["ok"] is True
    assert row["detail"] == ""
    assert row["tested_at"]  # 非空 ISO 时间
    assert row["datasource_id"] == ds_id


def test_failure_appends_log_row_with_detail(client, tmp_path):
    """测试失败：400 且 log 表 +1 行，ok=False、detail 含错误摘要。"""
    token = _login(client)
    # sqlite 对不存在的文件会自动建库，用「不存在的目录下的路径」触发真实连接失败
    ds_id = _create_sqlite_ds(client, token, tmp_path / "no_such_dir" / "x.db")

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 400, r.text

    hist = _history(client, token, ds_id)
    assert len(hist) == 1
    row = hist[0]
    assert row["ok"] is False
    assert row["detail"]  # 非空错误摘要
    assert "OperationalError" in row["detail"] or "unable to open" in row["detail"].lower()
    assert row["tested_at"]


def test_history_newest_first_and_limit(client, good_db, tmp_path):
    """多轮测试：历史倒序（最新在前）；limit 截断生效。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)

    # 成功 → 失败 → 成功：3 行
    assert client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token)).status_code == 200
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"path": str(tmp_path / "no_such_dir" / "y.db")}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token)).status_code == 400
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"path": str(good_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token)).status_code == 200

    hist = _history(client, token, ds_id)
    assert len(hist) == 3
    assert [h["ok"] for h in hist] == [True, False, True]  # 最新在前

    limited = _history(client, token, ds_id, limit=2)
    assert len(limited) == 2
    assert [h["ok"] for h in limited] == [True, False]  # 保留最近 2 次


def test_failure_detail_truncation(client, tmp_path):
    """失败 detail 截断保护：超长错误（长路径撑出超 500 字符消息）落库不超限。"""
    token = _login(client)
    long_path = tmp_path / ("d" * 600) / "x.db"  # 错误消息必超 500 字符
    ds_id = _create_sqlite_ds(client, token, long_path)

    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 400, r.text

    hist = _history(client, token, ds_id)
    assert len(hist) == 1
    assert len(hist[0]["detail"]) <= 500
    # 截断后仍带错误类型前缀（可读）
    assert hist[0]["detail"].startswith("OperationalError")


def test_delete_datasource_cascades_logs(client, good_db, tmp_path):
    """删除数据源：log 行级联清理（ORM cascade，单删与批量删除同路径）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)
    client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert _log_count(client) == 2

    r = client.delete(f"/api/datasources/{ds_id}", headers=_auth(token))
    assert r.status_code == 204
    assert _log_count(client) == 0  # 级联清理

    # 批量删除同路径
    ds2 = _create_sqlite_ds(client, token, good_db, name="批量库")
    client.post(f"/api/datasources/{ds2}/test", headers=_auth(token))
    r = client.post(
        "/api/datasources/batch-delete", json={"ids": [ds2]}, headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    assert _log_count(client) == 0


def test_history_requires_auth(client):
    r = client.get("/api/datasources/1/test-history")
    assert r.status_code == 401


def test_history_not_found(client, good_db):
    token = _login(client)
    r = client.get("/api/datasources/999/test-history", headers=_auth(token))
    assert r.status_code == 404


def test_history_owner_isolation(client, good_db):
    """普通用户不能看他人数据源的测试历史（404），自身数据源正常。"""
    token = _login(client)  # admin
    admin_ds = _create_sqlite_ds(client, token, good_db, name="管理员库")
    client.post(f"/api/datasources/{admin_ds}/test", headers=_auth(token))

    r = client.post(
        "/api/users", json={"username": "alice", "password": "pw123456"}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    token2 = client.post(
        "/api/auth/login", json={"username": "alice", "password": "pw123456"}
    ).json()["access_token"]

    r = client.get(f"/api/datasources/{admin_ds}/test-history", headers=_auth(token2))
    assert r.status_code == 404

    alice_ds = _create_sqlite_ds(client, token2, good_db, name="alice 的库")
    r = client.get(f"/api/datasources/{alice_ds}/test-history", headers=_auth(token2))
    assert r.status_code == 200
    assert r.json() == []  # 未测试 → 空列表


def test_history_no_delete_endpoint(client, good_db):
    """DELETE 不提供：历史只增不删（405）。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)
    r = client.delete(f"/api/datasources/{ds_id}/test-history", headers=_auth(token))
    assert r.status_code == 405


def test_history_limit_clamped(client, good_db, tmp_path):
    """limit 越界截断到 [1, 100]：不 422、不超量。"""
    token = _login(client)
    ds_id = _create_sqlite_ds(client, token, good_db)
    client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))

    r = client.get(f"/api/datasources/{ds_id}/test-history?limit=999", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()) == 2
    r = client.get(f"/api/datasources/{ds_id}/test-history?limit=0", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()) == 1  # clamp 到 1
