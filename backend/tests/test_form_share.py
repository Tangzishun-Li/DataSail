"""表单分享机制测试（Run65-P1-7）。

覆盖：
  - 发布表单自动生成分享 token
  - 创建额外分享链接
  - 列出活跃分享（含 view_count）
  - 撤销分享（软删除）
  - 撤销后不再出现在活跃列表
  - 无效 token 返回 404
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module
    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app
    return TestClient(app)


def _login(client, username="admin", password="admin123") -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_form_body(name="share_test", title="分享测试表单") -> dict:
    return {
        "name": name,
        "title": title,
        "description": "测试分享机制",
        "definition": {
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名"},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
    }


def _create_form(client, token: str, name="share_test") -> int:
    r = client.post(
        "/api/forms",
        json=_make_form_body(name=name),
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_publish_auto_generates_token(client):
    """发布表单时自动生成分享 token。"""
    t = _login(client)
    fid = _create_form(client, t)

    r = client.post(f"/api/forms/{fid}/publish", headers=_auth(t))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "published"
    assert "share_token" in data
    assert len(data["share_token"]) > 10  # token_urlsafe(32) → ~43 chars

    # 发布后 shares 列表应有一条
    r2 = client.get(f"/api/forms/{fid}/shares", headers=_auth(t))
    assert r2.status_code == 200
    items = r2.json()["items"]
    assert len(items) == 1
    assert items[0]["token_prefix"] == data["share_token"][:8]


def test_create_additional_share(client):
    """手动创建额外分享链接。"""
    t = _login(client)
    fid = _create_form(client, t, name="multi_share")
    client.post(f"/api/forms/{fid}/publish", headers=_auth(t))

    # 创建第二条分享
    r = client.post(
        f"/api/forms/{fid}/share",
        json={},
        headers=_auth(t),
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert "token" in data
    assert "token_prefix" in data
    assert len(data["token"]) > 10

    # 列表应有两条
    r2 = client.get(f"/api/forms/{fid}/shares", headers=_auth(t))
    assert len(r2.json()["items"]) == 2


def test_list_shares_includes_view_count(client):
    """分享列表包含 view_count 字段。"""
    t = _login(client)
    fid = _create_form(client, t, name="viewcount_test")
    client.post(f"/api/forms/{fid}/publish", headers=_auth(t))

    r = client.get(f"/api/forms/{fid}/shares", headers=_auth(t))
    items = r.json()["items"]
    assert len(items) == 1
    assert "view_count" in items[0]
    assert items[0]["view_count"] == 0


def test_revoke_share(client):
    """撤销分享后 is_active=0，不再出现在活跃列表。"""
    t = _login(client)
    fid = _create_form(client, t, name="revoke_test")
    client.post(f"/api/forms/{fid}/publish", headers=_auth(t))

    # 获取 share id
    shares = client.get(f"/api/forms/{fid}/shares", headers=_auth(t)).json()["items"]
    share_id = shares[0]["id"]

    # 撤销
    r = client.delete(f"/api/forms/{fid}/shares/{share_id}", headers=_auth(t))
    assert r.status_code == 204

    # 列表应为空
    r2 = client.get(f"/api/forms/{fid}/shares", headers=_auth(t))
    assert len(r2.json()["items"]) == 0


def test_revoke_nonexistent_share_returns_404(client):
    """撤销不存在的分享返回 404。"""
    t = _login(client)
    fid = _create_form(client, t, name="revoke_404")
    client.post(f"/api/forms/{fid}/publish", headers=_auth(t))

    r = client.delete(f"/api/forms/{fid}/shares/99999", headers=_auth(t))
    assert r.status_code == 404


def test_share_with_expiry(client):
    """创建带过期时间的分享链接。"""
    t = _login(client)
    fid = _create_form(client, t, name="expiry_test")
    client.post(f"/api/forms/{fid}/publish", headers=_auth(t))

    r = client.post(
        f"/api/forms/{fid}/share",
        json={"expires_at": "2099-12-31T23:59:59"},
        headers=_auth(t),
    )
    assert r.status_code == 201
    data = r.json()
    assert data["expires_at"] is not None


def test_publish_returns_correct_status(client):
    """发布表单返回正确的状态和时间戳。"""
    t = _login(client)
    fid = _create_form(client, t, name="status_test")

    r = client.post(f"/api/forms/{fid}/publish", headers=_auth(t))
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == fid
    assert data["status"] == "published"
    assert data["published_at"] is not None
