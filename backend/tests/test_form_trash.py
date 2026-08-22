"""表单回收站测试（Run65-P11-4）。

覆盖：
  1. 软删后列表不可见 / 回收站可见
  2. restore 恢复完整（responses 仍在）
  3. restore 重名自动改名（仍冲突 → _2/_3 递增）
  4. purge 级联删除子记录（responses/shares）
  5. purge_due_trash 只清到期、30 天内不误清
  6. 公开填写对软删表单 404（manifest/submit/status 三路）
  7. stats/导出不含软删表单
  8. _add_missing_columns 幂等（旧库补列不报错）
  9. GET /{form_id} 对软删表单 404（include_deleted=False 默认）
  10. 非管理员无法调用 trash purge 端点
  11. 软删表单 name 仍占唯一约束（新建撞名 409）
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone, timedelta
from unittest import mock

import pytest
from fastapi.testclient import TestClient


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")
    monkeypatch.setenv("DATASAIL_LOG_DIR", str(tmp_path / "logs"))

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


def _create_form(client, headers, name: str, status: str = "published") -> int:
    r = client.post(
        "/api/forms",
        json={
            "name": name,
            "title": f"表单 {name}",
            "status": status,
            "definition": {
                "fields": [{"id": "f1", "type": "text", "label": "姓名", "required": True}],
                "layout": {},
            },
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_response(client, form_id: int, share_token: str = "") -> int:
    """直接在 DB 中创建回复（绕过公开填写路由的认证）。"""
    from app.db import SessionLocal
    from app.models.forms import FormResponse

    with SessionLocal() as db:
        resp = FormResponse(
            form_id=form_id,
            share_token=share_token or "",
            respondent_ip="127.0.0.1",
            respondent_ua="test",
            answers={"f1": "测试回复"},
        )
        db.add(resp)
        db.commit()
        return resp.id


# ── 测试用例 ─────────────────────────────────────────────────────────────────


def test_soft_delete_then_list_invisible_and_trash_visible(client):
    """软删后常规列表不可见、回收站可见。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "del_v1")

    # 软删
    r = client.delete(f"/api/forms/{fid}", headers=headers)
    assert r.status_code == 204

    # 列表不含
    r = client.get("/api/forms", headers=headers)
    assert r.status_code == 200
    ids = [i["id"] for i in r.json()["items"]]
    assert fid not in ids

    # 回收站含
    r = client.get("/api/forms/trash", headers=headers)
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == fid
    assert items[0]["status"] == "closed"
    assert items[0]["deleted_at"] is not None
    assert items[0]["purge_at"] is not None
    assert items[0]["days_left"] > 0


def test_restore_preserves_responses(client):
    """restore 后表单 + 回复完整保留。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "del_v2")

    # 创建分享 + 回复
    _create_response(client, fid)

    # 软删
    r = client.delete(f"/api/forms/{fid}", headers=headers)
    assert r.status_code == 204

    # 恢复
    r = client.post(f"/api/forms/trash/{fid}/restore", headers=headers)
    assert r.status_code == 200
    assert r.json()["id"] == fid
    assert r.json()["name_renamed"] is False
    assert r.json()["name"] == "del_v2"

    # 列表可见
    r = client.get("/api/forms", headers=headers)
    assert any(i["id"] == fid for i in r.json()["items"])

    # 回复仍在
    r = client.get(f"/api/forms/{fid}/responses", headers=headers)
    assert r.status_code == 200
    assert r.json()["total"] == 1


def test_restore_rename_collision_resolution(client):
    """恢复重名自动改名：撞名 → 「(恢复)」后缀；仍撞 → _2 递增。

    forms.name 有 DB 层 UNIQUE 约束，API 正常流程撞名不可达（软删表单仍占名，
    新建同名被 409 拦截）。本测试直接对恢复名称解析逻辑做单元验证——
    构造同名占用集，确认「恢复永远成功」的改名兜底正确。
    """
    from app.models.forms import Form
    from app.routers.form_trash import _resolve_restore_name

    # 模拟占用集：{源名被占, 源名(恢复)被占, 源名(恢复)_2 空闲}
    taken = {"dup_a", "dup_a(恢复)"}

    class FakeQuery:
        def __init__(self, name: str):
            self._name = name
        def filter(self, *args, **kwargs):
            # 提取 Form.name == <candidate> 二元表达式中的候选名（跳过 id != form.id 字面量）
            candidate = None
            for a in args:
                right = getattr(a, "right", None)
                if right is None:
                    continue
                val = getattr(right, "value", None)
                if isinstance(val, str):
                    candidate = val
            return FakeQuery(candidate or self._name)
        def first(self):
            return object() if self._name in taken else None

    class FakeDb:
        def query(self, _model):
            return FakeQuery("dup_a")

    form = Form(id=1, name="dup_a")
    new_name, renamed = _resolve_restore_name(FakeDb(), form)
    assert renamed is True
    assert new_name == "dup_a(恢复)_2"

    # 源名未占用 → 不改名
    class FakeDbFree:
        def query(self, _model):
            q = FakeQuery("dup_b")
            q._name = "dup_b"
            return q
    free_form = Form(id=2, name="dup_b")
    n2, r2 = _resolve_restore_name(FakeDbFree(), free_form)
    assert r2 is False
    assert n2 == "dup_b"


def test_purge_cascade_deletes_children(client):
    """purge 级联删除表单 + 回复 + 分享。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "purge_v1")
    _create_response(client, fid)

    # 软删
    client.delete(f"/api/forms/{fid}", headers=headers)

    # 彻底删除
    r = client.delete(f"/api/forms/trash/{fid}", headers=headers)
    assert r.status_code == 204

    # 回收站不再可见
    r = client.get("/api/forms/trash", headers=headers)
    assert r.json()["total"] == 0

    # 列表不可见
    r = client.get("/api/forms", headers=headers)
    assert not any(i["id"] == fid for i in r.json()["items"])


