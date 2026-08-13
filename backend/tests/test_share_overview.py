"""H5 分享链接管理：全部活跃分享一览 + 一键撤销。

覆盖验收点：
- 建两个分享 → GET /api/shares 两条（flow_name / token_prefix / expires_at / remaining_days / created_at）
- 撤销一个 → 列表一条，且原公开链接 404
- 已过期分享不出现在列表
- 仅本人创建的分享（他人分享不可见；无权限撤销他人分享 → 404）
- DELETE /api/shares/{flow_id} 幂等（无分享也 204）
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _make_flow(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "H5 冒烟", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _share(client, token: str, flow_id: int) -> dict:
    r = client.post(f"/api/flows/{flow_id}/share", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _list_shares(client, token: str) -> list:
    r = client.get("/api/shares", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def test_share_overview_flow(client):
    """建两个分享 → 列表两条 → 撤销一个 → 列表一条 → 原链接 404。"""
    token = _admin_token(client)
    f1 = _make_flow(client, token, "流程一")
    f2 = _make_flow(client, token, "流程二")

    s1 = _share(client, token, f1)
    s2 = _share(client, token, f2)
    assert s1["token"] != s2["token"]

    items = _list_shares(client, token)
    assert len(items) == 2
    by_id = {it["flow_id"]: it for it in items}
    assert set(by_id) == {f1, f2}
    for it in items:
        assert it["flow_name"] in ("流程一", "流程二")
        assert len(it["token_prefix"]) == 8
        assert it["expires_at"] is not None
        assert it["created_at"] is not None
        assert 1 <= it["remaining_days"] <= 7  # 默认 7 天，向上取整后仍为 7 或略减

    # 撤销一个：列表剩一条，原公开链接立即 404
    r = client.delete(f"/api/shares/{f1}", headers=_auth(token))
    assert r.status_code == 204
    items = _list_shares(client, token)
    assert [it["flow_id"] for it in items] == [f2]
    assert client.get(f"/share/{s1['token']}").status_code == 404
    assert client.get(f"/share/{s2['token']}").status_code == 200


def test_share_overview_shows_expired(client):
    """过期分享以 remaining_days=0 高亮出现在一览（Run54-E 治理入口；公开链接仍 404）。"""
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "过期流程")
    share = _share(client, token, flow_id)

    # 直接把到期时间改到过去（等价于时间流逝）
    from datetime import datetime, timedelta, timezone

    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    # Run54-E：过期分享不再隐藏，原样返回（前端橙色「已过期」高亮，可勾选批量撤销/一键清理）
    items = _list_shares(client, token)
    assert [it["flow_id"] for it in items] == [flow_id]
    assert items[0]["remaining_days"] == 0
    # 记录仍在（未清理），公开链接 404
    assert client.get(f"/share/{share['token']}").status_code == 404


def test_share_overview_only_own(client):
    """仅本人创建的分享：他人列表看不到、也不能撤销。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    bob = _login(client, "bob", "pass123456")

    alice_flow = _make_flow(client, admin, "管理员的流程")
    _share(client, admin, alice_flow)

    # bob 列表为空
    assert _list_shares(client, bob) == []
    # bob 撤销管理员的分享 → 404（不泄露存在性）
    assert client.delete(f"/api/shares/{alice_flow}", headers=_auth(bob)).status_code == 404
    # 管理员自己的列表仍有 1 条
    assert len(_list_shares(client, admin)) == 1


def test_share_overview_archive_hidden(client):
    """流程归档后其分享不再出现在一览（公开链接同样 404）。"""
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "归档流程")
    share = _share(client, token, flow_id)

    r = client.patch(
        f"/api/flows/{flow_id}",
        json={"archived": True},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text

    assert _list_shares(client, token) == []
    assert client.get(f"/share/{share['token']}").status_code == 404


def test_share_overview_revoke_idempotent(client):
    """无分享时 DELETE /api/shares/{flow_id} 仍 204（幂等）。"""
    token = _admin_token(client)
    flow_id = _make_flow(client, token, "无分享流程")
    assert client.delete(f"/api/shares/{flow_id}", headers=_auth(token)).status_code == 204
    assert client.delete(f"/api/shares/{flow_id}", headers=_auth(token)).status_code == 204
