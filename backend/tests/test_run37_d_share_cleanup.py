"""Run37-D 过期分享清理 + 最后访问时间：cleanup-expired 端点 + last_viewed_at 列。

覆盖验收点：
- POST /api/shares/cleanup-expired：删除当前用户全部过期分享 → {deleted: N}，
  记录物理删除、原公开链接 404；未鉴权 401
- 幂等：无过期分享 → {deleted: 0}；长期有效（expires_at=None）与未过期分享不受影响
- 访问码分享过期同样被清理（过期优先于访问码语义）
- 只清理本人创建的：他人过期分享不动
- 审计落库：action=share_cleanup 带 deleted 条数（deleted=0 也留痕）
- last_viewed_at：初始 NULL；成功查看后更新并与 view_count 同刻；响应/一览/详情携带
- 不更新路径：404（无效 token/过期）、未输码 need_code、错码 401 均不更新
- 存量库补列迁移：旧 schema 无 last_viewed_at → init_db 补列，存量行 NULL、查看后正常更新
"""
from __future__ import annotations

import hashlib
import sqlite3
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
        json={"name": name, "description": "Run37-D", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _share(client, token: str, flow_id: int, access_code: str | None = None) -> dict:
    body = {"access_code": access_code} if access_code is not None else None
    r = client.post(f"/api/flows/{flow_id}/share", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _list_shares(client, token: str) -> list:
    r = client.get("/api/shares", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _cleanup(client, token: str) -> dict:
    r = client.post("/api/shares/cleanup-expired", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _expire_share(client, flow_id: int) -> None:
    """直接把到期时间改到过去（等价于时间流逝）。"""
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()


def _share_row(client, flow_id: int) -> dict:
    """直读库中分享行（列表接口过滤过期分享时无法取值）。"""
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        return {
            "id": row.id,
            "last_viewed_at": row.last_viewed_at,
            "view_count": row.view_count or 0,
        }


def _audit_rows(client, action: str) -> list:
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.action == action)
            .order_by(AuditLog.id.asc())
            .all()
        )
        return [{"detail": r.detail, "resource_type": r.resource_type} for r in rows]


# ============ Run37-D 清理端点 ============


def test_cleanup_expired_deletes_and_counts(client):
    """过期分享清理：{deleted: 1}，DB 行删除，原公开链接 404，一览清理后不再高亮展示。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "过期清理")
    share = _share(client, token, fid)
    _expire_share(client, fid)

    # 清理前：过期分享以 remaining_days=0 高亮出现在一览（Run54-E 治理入口），公开链接 404
    items = _list_shares(client, token)
    assert [it["flow_id"] for it in items] == [fid]
    assert items[0]["remaining_days"] == 0
    assert client.get(f"/share/{share['token']}").status_code == 404

    assert _cleanup(client, token) == {"deleted": 1}

    # DB 行已物理删除（再查即抛 NoResultFound）
    from sqlalchemy.exc import NoResultFound

    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        n = db.query(FlowShare).filter(FlowShare.flow_id == fid).count()
    assert n == 0


def test_cleanup_keeps_active_and_permanent(client):
    """未过期与长期有效（expires_at=None）分享不受清理影响。"""
    token = _admin_token(client)
    f_active = _make_flow(client, token, "未过期")
    f_perm = _make_flow(client, token, "长期有效")
    f_exp = _make_flow(client, token, "要过期")

    s_active = _share(client, token, f_active)  # 默认 7 天，未过期
    # 长期有效：expires_days=0 → expires_at=None
    r = client.post(f"/api/flows/{f_perm}/share", json={"expires_days": 0}, headers=_auth(token))
    assert r.status_code == 200, r.text
    s_perm = r.json()
    s_exp = _share(client, token, f_exp)
    _expire_share(client, f_exp)

    assert _cleanup(client, token) == {"deleted": 1}

    # 未过期 + 长期有效仍在库、链接仍可用；一览两条（已过期的被清理，Run54-E 清理前本会高亮展示）
    assert client.get(f"/share/{s_active['token']}").status_code == 200
    assert client.get(f"/share/{s_perm['token']}").status_code == 200
    assert client.get(f"/share/{s_exp['token']}").status_code == 404
    assert {it["flow_id"] for it in _list_shares(client, token)} == {f_active, f_perm}


def test_cleanup_expired_access_code_share(client):
    """访问码分享过期同样被清理（过期优先，不因设码豁免）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "设码过期")
    share = _share(client, token, fid, access_code="s3cr3t")
    _expire_share(client, fid)

    assert _cleanup(client, token) == {"deleted": 1}
    assert client.get(f"/share/{share['token']}?code=s3cr3t").status_code == 404


def test_cleanup_only_own_shares(client):
    """只清理本人创建的：他人过期分享不动。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    bob = _login(client, "bob", "pass123456")

    f_admin = _make_flow(client, admin, "管理员过期")
    f_bob = _make_flow(client, bob, "bob过期")
    _share(client, admin, f_admin)
    _share(client, bob, f_bob)
    _expire_share(client, f_admin)
    _expire_share(client, f_bob)

    # admin 清理：只删自己的 1 条；bob 的过期分享仍在库
    assert _cleanup(client, admin) == {"deleted": 1}
    assert _share_row(client, f_bob)["id"] > 0
    # bob 再清理自己的
    assert _cleanup(client, bob) == {"deleted": 1}


def test_cleanup_idempotent_zero_and_audit(client):
    """无过期分享 → {deleted: 0}（幂等）；每次清理都落 share_cleanup 审计（deleted=0 也留痕）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "无过期")
    _share(client, token, fid)

    assert _cleanup(client, token) == {"deleted": 0}
    assert _cleanup(client, token) == {"deleted": 0}

    rows = _audit_rows(client, "share_cleanup")
    assert len(rows) == 2
    assert rows[0]["resource_type"] == "flow_share"
    assert rows[0]["detail"]["deleted"] == 0
    assert rows[1]["detail"]["deleted"] == 0


