"""表单 PWA 端点测试（Run65 P8-1）。

覆盖：GET /form/{token}/manifest.webmanifest + GET /form/{token}/sw.js。
TestClient + 临时 SQLite（与 test_form_qrcode 同款 fixture），验证 JSON 结构、
SW 缓存策略、POST 排除与 404 语义（≥4 用例）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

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


def _login(client: TestClient, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _published_form_with_share(client: TestClient) -> tuple[int, str]:
    """建表单 → 发布 → 创建分享链接，返回 (form_id, share_token)。"""
    token = _login(client)
    r = client.post("/api/forms", json={
        "name": "pwa_test", "title": "PWA测试表单", "description": "PWA 端点测试表单",
        "definition": {"fields": [{"id": "f1", "type": "text", "label": "姓名"}],
                       "layout": {"columns": 1, "submit_text": "提交"}},
    }, headers=_auth(token))
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    r = client.post(f"/api/forms/{fid}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    # 分享创建端点：POST /api/forms/{id}/share（响应直接携带明文 token）
    r = client.post(f"/api/forms/{fid}/share", json={}, headers=_auth(token))
    assert r.status_code == 201, r.text
    share_token = r.json()["token"]
    assert share_token, f"分享响应缺少 token: {r.json()}"
    return fid, share_token


# ── GET /form/{token}/manifest.webmanifest ──


def test_manifest_success_structure(client: TestClient):
    """已发布表单返回 manifest，字段结构完整。"""
    _, token = _published_form_with_share(client)

    resp = client.get(f"/form/{token}/manifest.webmanifest")
    assert resp.status_code == 200
    assert "application/manifest+json" in resp.headers["content-type"]

    data = json.loads(resp.content.decode("utf-8"))
    assert data["name"] == "PWA测试表单"
    assert len(data["short_name"]) <= 12
    assert data["start_url"] == f"/form/{token}?source=pwa"
    assert data["scope"] == f"/form/{token}/"
    assert data["display"] == "standalone"
    assert isinstance(data["background_color"], str) and data["background_color"].startswith("#")
    assert isinstance(data["theme_color"], str) and data["theme_color"].startswith("#")

    icons = data["icons"]
    assert [i["sizes"] for i in icons] == ["192x192", "512x512"]
    for icon in icons:
        assert icon["type"] == "image/png"
        assert icon["src"].startswith("data:image/png;base64,")


def test_manifest_icon_cached_across_requests(client: TestClient):
    """同一 token 重复请求返回字节一致的图标（内存缓存生效）。"""
    _, token = _published_form_with_share(client)

    first = client.get(f"/form/{token}/manifest.webmanifest").json()["icons"]
    second = client.get(f"/form/{token}/manifest.webmanifest").json()["icons"]
    assert first == second


def test_manifest_invalid_token_404(client: TestClient):
    """无效 token 返回 404。"""
    resp = client.get("/form/nonexistent_token_123/manifest.webmanifest")
    assert resp.status_code == 404


def test_manifest_unpublished_404(client: TestClient):
    """未发布（草稿）表单的 manifest 返回 404，不泄露存在性。"""
    token = _login(client)
    r = client.post("/api/forms", json={
        "name": "pwa_draft", "title": "未发布表单",
        "definition": {"fields": [{"id": "f1", "type": "text", "label": "姓名"}],
                       "layout": {"columns": 1}},
    }, headers=_auth(token))
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    r = client.post(f"/api/forms/{fid}/share", json={}, headers=_auth(token))
    assert r.status_code == 201, r.text
    share_token = r.json()["token"]

    resp = client.get(f"/form/{share_token}/manifest.webmanifest")
    assert resp.status_code == 404


# ── GET /form/{token}/sw.js ──


def test_sw_success_content_and_headers(client: TestClient):
    """已发布表单返回 SW JS，Content-Type 正确且包含关键策略。"""
    _, token = _published_form_with_share(client)

    resp = client.get(f"/form/{token}/sw.js")
    assert resp.status_code == 200
    assert "application/javascript" in resp.headers["content-type"]

    js = resp.text
    # 表单定义请求 network-first（fetch 优先 + 失败回退缓存）
    assert "fetch(request).then" in js and "caches.match(request)" in js
    # 静态资源 cache-first
    assert "caches.match(request).then(function (cached)" in js
    # token 与版本号内嵌进缓存名
    assert f"form-{token}-v1" in js
    # 表单定义 URL 内嵌
    assert json.dumps(f"/form/{token}") in js


def test_sw_post_never_intercepted(client: TestClient):
    """SW 源码层面排除一切非 GET：提交/上传写请求不拦截、不缓存。"""
    _, token = _published_form_with_share(client)

    js = client.get(f"/form/{token}/sw.js").text
    fetch_handler = js[js.index("addEventListener('fetch'"):]
    # 方法守卫在第一个 respondWith 之前：非 GET 直接 return（放行网络）
    guard_pos = fetch_handler.index("request.method !== 'GET'")
    respond_pos = fetch_handler.index("respondWith")
    assert guard_pos < respond_pos
    # 全文件不出现对提交路径的任何处理
    assert "/responses" not in js


def test_sw_expired_share_404(client: TestClient):
    """过期分享链接的 sw.js 返回 404。"""
    from app.models.forms import FormShare
    from app.share import hash_token

    _, token = _published_form_with_share(client)

    # 精确过期当前 token 对应的分享行（publish 会自动生成一条默认分享，不能动它）
    from app import db as db_module

    with db_module.SessionLocal() as session:
        share = (
            session.query(FormShare)
            .filter(FormShare.token_hash == hash_token(token))
            .one()
        )
        share.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        session.commit()

    resp = client.get(f"/form/{token}/sw.js")
    assert resp.status_code == 404
