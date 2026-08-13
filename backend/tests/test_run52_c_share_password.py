"""Run52-C 分享链接密码保护：公开链接加锁，敏感流程只给知道密码的人。

覆盖验收点：
- 无密码分享行为不变（直出 + 计数 + 列表无密码字段）
- 设密码后公开访问 403 {code: password_required}（未带密码头，不计数）
- 密码错误 401；GET 携带 X-Share-Password 正确头 → 200 且计数
- POST /share/{token}/verify：正确 200 {ok:true} / 错误 401 / 缺省 403 / 无效 token 404 / 过期 404
- 列表 / shareInfo / create 响应永不返回 password_hash；DB 只存 PBKDF2 哈希
- 审计 detail 只记 has_password 布尔（password_set），不记值
- 存量库迁移补列后旧分享（无密码）仍可直接访问
- 密码长度校验 4-128 → 422；PATCH 设置/清除密码
- run 端点密码闸门：未带 403 / 错误 401 / 正确通过后进入执行链
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

_PW_HASH_RE = re.compile(r"^[0-9a-f]{32}\$[0-9a-f]{64}$")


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


def _make_flow(client, token: str, name: str = "密码保护冒烟") -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "Run52-C", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _share(client, token: str, fid: int, password: str | None = None, days: int = 7):
    body: dict = {"expires_days": days}
    if password is not None:
        body["password"] = password
    r = client.post(f"/api/flows/{fid}/share", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def test_no_password_share_unchanged(client):
    """无密码分享：行为完全不变——响应/列表无密码字段，公开直出并计数。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = _share(client, token, fid)
    assert r["has_password"] is False
    assert "password_hash" not in r
    tok = r["token"]
    # 公开直出（无任何闸门）
    assert client.get(f"/share/{tok}").status_code == 200
    # 一览条目：has_password=False 且无 password_hash
    st, items = client.get("/api/shares", headers=_auth(token)), None
    items = st.json()
    assert st.status_code == 200
    assert items[0]["has_password"] is False
    assert "password_hash" not in items[0]
    # shareInfo 同样无密码字段
    info = client.get(f"/api/flows/{fid}/share", headers=_auth(token)).json()
    assert info["has_password"] is False
    assert "password_hash" not in info


def test_password_share_public_403_password_required(client):
    """设密码后：未带密码 → 403 {code: password_required}，且不计数。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = _share(client, token, fid, password="s3cret-pw")
    assert r["has_password"] is True
    tok = r["token"]
    res = client.get(f"/share/{tok}")
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "password_required"
    # 错误密码 → 401（不计数）
    res = client.get(f"/share/{tok}", headers={"X-Share-Password": "wrong-password"})
    assert res.status_code == 401
    assert "密码错误" in res.json()["detail"]
    # 未解锁不计数：一览 view_count 仍 0
    items = client.get("/api/shares", headers=_auth(token)).json()
    assert items[0]["view_count"] == 0


def test_get_with_correct_password_header_200(client):
    """携带正确 X-Share-Password 头 → 200 直出，view_count +1（成功查看才计数）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    tok = _share(client, token, fid, password="s3cret-pw")["token"]
    res = client.get(f"/share/{tok}", headers={"X-Share-Password": "s3cret-pw"})
    assert res.status_code == 200
    assert res.json()["name"] == "密码保护冒烟"
    items = client.get("/api/shares", headers=_auth(token)).json()
    assert items[0]["view_count"] == 1


def test_verify_endpoint_ok_wrong_missing(client):
    """POST /share/{token}/verify：正确 200 {ok:true}；错误 401；缺省/非字符串 403。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    tok = _share(client, token, fid, password="s3cret-pw")["token"]
    assert client.post(f"/share/{tok}/verify", json={"password": "s3cret-pw"}).json() == {"ok": True}
    r = client.post(f"/share/{tok}/verify", json={"password": "bad"})
    assert r.status_code == 401
    r = client.post(f"/share/{tok}/verify", json={})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "password_required"
    r = client.post(f"/share/{tok}/verify", json={"password": 123})
    assert r.status_code == 403
    # 无密码分享 verify 也放行（ok:true，幂等无害）
    tok2 = _share(client, token, _make_flow(client, token), password=None)["token"]
    assert client.post(f"/share/{tok2}/verify", json={"password": "whatever"}).json() == {"ok": True}


def test_verify_nonexistent_and_expired_404(client):
    """越权防护：无效 token / 已过期分享的 verify → 404（不泄露链接有效性）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    tok = _share(client, token, fid, password="s3cret-pw")["token"]
    assert client.post("/share/nonexistent-token-abc/verify", json={"password": "x"}).status_code == 404
    # 直接改库把分享置为已过期 → 404（与 GET 同一语义）
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as s:
        sh = s.query(FlowShare).filter(FlowShare.flow_id == fid).one()
        sh.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        s.commit()
    r = client.post(f"/share/{tok}/verify", json={"password": "s3cret-pw"})
    assert r.status_code == 404
    assert client.get(f"/share/{tok}", headers={"X-Share-Password": "s3cret-pw"}).status_code == 404


