"""Run29-D 分享链接访问统计：view_count 计数 + 列表/详情响应携带。

覆盖验收点：
- 成功查看 +1：公开视图首次访问后 view_count == 1，响应即携带（含本次）
- 多次查看累加：第 2 次访问后 == 2
- 404 不计数：无效 token / 归档流程 → 404 且计数不变
- 过期不计数：到期后访问 404 且计数不变（计数与过期语义独立，Run19-B 不冲突）
- 撤销后计数保留：撤销删记录，旧计数不迁移；重发分享从 0 重新计
- 非所有者 404：他人不可见 / 不可撤销（详情与撤销均 404），所有者计数不受影响
- 创建/重发分享不计数（新分享 view_count == 0）
- 存量库补列迁移：旧 schema 无 view_count → init_db 补列，存量行按 0 计
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _make_flow(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "Run29-D", "dsl": {"nodes": [], "edges": []}},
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


def _mine(client, token: str, flow_id: int) -> dict:
    items = _list_shares(client, token)
    match = [it for it in items if it["flow_id"] == flow_id]
    assert len(match) == 1, f"flow_id={flow_id} 应在分享一览中: {items}"
    return match[0]


def _view_count_db(client, flow_id: int) -> int:
    """直读库中 view_count（列表接口过滤过期分享时无法取值）。"""
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        return row.view_count or 0


def test_view_increments_and_accumulates(client):
    """成功查看 +1：首次 view_count == 1，二次 == 2；列表/详情/公开视图均携带。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "计数流程")
    share = _share(client, token, fid)

    # 首次访问：公开视图响应携带 view_count == 1（含本次）
    r = client.get(f"/share/{share['token']}")
    assert r.status_code == 200, r.text
    assert r.json()["view_count"] == 1

    # 二次访问累加
    r = client.get(f"/share/{share['token']}")
    assert r.status_code == 200
    assert r.json()["view_count"] == 2

    # 一览（/api/shares）与详情（/api/flows/{id}/share）同步
    assert _mine(client, token, fid)["view_count"] == 2
    r = client.get(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["view_count"] == 2


def test_invalid_token_404_not_counted(client):
    """无效 token → 404 不计数；后续正常访问计数不受影响。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "404流程")
    share = _share(client, token, fid)

    for _ in range(3):
        assert client.get("/share/not-a-real-token").status_code == 404
    assert _mine(client, token, fid)["view_count"] == 0

    client.get(f"/share/{share['token']}")
    assert _mine(client, token, fid)["view_count"] == 1


def test_archived_flow_404_not_counted(client):
    """归档流程分享 → 404 不计数（H6 语义）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "归档计数")
    share = _share(client, token, fid)
    assert client.get(f"/share/{share['token']}").status_code == 200

    r = client.patch(f"/api/flows/{fid}", json={"archived": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert client.get(f"/share/{share['token']}").status_code == 404
    # 计数停留在归档前（1），未因 404 增加
    assert _view_count_db(client, fid) == 1


def test_expired_share_404_not_counted(client):
    """过期分享 → 404 不计数（计数与过期独立，Run19-B 语义不冲突）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "过期计数")
    share = _share(client, token, fid)
    assert client.get(f"/share/{share['token']}").status_code == 200  # count=1

    # 直接把到期时间改到过去（等价于时间流逝）
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == fid).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    assert client.get(f"/share/{share['token']}").status_code == 404
    assert _view_count_db(client, fid) == 1  # 未增加


def test_revoke_then_reshare_resets_count(client):
    """撤销后计数保留（记录随撤销删除、旧计数不迁移）；重发分享从 0 重新计。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "撤销计数")
    share = _share(client, token, fid)
    client.get(f"/share/{share['token']}")
    client.get(f"/share/{share['token']}")
    assert _mine(client, token, fid)["view_count"] == 2

    # 撤销：旧链接立即 404，一览清空
    assert client.delete(f"/api/shares/{fid}", headers=_auth(token)).status_code == 204
    assert client.get(f"/share/{share['token']}").status_code == 404
    assert _list_shares(client, token) == []

    # 重发：新分享从 0 重新计（旧计数不迁移）
    share2 = _share(client, token, fid)
    assert _mine(client, token, fid)["view_count"] == 0
    assert client.get(f"/share/{share2['token']}").status_code == 200
    assert _mine(client, token, fid)["view_count"] == 1


def test_reshare_does_not_carry_count(client):
    """重发（替换）分享：新链接从 0 计，旧链接失效（创建/重发不影响新计数）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "重发计数")
    share1 = _share(client, token, fid)
    client.get(f"/share/{share1['token']}")
    client.get(f"/share/{share1['token']}")

    share2 = _share(client, token, fid)  # 重发替换
    assert client.get(f"/share/{share1['token']}").status_code == 404
    assert _mine(client, token, fid)["view_count"] == 0
    assert client.get(f"/share/{share2['token']}").status_code == 200
    assert _mine(client, token, fid)["view_count"] == 1


def test_non_owner_404_and_no_count_change(client):
    """非所有者：详情与撤销均 404（不泄露存在性），所有者计数不受影响。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    bob = _login(client, "bob", "pass123456")

    fid = _make_flow(client, admin, "管理员计数")
    share = _share(client, admin, fid)
    client.get(f"/share/{share['token']}")
    assert _mine(client, admin, fid)["view_count"] == 1

    # bob：列表不可见、详情 404、撤销 404
    assert _list_shares(client, bob) == []
    assert client.get(f"/api/flows/{fid}/share", headers=_auth(bob)).status_code == 404
    assert client.delete(f"/api/shares/{fid}", headers=_auth(bob)).status_code == 404

    # 所有者计数不受 bob 操作影响
    assert _mine(client, admin, fid)["view_count"] == 1


def test_legacy_db_migrates_view_count(tmp_path, monkeypatch):
    """存量库（flow_shares 无 view_count 列）init_db 后补列，存量行按 0 计，访问 +1。"""
    import hashlib
    import sqlite3

    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    token_raw = "legacy-token-0123456789"
    token_hash = hashlib.sha256(token_raw.encode()).hexdigest()
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
            nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
            created_at DATETIME
        );
        CREATE TABLE flows (
            id INTEGER PRIMARY KEY, name VARCHAR(128), description TEXT,
            dsl JSON, current_version VARCHAR(16), archived BOOLEAN, created_at DATETIME,
            updated_at DATETIME
        );
        CREATE TABLE flow_shares (
            id INTEGER PRIMARY KEY, flow_id INTEGER, token_hash VARCHAR(128) UNIQUE,
            token_prefix VARCHAR(16), expires_at DATETIME, created_by INTEGER, created_at DATETIME
        );
        """
    )
    conn.execute(
        "INSERT INTO flows (id, name, description, dsl, current_version, archived, created_at)"
        " VALUES (1, '存量分享', '', '{\"nodes\": [], \"edges\": []}', NULL, 0, '2026-08-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO flow_shares (flow_id, token_hash, token_prefix, expires_at, created_by, created_at)"
        " VALUES (1, ?, 'legacy-8', '2027-08-01 00:00:00', 1, '2026-08-01 00:00:00')",
        (token_hash,),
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
    token = _login(client, "admin", "admin123")

    # 存量行 view_count 补列后为 0；访问一次 → 1
    assert _mine(client, token, 1)["view_count"] == 0
    r = client.get(f"/share/{token_raw}")
    assert r.status_code == 200, r.text
    assert r.json()["view_count"] == 1
    assert _mine(client, token, 1)["view_count"] == 1
