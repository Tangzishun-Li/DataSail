"""表单嵌入 SDK 测试（Run65 P7-3）。

覆盖：
- GET /form/{token}/sdk.js 返回 Content-Type: application/javascript
- SDK 包含 DatasailForm.mount / unmount 方法
- 未发布表单的 sdk.js 返回 410
- sdk.js 包含正确的 token 和 host 信息
- embed 端点回归（HTML 结构 + postMessage 提交成功/失败通知）
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormShare
from app.share import hash_token, make_share_token


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_embed.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def client(db_session: Session):
    """创建 TestClient 并覆盖数据库依赖。"""
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _create_form(db: Session, *, status: str = "published", token: str | None = None) -> tuple[Form, str]:
    """创建表单 + 分享链接，返回 (form, token)。"""
    if token is None:
        token, prefix, token_hash = make_share_token()
    else:
        token_hash = hash_token(token)
        prefix = token[:8]

    form = Form(
        name="sdk_test_form",
        title="嵌入测试表单",
        description="用于 SDK 嵌入测试",
        definition={
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名", "required": True, "order": 0},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
        status=status,
    )
    db.add(form)
    db.flush()

    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db.add(share)
    db.commit()
    db.refresh(form)
    return form, token


# ── GET /form/{token}/sdk.js ──


def test_sdk_js_content_type(client: TestClient, db_session: Session):
    """sdk.js 返回 Content-Type: application/javascript。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/javascript")
    assert "charset=utf-8" in resp.headers["content-type"]


def test_sdk_js_cache_header(client: TestClient, db_session: Session):
    """sdk.js 带 public, max-age=3600 缓存头。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.headers["cache-control"] == "public, max-age=3600"


def test_sdk_js_contains_mount_method(client: TestClient, db_session: Session):
    """SDK 包含 DatasailForm.mount / unmount 方法。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.status_code == 200
    js = resp.text
    assert "window.DatasailForm" in js
    assert "mount: function" in js
    assert "unmount: function" in js
    # 高度自适应 + 提交回调消息协议
    assert "ds-embed-height" in js
    assert "ds-form-submitted" in js
    assert "ds-form-error" in js
    assert "onComplete" in js
    assert "onError" in js
    # sandbox 安全限制
    assert "sandbox" in js


def test_sdk_js_contains_token_and_host(client: TestClient, db_session: Session):
    """sdk.js 包含正确的 token 和 host 信息。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/sdk.js")
    js = resp.text
    # token 注入（_js_str 转义后包在单引号里）
    assert f"var TOKEN = '{token}'" in js
    # origin 注入为 embed URL 前缀
    assert "var ORIGIN = 'http://testserver'" in js
    assert "'/form/' + encodeURIComponent(TOKEN) + '/embed'" in js


def test_sdk_js_invalid_token(client: TestClient, db_session: Session):
    """无效 token 返回 404。"""
    resp = client.get("/form/nonexistent_sdk_token/sdk.js")
    assert resp.status_code == 404


def test_sdk_js_inactive_share(client: TestClient, db_session: Session):
    """已停用的分享链接返回 404。"""
    form, token = _create_form(db_session)
    share = db_session.query(FormShare).filter(FormShare.form_id == form.id).first()
    share.is_active = False
    db_session.commit()

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.status_code == 404


def test_sdk_js_unpublished_form_returns_410(client: TestClient, db_session: Session):
    """未发布（draft）表单的 sdk.js 返回 410。"""
    _, token = _create_form(db_session, status="draft")

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.status_code == 410


def test_sdk_js_closed_form_returns_410(client: TestClient, db_session: Session):
    """已关闭表单的 sdk.js 返回 410。"""
    _, token = _create_form(db_session, status="closed")

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.status_code == 410


def test_sdk_js_token_with_special_chars_escaped(client: TestClient, db_session: Session):
    """token 含特殊字符时安全转义（不破坏 JS 字符串）。"""
    _, token = _create_form(db_session, token="abc'def\\ghi")

    resp = client.get(f"/form/{token}/sdk.js")
    assert resp.status_code == 200
    js = resp.text
    # 单引号被转义，反斜杠被转义
    assert "var TOKEN = 'abc\\'def\\\\ghi'" in js


# ── embed 端点回归（P7-3 增强的 postMessage 协议）──


def test_embed_contains_submitted_message(client: TestClient, db_session: Session):
    """embed 页提交成功后发送 ds-form-submitted 消息（SDK onComplete 依赖）。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    assert resp.status_code == 200
    html = resp.text
    assert "ds-form-submitted" in html
    assert "response_id" in html


def test_embed_contains_error_message(client: TestClient, db_session: Session):
    """embed 页提交失败后发送 ds-form-error 消息（SDK onError 依赖）。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    assert resp.status_code == 200
    assert "ds-form-error" in resp.text


def test_embed_error_detail_join(client: TestClient, db_session: Session):
    """embed 页将 400 校验错误数组拼接展示（detail.errors join）。"""
    _, token = _create_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    html = resp.text
    assert "detail.errors" in html