def test_db_stores_hash_not_plaintext(client):
    """库中只存 PBKDF2 哈希（salt$hexdigest），绝不存明文；任何响应无 password_hash。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = _share(client, token, fid, password="s3cret-pw")
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as s:
        sh = s.query(FlowShare).filter(FlowShare.flow_id == fid).one()
        assert sh.password_hash is not None
        assert sh.password_hash != "s3cret-pw"
        assert _PW_HASH_RE.match(sh.password_hash), f"非 PBKDF2 哈希格式: {sh.password_hash[:20]}…"
    # 一览 / shareInfo / create 响应均无 password_hash 键
    assert "password_hash" not in r
    for resp in (
        client.get("/api/shares", headers=_auth(token)),
        client.get(f"/api/flows/{fid}/share", headers=_auth(token)),
    ):
        body = resp.json()
        assert "password_hash" not in body if isinstance(body, dict) else all(
            "password_hash" not in it for it in body
        )


def test_audit_records_password_set_bool_only(client):
    """审计 detail 记 password_set 布尔，不记值（明文/哈希均不落审计）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    _share(client, token, fid, password="s3cret-pw")
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as s:
        rows = s.query(AuditLog).filter(AuditLog.action == "share_create").all()
        assert len(rows) == 1
        d = rows[0].detail
        assert d["password_set"] is True
        assert "password" not in d  # 不落值
    # PATCH 设置密码 → share_edit_password 审计同样只记布尔
    fid2 = _make_flow(client, token)
    _share(client, token, fid2, password=None)
    r = client.patch(f"/api/flows/{fid2}/share", json={"password": "new-secret"}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["has_password"] is True
    with db_module.SessionLocal() as s:
        rows = s.query(AuditLog).filter(AuditLog.action == "share_edit_password").all()
        assert len(rows) == 1
        assert rows[0].detail["password_set"] is True
        assert "password" not in rows[0].detail


def test_password_length_validation_422(client):
    """密码长度校验：<4 或 >128 → 422；4/128 边界合法；空串 = 不设密码。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    for bad in ("abc", "a" * 129):
        r = client.post(f"/api/flows/{fid}/share", json={"password": bad}, headers=_auth(token))
        assert r.status_code == 422, f"password len={len(bad)} 应 422，实际 {r.status_code}: {r.text}"
    for ok_len in (4, 128):
        fid2 = _make_flow(client, token)
        r = _share(client, token, fid2, password="x" * ok_len)
        assert r["has_password"] is True
    # 空串 = 无密码
    fid3 = _make_flow(client, token)
    assert _share(client, token, fid3, password="").get("has_password") is False
    # PATCH 非法长度同样 422
    fid4 = _make_flow(client, token)
    _share(client, token, fid4, password=None)
    r = client.patch(f"/api/flows/{fid4}/share", json={"password": "ab"}, headers=_auth(token))
    assert r.status_code == 422


def test_patch_set_and_clear_password(client):
    """PATCH：设置密码后公开访问需密码；显式空串清除 → 恢复免密直出。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    tok = _share(client, token, fid, password=None)["token"]
    assert client.get(f"/share/{tok}").status_code == 200
    r = client.patch(f"/api/flows/{fid}/share", json={"password": "s3cret-pw"}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["has_password"] is True
    assert client.get(f"/share/{tok}").status_code == 403
    assert client.get(f"/share/{tok}", headers={"X-Share-Password": "s3cret-pw"}).status_code == 200
    # 显式空串 = 清除
    r = client.patch(f"/api/flows/{fid}/share", json={"password": ""}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["has_password"] is False
    assert client.get(f"/share/{tok}").status_code == 200


def test_run_endpoint_password_gate(client):
    """run 端点密码闸门：未带 403 password_required / 错误 401 / 正确通过后进入执行链（409 未发布）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    tok = _share(client, token, fid, password="s3cret-pw")["token"]
    body = {"params": {}}
    r = client.post(f"/share/{tok}/run", json=body)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "password_required"
    r = client.post(f"/share/{tok}/run", json={**body, "password": "wrong"})
    assert r.status_code == 401
    # 密码正确 → 闸门通过 → 该流程未发布 → 409（而非 403/401，证明密码闸门已放行）
    r = client.post(f"/share/{tok}/run", json={**body, "password": "s3cret-pw"})
    assert r.status_code == 409
    # 非字符串 password → 422
    r = client.post(f"/share/{tok}/run", json={**body, "password": 123})
    assert r.status_code == 422


def test_migration_backfills_column_and_old_share_accessible(client, tmp_path):
    """存量库迁移：flow_shares 缺 password_hash 列时 _MIGRATE_COLUMNS 补列，旧分享无密码可直接访问。"""
    from app import db as db_module

    token = _admin_token(client)
    fid = _make_flow(client, token)
    tok = _share(client, token, fid, password=None)["token"]
    # 模拟存量库（旧版 schema 无 password_hash 列）
    with db_module.engine.begin() as conn:
        conn.execute(text("ALTER TABLE flow_shares DROP COLUMN password_hash"))
    # 升级后 init_db 的补列路径（幂等）
    db_module._migrate_columns()
    with db_module.engine.connect() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(flow_shares)"))}
    assert "password_hash" in cols, f"补列失败，现有列: {sorted(cols)}"
    # 旧分享（无密码）迁移后仍可直接访问，行为不变
    assert client.get(f"/share/{tok}").status_code == 200
    # 新分享可正常设密码
    fid2 = _make_flow(client, token)
    assert _share(client, token, fid2, password="s3cret-pw")["has_password"] is True