def test_cleanup_audit_records_deleted_count(client):
    """审计 detail 带实际删除条数。"""
    token = _admin_token(client)
    f1 = _make_flow(client, token, "过期一")
    f2 = _make_flow(client, token, "过期二")
    _share(client, token, f1)
    _share(client, token, f2)
    _expire_share(client, f1)
    _expire_share(client, f2)

    assert _cleanup(client, token) == {"deleted": 2}
    rows = _audit_rows(client, "share_cleanup")
    assert len(rows) == 1
    assert rows[0]["detail"]["deleted"] == 2


def test_cleanup_requires_auth(client):
    """未鉴权 → 401。"""
    r = client.post("/api/shares/cleanup-expired")
    assert r.status_code == 401


# ============ Run37-D last_viewed_at ============


def _as_utc(iso: str | None) -> datetime | None:
    """ISO 串 → aware UTC datetime（SQLite 读回 naive 视为 UTC，与 is_expired 同口径）。"""
    if iso is None:
        return None
    d = datetime.fromisoformat(iso)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def test_last_viewed_at_updates_on_view(client):
    """初始 NULL；成功查看后更新（与 view_count 同刻）；公开视图/一览/详情均携带。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "最后访问")
    share = _share(client, token, fid)

    # 创建后：一览 last_viewed_at 为 None
    assert _list_shares(client, token)[0]["last_viewed_at"] is None
    assert _share_row(client, fid)["last_viewed_at"] is None

    # 首次成功查看：响应携带 last_viewed_at，一览/详情同步
    r = client.get(f"/share/{share['token']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["view_count"] == 1
    assert body["last_viewed_at"] is not None
    lv1 = _as_utc(body["last_viewed_at"])

    item = _list_shares(client, token)[0]
    assert _as_utc(item["last_viewed_at"]) == lv1
    assert _share_row(client, fid)["last_viewed_at"] is not None

    r = client.get(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _as_utc(r.json()["last_viewed_at"]) == lv1

    # 再次查看：时间更新（不早于上次）
    r = client.get(f"/share/{share['token']}")
    assert r.status_code == 200
    lv2 = _as_utc(r.json()["last_viewed_at"])
    assert lv2 is not None and lv1 is not None and lv2 >= lv1


def test_last_viewed_at_not_updated_on_failures(client):
    """404（无效 token/过期）与访问码未过（need_code/错码）均不更新 last_viewed_at。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "失败不更新")
    share = _share(client, token, fid, access_code="s3cr3t")

    # 未输码 → need_code，不更新
    assert client.get(f"/share/{share['token']}").status_code == 200  # need_code
    assert _share_row(client, fid)["last_viewed_at"] is None
    # 错码 → 401，不更新
    assert client.get(f"/share/{share['token']}?code=wrong").status_code == 401
    assert _share_row(client, fid)["last_viewed_at"] is None
    # 无效 token → 404，不更新
    assert client.get("/share/not-a-real-token").status_code == 404
    assert _share_row(client, fid)["last_viewed_at"] is None

    # 对码成功查看 → 更新
    r = client.get(f"/share/{share['token']}?code=s3cr3t")
    assert r.status_code == 200, r.text
    assert r.json()["last_viewed_at"] is not None

    # 过期后 → 404，不更新（停留在过期前的值）
    last = _share_row(client, fid)["last_viewed_at"]
    _expire_share(client, fid)
    assert client.get(f"/share/{share['token']}?code=s3cr3t").status_code == 404
    assert _share_row(client, fid)["last_viewed_at"] == last


def test_reshare_resets_last_viewed_at(client):
    """重发分享：新记录 last_viewed_at 从 NULL 重新计（旧值不迁移）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "重发重置")
    s1 = _share(client, token, fid)
    client.get(f"/share/{s1['token']}")
    assert _list_shares(client, token)[0]["last_viewed_at"] is not None

    s2 = _share(client, token, fid)  # 重发替换
    assert _list_shares(client, token)[0]["last_viewed_at"] is None
    assert client.get(f"/share/{s2['token']}").status_code == 200
    assert _list_shares(client, token)[0]["last_viewed_at"] is not None


def test_legacy_db_migrates_last_viewed_at(tmp_path, monkeypatch):
    """存量库（flow_shares 无 last_viewed_at 列）init_db 后补列：存量行 NULL，查看后正常更新。"""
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
            token_prefix VARCHAR(16), expires_at DATETIME, created_by INTEGER, created_at DATETIME,
            view_count INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    conn.execute(
        "INSERT INTO flows (id, name, description, dsl, current_version, archived, created_at)"
        " VALUES (1, '存量分享', '', '{\"nodes\": [], \"edges\": []}', NULL, 0, '2026-08-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO flow_shares (flow_id, token_hash, token_prefix, expires_at, created_by, created_at, view_count)"
        " VALUES (1, ?, 'legacy-8', '2027-08-01 00:00:00', 1, '2026-08-01 00:00:00', 3)",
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

    # 存量行补列后 last_viewed_at 为 NULL（不回填）
    item = [it for it in _list_shares(client, token) if it["flow_id"] == 1][0]
    assert item["last_viewed_at"] is None
    assert item["view_count"] == 3

    # 查看一次：正常更新（存量行升级后统计不丢）
    r = client.get(f"/share/{token_raw}")
    assert r.status_code == 200, r.text
    assert r.json()["view_count"] == 4
    assert r.json()["last_viewed_at"] is not None