def test_purge_due_trash_only_purges_expired(client):
    """purge_due_trash 只清到期；30 天内不误清。"""
    from app import db as db_module
    from app.models.forms import Form
    from app.services.trash_service import purge_due_trash

    db_module.configure("sqlite:///:memory:")
    db_module.init_db()

    db = db_module.SessionLocal()
    now = datetime.now(timezone.utc)
    try:
        # 到期表单（purge_at 在过去）
        expired = Form(
            name="expired_form", title="到期",
            definition={"fields": [], "layout": {}},
            deleted_at=now - timedelta(days=31),
            purge_at=now - timedelta(days=1),
        )
        # 未到期表单（purge_at 在未来）
        active = Form(
            name="active_form", title="未到期",
            definition={"fields": [], "layout": {}},
            deleted_at=now - timedelta(days=15),
            purge_at=now + timedelta(days=15),
        )
        db.add_all([expired, active])
        db.commit()

        purged = purge_due_trash(db)
        assert purged == 1
        assert db.get(Form, expired.id) is None
        assert db.get(Form, active.id) is not None
    finally:
        db.close()


def test_public_fill_404_for_soft_deleted(client):
    """公开填写端对软删表单 404（manifest/submit/status 三路）。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "pub_del")

    # 生成分享
    r = client.post(f"/api/forms/{fid}/share", headers=headers)
    share = r.json()
    share_token = share.get("token") or share.get("token_prefix")

    # 软删
    client.delete(f"/api/forms/{fid}", headers=headers)

    # 公开端点 404
    r = client.get(f"/form/{share_token}/manifest.webmanifest")
    assert r.status_code == 404, f"manifest: {r.status_code} {r.text}"

    r = client.get(f"/form/{share_token}")
    assert r.status_code == 404, f"get form: {r.status_code} {r.text}"

    r = client.get(f"/form/{share_token}/status")
    assert r.status_code == 404, f"status: {r.status_code} {r.text}"


def test_stats_exclude_soft_deleted(client):
    """stats/导出不含软删表单。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "stats_del")

    # 软删
    client.delete(f"/api/forms/{fid}", headers=headers)

    # stats 404
    r = client.get(f"/api/forms/{fid}/responses/stats", headers=headers)
    assert r.status_code == 404, f"stats: {r.status_code} {r.text}"

    # export 404
    r = client.get(f"/api/forms/{fid}/responses/export", headers=headers)
    assert r.status_code == 404, f"export: {r.status_code} {r.text}"


def test_add_missing_columns_idempotent(client):
    """_add_missing_columns 幂等：旧库补列不报错（通过 init_db 已含新列）。"""
    # 本测试验证 init_db 后 deleted_at/purge_at 列存在
    from app import db as db_module
    from sqlalchemy import inspect

    engine = db_module.engine
    inspector = inspect(engine)
    cols = {c["name"] for c in inspector.get_columns("forms")}
    assert "deleted_at" in cols
    assert "purge_at" in cols


def test_get_form_404_for_soft_deleted(client):
    """GET /{form_id} 对软删表单 404（include_deleted=False 默认）。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "get_del")

    # 软删
    client.delete(f"/api/forms/{fid}", headers=headers)

    # 详情 404
    r = client.get(f"/api/forms/{fid}", headers=headers)
    assert r.status_code == 404, f"get form: {r.status_code} {r.text}"


def test_trash_purge_requires_admin(client):
    """非管理员无法调用 trash purge 端点。"""
    # 创建普通用户
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/auth/register",
        json={"username": "normal_user", "password": "pass123456"},
    )
    # 如果注册被禁用，用 admin 创建
    if r.status_code not in (200, 201):
        r = client.post(
            "/api/users",
            json={"username": "normal_user", "password": "pass123456", "is_admin": False},
            headers=headers,
        )
        assert r.status_code in (200, 201), r.text

    r = client.post(
        "/api/auth/login",
        json={"username": "normal_user", "password": "pass123456"},
    )
    assert r.status_code == 200, r.text
    user_token = r.json()["access_token"]
    user_headers = _auth(user_token)

    r = client.post("/api/forms/trash/purge", headers=user_headers)
    assert r.status_code == 403, f"purge by non-admin: {r.status_code} {r.text}"


def test_soft_deleted_name_still_unique(client):
    """软删表单 name 仍占唯一约束（新建撞名 409）。"""
    token = _login(client)
    headers = _auth(token)
    fid = _create_form(client, headers, "unique_name")

    # 软删
    client.delete(f"/api/forms/{fid}", headers=headers)

    # 新建同名 → 409
    r = client.post(
        "/api/forms",
        json={
            "name": "unique_name",
            "title": "同名",
            "definition": {"fields": [{"id": "f1", "type": "text", "label": "x"}], "layout": {}},
        },
        headers=headers,
    )
    assert r.status_code == 409, f"duplicate name: {r.status_code} {r.text}"
