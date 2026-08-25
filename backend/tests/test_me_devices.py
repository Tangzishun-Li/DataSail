"""orgspace P3-I：/api/me/devices 设备视角会话端点（GET 列表 + DELETE 单独下线）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """与 test_api.py 同款：临时 SQLite 元数据库 + TestClient。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client: TestClient, ua: str, username: str = "admin", password: str = "admin123") -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"User-Agent": ua},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client: TestClient, username: str) -> None:
    """管理员 API 建一个普通用户（越权用例的第二人；密码须过复杂度策略）。"""
    tok = _login(client, "pytest-setup")
    r = client.post(
        "/api/users",
        json={"username": username, "password": "User#2026x", "is_admin": False},
        headers=_auth(tok),
    )
    assert r.status_code == 201, r.text


def test_devices_list_parses_user_agent(client):
    """GET /api/me/devices：多端登录各出一行，UA 解析出设备类型+浏览器标签，current 标记唯一。"""
    tok_web = _login(client, "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0 Safari/537.36")
    tok_phone = _login(client, "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1")

    r = client.get("/api/me/devices", headers=_auth(tok_web))
    assert r.status_code == 200, r.text
    devices = r.json()["devices"]
    assert len(devices) == 2

    by_ua = {d["user_agent"]: d for d in devices}
    web = by_ua["Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0 Safari/537.36"]
    phone = by_ua["Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1"]
    assert web["device_type"] == "桌面" and web["browser"] == "Chrome"
    assert phone["device_type"] == "手机" and phone["browser"] == "Safari"
    # current 标记恰好一个（发起请求的 token 所在会话）
    assert sum(1 for d in devices if d["current"]) == 1
    # 按最近活跃倒序
    assert devices[0]["last_seen_at"] >= devices[-1]["last_seen_at"]


def test_devices_empty_and_requires_auth(client):
    """未登录 → 401；空 UA 历史（无 UA 登录）解析兜底为未知设备。"""
    r = client.get("/api/me/devices")
    assert r.status_code == 401

    tok = _login(client, "")
    r = client.get("/api/me/devices", headers=_auth(tok))
    assert r.status_code == 200
    d = r.json()["devices"][0]
    assert d["user_agent"] == ""
    assert d["device_type"] == "未知设备"


def test_device_offline_removes_session_row(client):
    """DELETE /api/me/devices/{id}：删行即下线，列表消失；他人设备 404；重复删除 404。"""
    _make_user(client, "bob")
    tok_web = _login(client, "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0")
    tok_phone = _login(client, "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1")
    tok_bob = _login(client, "Mozilla/5.0 Firefox/128.0", username="bob", password="User#2026x")

    rows = client.get("/api/me/devices", headers=_auth(tok_web)).json()["devices"]
    target = next(d for d in rows if not d["current"])

    # bob 不能下线 admin 的设备（越权统一 404，不泄露存在性）
    r = client.delete(f"/api/me/devices/{target['id']}", headers=_auth(tok_bob))
    assert r.status_code == 404, "非本人设备必须 404"

    # 本人下线自己的另一台设备
    r = client.delete(f"/api/me/devices/{target['id']}", headers=_auth(tok_web))
    assert r.status_code == 200 and r.json() == {"ok": True}

    remaining = client.get("/api/me/devices", headers=_auth(tok_web)).json()["devices"]
    assert all(d["id"] != target["id"] for d in remaining)
    # 剩余 = setup 登录 + web 登录两台（目标手机已下线）
    assert sorted(d["user_agent"] for d in remaining) == ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0", "pytest-setup"]

    # 重复删除同一台 → 已不存在，404
    r = client.delete(f"/api/me/devices/{target['id']}", headers=_auth(tok_web))
    assert r.status_code == 404


def test_device_offline_nonexistent_404(client):
    """DELETE 不存在的设备 id → 404。"""
    tok = _login(client, "Mozilla/5.0 Chrome/126.0.0.0")
    r = client.delete("/api/me/devices/99999", headers=_auth(tok))
    assert r.status_code == 404
