"""Run30-E 分享链接访问码保护：access_code_hash 字段 + GET /share/{token} 访问码闸门 + PATCH 编辑。

覆盖验收点：
- 无码分享行为不变：不传 access_code 创建的分享直接返回流程视图，view_count 照常 +1
- 设码后无码访问 → 200 + {"need_code": true, "token_prefix": ...}（不计数）
- 错码 → 401（detail=访问码错误，不计数）
- 对码 → 200 正常返回脱敏流程视图（view_count +1）
- 编辑（PATCH）清除码后免码可读；PATCH 字段缺省 = 不改既有码
- PATCH 设置码：原本无码的分享设码后需要输码
- 明文不落库：库里只存 sha256；各响应不含 hash/明文，仅 has_access_code 布尔
- access_code >32 字符 → 422（创建与编辑一致）；空白 = 不设
- 存量库补列迁移不报错：旧 schema 无 access_code_hash → init_db 补列，旧分享（无码）行为不变
"""
from __future__ import annotations

import hashlib
import sqlite3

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


def _make_flow(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "Run30-E", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _share(client, token: str, flow_id: int, access_code: str | None = None) -> dict:
    body = {"access_code": access_code} if access_code is not None else None
    r = client.post(f"/api/flows/{flow_id}/share", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _access_code_hash_db(client, flow_id: int) -> str | None:
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        return row.access_code_hash


def test_no_code_share_behavior_unchanged(client):
    """无码分享：不传 access_code → 行为与 Run29-D 一致（直接返回流程，view_count +1）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "无码分享")
    r = client.post(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["has_access_code"] is False

    t = r.json()["token"]
    r = client.get(f"/share/{t}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "need_code" not in body
    assert body["name"] == "无码分享"
    assert body["view_count"] == 1  # 照常计数


def test_code_share_requires_code_need_code_marker(client):
    """设码后无码访问：200 + need_code 标记（含 token_prefix），不返回流程内容、不计数。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "设码分享")
    created = _share(client, token, fid, access_code="s3cr3t")
    assert created["has_access_code"] is True

    t = created["token"]
    r = client.get(f"/share/{t}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"need_code": True, "token_prefix": t[:8]}
    # 未输码不计数
    r = client.get(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.json()["view_count"] == 0


def test_code_share_wrong_code_401(client):
    """错码访问 → 401（不计数）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "错码分享")
    created = _share(client, token, fid, access_code="s3cr3t")
    t = created["token"]

    r = client.get(f"/share/{t}?code=wrong-code")
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "访问码错误"
    r = client.get(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.json()["view_count"] == 0


def test_code_share_correct_code_returns_flow(client):
    """对码访问 → 200 正常返回脱敏流程视图，view_count +1。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "对码分享")
    created = _share(client, token, fid, access_code="s3cr3t")
    t = created["token"]

    r = client.get(f"/share/{t}?code=s3cr3t")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "对码分享"
    assert body["view_count"] == 1
    # 再访问一次 → 2（成功查看才累加）
    r = client.get(f"/share/{t}?code=s3cr3t")
    assert r.json()["view_count"] == 2
    # 带首尾空白的码也能通过（与存储前 strip 对称）
    r = client.get(f"/share/{t}?code=%20s3cr3t%20")
    assert r.status_code == 200, r.text


def test_patch_clear_code_makes_share_public_again(client):
    """编辑（PATCH 显式空串）清除访问码 → 免码可读。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "清除码分享")
    created = _share(client, token, fid, access_code="s3cr3t")
    t = created["token"]
    assert client.get(f"/share/{t}?code=s3cr3t").status_code == 200

    r = client.patch(f"/api/flows/{fid}/share", json={"access_code": ""}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["has_access_code"] is False

    # 免码直接可读，且 hash 已清空
    r = client.get(f"/share/{t}")
    assert r.status_code == 200, r.text
    assert "need_code" not in r.json()
    assert _access_code_hash_db(client, fid) is None


def test_patch_missing_field_keeps_existing_code(client):
    """PATCH 字段缺省 = 不修改既有码（仍是 need_code 闸门）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "缺省不改码")
    created = _share(client, token, fid, access_code="s3cr3t")
    t = created["token"]

    r = client.patch(f"/api/flows/{fid}/share", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["has_access_code"] is True

    r = client.get(f"/share/{t}")
    assert r.status_code == 200
    assert r.json().get("need_code") is True
    # 旧码仍然有效
    assert client.get(f"/share/{t}?code=s3cr3t").status_code == 200


def test_patch_sets_code_on_previously_open_share(client):
    """编辑（PATCH 非空）给原本无码的分享设码 → 之后需要输码。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "补设码分享")
    created = _share(client, token, fid)  # 无码
    t = created["token"]
    assert client.get(f"/share/{t}").status_code == 200

    r = client.patch(f"/api/flows/{fid}/share", json={"access_code": "newcode1"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["has_access_code"] is True

    assert client.get(f"/share/{t}").json().get("need_code") is True
    assert client.get(f"/share/{t}?code=newcode1").status_code == 200


def test_plaintext_never_stored_or_returned(client):
    """明文不落库：DB 只存 sha256；创建/编辑/一览/详情响应不含 hash 与明文。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "明文不落库")
    created = _share(client, token, fid, access_code="plain-text-code-123")
    assert _access_code_hash_db(client, fid) == _hash("plain-text-code-123")

    # 创建响应不含明文/hash
    assert "access_code" not in created
    assert "access_code_hash" not in created
    # 详情与一览仅 has_access_code 布尔
    r = client.get(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.json()["has_access_code"] is True
    assert "access_code_hash" not in r.json()
    items = client.get("/api/shares", headers=_auth(token)).json()
    assert items[0]["has_access_code"] is True
    assert "access_code_hash" not in items[0]
    # 公开视图（带码访问成功）也不泄露
    r = client.get(f"/share/{created['token']}?code=plain-text-code-123")
    assert "access_code" not in r.json()


def test_access_code_too_long_422(client):
    """access_code >32 字符 → 422（创建与编辑一致）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "超长码")
    long_code = "x" * 33
    r = client.post(f"/api/flows/{fid}/share", json={"access_code": long_code}, headers=_auth(token))
    assert r.status_code == 422, r.text
    # 编辑同样 422
    _share(client, token, fid)
    r = client.patch(f"/api/flows/{fid}/share", json={"access_code": long_code}, headers=_auth(token))
    assert r.status_code == 422, r.text


def test_blank_access_code_means_not_set(client):
    """空白访问码 = 不设（创建时空白串 / 纯空白 / null 均无码）。"""
    token = _admin_token(client)
    for code in ("", "   ", None):
        fid = _make_flow(client, token, f"空白码{code!r}")
        body = {"access_code": code} if code is not None else {}
        r = client.post(f"/api/flows/{fid}/share", json=body, headers=_auth(token))
        assert r.status_code == 200, r.text
        assert r.json()["has_access_code"] is False, f"code={code!r}"
        t = r.json()["token"]
        r2 = client.get(f"/share/{t}")
        assert r2.status_code == 200 and "need_code" not in r2.json()


def test_view_count_only_counts_successful_views(client):
    """view_count 仅成功查看计数：未输码 need_code / 错码 401 均不计数。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "计数语义")
    created = _share(client, token, fid, access_code="s3cr3t")
    t = created["token"]

    client.get(f"/share/{t}")  # need_code
    client.get(f"/share/{t}?code=wrong")  # 401
    assert client.get(f"/api/flows/{fid}/share", headers=_auth(token)).json()["view_count"] == 0

    client.get(f"/share/{t}?code=s3cr3t")  # 成功
    assert client.get(f"/api/flows/{fid}/share", headers=_auth(token)).json()["view_count"] == 1


def test_legacy_db_migrates_access_code_hash(tmp_path, monkeypatch):
    """存量库（flow_shares 无 access_code_hash 列）init_db 补列不报错，旧无码分享行为不变。"""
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
    db_module.init_db()  # 不报错即通过

    from app.main import app

    client = TestClient(app)
    token = _admin_token(client)

    # 存量无码分享：行为不变，直接可读；补列后列存在且为 NULL
    r = client.get(f"/share/{token_raw}")
    assert r.status_code == 200, r.text
    assert "need_code" not in r.json()
    assert _access_code_hash_db(client, 1) is None
    # 存量分享可正常编辑设码（补列后字段可用）
    r = client.patch("/api/flows/1/share", json={"access_code": "legacycode"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["has_access_code"] is True
