"""离线填写幂等提交测试（Run65 P8-2）。

覆盖：POST /form/{token}/responses 的 X-Idempotency-Key 幂等语义。
- 首次携带 key 提交 → 201 新建
- 同 key 重放 → 200 返回首次 id，不重复计数
- 不同 key → 各自新建
- 不带 key 提交 → 行为完全不变（201），且 client_nonce 为 NULL

TestClient + 临时 SQLite（与 test_form_pwa 同款 fixture）。
"""
from __future__ import annotations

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


def _published_share_token(client: TestClient) -> str:
    """建表单 → 发布 → 创建分享链接，返回 share_token。"""
    token = _login(client)
    r = client.post("/api/forms", json={
        "name": "offline_test", "title": "离线测试表单", "description": "P8-2 幂等测试",
        "definition": {"fields": [{"id": "f1", "type": "text", "label": "姓名"}],
                       "layout": {"columns": 1, "submit_text": "提交"}},
    }, headers=_auth(token))
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    r = client.post(f"/api/forms/{fid}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/forms/{fid}/share", json={}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["token"]


_ANSWERS = {"f1": "张三"}


def test_first_submit_with_key_returns_201(client: TestClient):
    """首次携带 X-Idempotency-Key 提交：正常 201 新建。"""
    token = _published_share_token(client)
    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-aaa"},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert isinstance(data["id"], int)
    assert "created_at" in data


def test_replay_same_key_returns_original_id_and_no_duplicate(client: TestClient):
    """同 key 重放：返回首次结果（200 + 原 id），回复数不重复增长。"""
    token = _published_share_token(client)

    first = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-bbb"},
    )
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]

    replay = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-bbb"},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == first_id
    assert replay.json()["created_at"] == first.json()["created_at"]

    # 回复列表只有一条（不重复计数）
    admin = _login(client)
    listing = client.get("/api/forms", headers=_auth(admin))
    items = listing.json().get("items", [])
    target = next(f for f in items if f.get("name") == "offline_test")
    detail = client.get(f"/api/forms/{target['id']}", headers=_auth(admin))
    assert detail.status_code == 200, detail.text
    assert detail.json().get("response_count") == 1

    # 第三次重放仍返回原 id
    again = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-bbb"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first_id


def test_different_keys_create_separate_responses(client: TestClient):
    """不同 key 视为不同提交：各自 201 新建，互不去重。"""
    token = _published_share_token(client)
    r1 = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-ccc"},
    )
    r2 = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-ddd"},
    )
    assert r1.status_code == 201, r1.text
    assert r2.status_code == 201, r2.text
    assert r1.json()["id"] != r2.json()["id"]

    # 管理端视角共两条
    admin = _login(client)
    listing = client.get("/api/forms", headers=_auth(admin))
    items = listing.json().get("items", [])
    target = next(f for f in items if f.get("name") == "offline_test")
    detail = client.get(f"/api/forms/{target['id']}", headers=_auth(admin))
    assert detail.json().get("response_count") == 2


def test_no_key_behavior_unchanged(client: TestClient):
    """不带 key 提交：行为与旧版完全一致（201），client_nonce 为 NULL。"""
    token = _published_share_token(client)
    resp = client.post(f"/form/{token}/responses", json={"answers": _ANSWERS})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert isinstance(body["id"], int)

    # 落库核验：无 key 时 client_nonce 保持 NULL（存量行为零变化）
    from app.db import SessionLocal
    from app.models.forms import FormResponse

    db = SessionLocal()
    try:
        rec = db.query(FormResponse).filter(FormResponse.id == body["id"]).first()
        assert rec is not None
        assert rec.client_nonce is None
    finally:
        db.close()


def test_idempotent_replay_skips_webhook_and_sse(client: TestClient):
    """重放命中时短路返回，不触发 Webhook/SSE 副作用（直接核验仅一条落库）。"""
    token = _published_share_token(client)

    first = client.post(
        f"/form/{token}/responses",
        json={"answers": _ANSWERS},
        headers={"X-Idempotency-Key": "nonce-eee"},
    )
    assert first.status_code == 201
    for _ in range(3):
        replay = client.post(
            f"/form/{token}/responses",
            json={"answers": _ANSWERS},
            headers={"X-Idempotency-Key": "nonce-eee"},
        )
        assert replay.status_code == 200
        assert replay.json()["id"] == first.json()["id"]

    from app.db import SessionLocal
    from app.models.forms import FormResponse

    db = SessionLocal()
    try:
        rows = (
            db.query(FormResponse)
            .filter(FormResponse.client_nonce == "nonce-eee")
            .all()
        )
        assert len(rows) == 1
        assert rows[0].client_nonce == "nonce-eee"
    finally:
        db.close()
