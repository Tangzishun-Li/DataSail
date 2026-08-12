"""Run39-E 数据源连接超时（options.connect_timeout）测试。

覆盖：
1) build_engine_from_record：options.connect_timeout 自定义值写入 URL query（mysql/pg），
   缺省用 DEFAULT_CONNECT_TIMEOUT，sqlite 不受影响，脏值回退默认；
2) API 校验：create/patch 的 options.connect_timeout 合法（1-300 整数）通过，
   非法值（0/-5/301/字符串/浮点/bool）422 早拦截；
3) 保存后 options 原样落库（前端「高级」区写的是同一字段）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.datasource import DEFAULT_CONNECT_TIMEOUT, build_engine_from_record
from app.models import DataSource


# ---------- 引擎 URL 组装 ----------

def _ds(db_type: str, **kw) -> DataSource:
    base = dict(
        name="库", db_type=db_type, host="127.0.0.1", database="db",
        username="u", password_encrypted=None, options={},
    )
    base.update(kw)
    return DataSource(**base)


def test_url_custom_connect_timeout_mysql():
    engine = build_engine_from_record(_ds("mysql", options={"connect_timeout": 30}))
    assert "connect_timeout=30" in str(engine.url)


def test_url_custom_connect_timeout_postgresql():
    engine = build_engine_from_record(_ds("postgresql", options={"connect_timeout": 45}))
    assert "connect_timeout=45" in str(engine.url)


def test_url_default_connect_timeout_mysql():
    """缺省：URL 用 DEFAULT_CONNECT_TIMEOUT（自定义值不写时行为不变）。"""
    engine = build_engine_from_record(_ds("mysql", options={}))
    assert f"connect_timeout={DEFAULT_CONNECT_TIMEOUT}" in str(engine.url)


def test_url_custom_connect_timeout_sqlite_unaffected(tmp_path):
    """sqlite 本地文件无连接超时：即使 options 带 connect_timeout 也不进 URL。"""
    engine = build_engine_from_record(
        _ds("sqlite", options={"path": str(tmp_path / "x.db"), "connect_timeout": 30})
    )
    assert "connect_timeout=" not in str(engine.url)


@pytest.mark.parametrize("dirty", ["abc", 0, -5, 3.5, True, None])
def test_url_dirty_connect_timeout_falls_back(dirty):
    """存量/直写库脏值（非 1-300 整数）防御性回退默认，不炸引擎构建。"""
    engine = build_engine_from_record(_ds("mysql", options={"connect_timeout": dirty}))
    assert f"connect_timeout={DEFAULT_CONNECT_TIMEOUT}" in str(engine.url)


# ---------- API 校验 ----------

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


def _create(client, token, **options):
    body = {"name": "超时库", "db_type": "mysql", "host": "127.0.0.1", "database": "db", "options": options}
    return client.post("/api/datasources", json=body, headers=_auth(token))


@pytest.mark.parametrize("valid", [1, 30, 300])
def test_create_accepts_valid_connect_timeout(client, valid):
    token = _login(client)
    r = _create(client, token, connect_timeout=valid)
    assert r.status_code == 201, r.text
    assert r.json()["options"]["connect_timeout"] == valid


@pytest.mark.parametrize("invalid", [0, -5, 301, "30", 3.5, True])
def test_create_rejects_invalid_connect_timeout(client, invalid):
    token = _login(client)
    r = _create(client, token, connect_timeout=invalid)
    assert r.status_code == 422, f"{invalid!r} 应 422，实际 {r.status_code}: {r.text[:200]}"
    assert "connect_timeout" in r.text


def test_create_accepts_other_options_unaffected(client):
    """其它 options 字段（如 sqlite path）不受新校验影响。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "路径库", "db_type": "sqlite", "options": {"path": "/tmp/a.db"}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["options"] == {"path": "/tmp/a.db"}


def test_patch_valid_connect_timeout(client):
    token = _login(client)
    ds_id = _create(client, token).json()["id"]
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"connect_timeout": 60}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["options"]["connect_timeout"] == 60


def test_patch_invalid_connect_timeout(client):
    token = _login(client)
    ds_id = _create(client, token).json()["id"]
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"options": {"connect_timeout": 999}},
        headers=_auth(token),
    )
    assert r.status_code == 422, f"应 422，实际 {r.status_code}: {r.text[:200]}"


def test_patch_without_options_unaffected(client):
    """局部更新不带 options（如只改名称）：校验不误伤。"""
    token = _login(client)
    ds_id = _create(client, token).json()["id"]
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"name": "改名"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "改名"
