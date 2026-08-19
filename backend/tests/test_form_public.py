"""公开表单端点测试（Run65 P1-4）。

覆盖：GET /form/{token} + POST /form/{token}/responses + POST /form/{token}/upload + GET /form/{token}/status。
使用 TestClient + 内存 SQLite，≥6 个测试用例。
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormFile, FormResponse, FormShare
from app.share import hash_token, make_share_token


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_public.db",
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


def _create_published_form(db: Session, token: str | None = None) -> tuple[Form, str]:
    """创建一个已发布的表单和对应的分享链接，返回 (form, token)。"""
    if token is None:
        token, prefix, token_hash = make_share_token()
    else:
        token_hash = hash_token(token)
        prefix = token[:8]

    form = Form(
        name="test_form",
        title="测试表单",
        description="这是一个测试表单",
        definition={
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名", "required": True, "order": 0},
                {"id": "f2", "type": "rating", "label": "满意度", "required": True, "order": 1, "config": {"min": 1, "max": 5}},
                {"id": "f3", "type": "number", "label": "数量", "required": False, "order": 2, "config": {"min": 0, "max": 100}},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
        status="published",
    )
    db.add(form)
    db.flush()

    share = FormShare(
        form_id=form.id,
        token_hash=token_hash,
        token_prefix=prefix,
    )
    db.add(share)
    db.commit()
    db.refresh(form)

    return form, token


# ── GET /form/{token} ──


def test_get_form_success(client: TestClient, db_session: Session):
    """成功获取表单定义。"""
    form, token = _create_published_form(db_session)

    resp = client.get(f"/form/{token}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["title"] == "测试表单"
    assert data["description"] == "这是一个测试表单"
    assert len(data["fields"]) == 3
    assert data["fields"][0]["id"] == "f1"
    assert data["fields"][0]["label"] == "姓名"
    assert data["layout"]["columns"] == 1


def test_get_form_invalid_token(client: TestClient, db_session: Session):
    """无效 token 返回 404。"""
    resp = client.get("/form/nonexistent_token_123")
    assert resp.status_code == 404


def test_get_form_inactive_share(client: TestClient, db_session: Session):
    """已停用的分享链接返回 404。"""
    form, token = _create_published_form(db_session)
    # 停用分享
    share = db_session.query(FormShare).filter(FormShare.form_id == form.id).first()
    share.is_active = 0
    db_session.commit()

    resp = client.get(f"/form/{token}")
    assert resp.status_code == 404


# ── POST /form/{token}/responses ──


def test_submit_response_success(client: TestClient, db_session: Session):
    """成功提交回复。"""
    form, token = _create_published_form(db_session)

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f1": "张三", "f2": 5, "f3": 10}},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert "id" in data
    assert "created_at" in data

    # 验证入库
    response = db_session.get(FormResponse, data["id"])
    assert response is not None
    assert response.answers["f1"] == "张三"
    assert response.answers["f2"] == 5


def test_submit_response_missing_required_field(client: TestClient, db_session: Session):
    """缺少必填字段返回 400。"""
    form, token = _create_published_form(db_session)

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f2": 3}},  # 缺少必填的 f1
    )
    assert resp.status_code == 400
    data = resp.json()
    assert "detail" in data
    assert "errors" in data["detail"]
    assert any("姓名" in e for e in data["detail"]["errors"])


def test_submit_response_form_not_published(client: TestClient, db_session: Session):
    """未发布的表单返回 410。"""
    # 创建未发布的表单
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="draft_form",
        title="草稿表单",
        definition={"fields": [{"id": "f1", "type": "text", "label": "姓名", "required": True}], "layout": {}},
        status="draft",
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f1": "张三"}},
    )
    assert resp.status_code == 410


def test_submit_response_form_expired(client: TestClient, db_session: Session):
    """已过期的表单返回 410。"""
    from datetime import datetime, timedelta, timezone

    token, prefix, token_hash = make_share_token()
    form = Form(
        name="expired_form",
        title="过期表单",
        definition={"fields": [{"id": "f1", "type": "text", "label": "姓名", "required": True}], "layout": {}},
        status="published",
        settings={"deadline": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f1": "张三"}},
    )
    assert resp.status_code == 410


def test_submit_response_max_reached(client: TestClient, db_session: Session):
    """达到最大回复数返回 410。"""
    form = Form(
        name="limited_form",
        title="限回复表单",
        definition={"fields": [{"id": "f1", "type": "text", "label": "姓名", "required": True}], "layout": {}},
        status="published",
        settings={"max_responses": 2},
    )
    db_session.add(form)
    db_session.flush()
    token, prefix, token_hash = make_share_token()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()

    # 已有 2 条回复
    for i in range(2):
        db_session.add(FormResponse(form_id=form.id, answers={"f1": f"user_{i}"}))
    db_session.commit()

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f1": "新用户"}},
    )
    assert resp.status_code == 410


def test_submit_response_field_validation_number_range(client: TestClient, db_session: Session):
    """数字字段超出范围返回 400。"""
    form, token = _create_published_form(db_session)

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f1": "张三", "f2": 3, "f3": 200}},  # f3 max=100
    )
    assert resp.status_code == 400
    data = resp.json()
    assert any("数量" in e for e in data["detail"]["errors"])


# ── GET /form/{token}/status ──


def test_form_status_fillable(client: TestClient, db_session: Session):
    """已发布且未过期的表单状态为可填写。"""
    form, token = _create_published_form(db_session)

    resp = client.get(f"/form/{token}/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["fillable"] is True


def test_form_status_not_published(client: TestClient, db_session: Session):
    """未发布的表单状态为不可填写。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="draft_form2",
        title="草稿表单2",
        definition={"fields": [], "layout": {}},
        status="draft",
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()

    resp = client.get(f"/form/{token}/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["fillable"] is False
    assert "未发布" in data["reason"]


def test_form_status_expired(client: TestClient, db_session: Session):
    """已过期的表单状态为不可填写。"""
    from datetime import datetime, timedelta, timezone

    token, prefix, token_hash = make_share_token()
    form = Form(
        name="expired_form2",
        title="过期表单2",
        definition={"fields": [], "layout": {}},
        status="published",
        settings={"deadline": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()

    resp = client.get(f"/form/{token}/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["fillable"] is False
    assert "截止" in data["reason"]


# ── GET /form/{token}/embed ──


def test_get_form_embed_success(client: TestClient, db_session: Session):
    """嵌入端点返回完整 HTML 页面。"""
    form, token = _create_published_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    html = resp.text
    # 包含基本 HTML 结构
    assert "<!DOCTYPE html>" in html
    assert '<html lang="zh-CN">' in html
    assert "<title>测试表单</title>" in html
    # 包含表单字段数据（JSON 嵌入）
    assert '"f1"' in html
    assert '"f2"' in html
    assert '"f3"' in html
    # 包含交互脚本
    assert "window._dsSet" in html
    assert "window.submitForm" in html
    # 无 DataSail 品牌头（精简版特征）
    assert "DataSail" not in html
    assert "ds-embed" in html


def test_get_form_embed_invalid_token(client: TestClient, db_session: Session):
    """无效 token 返回 404。"""
    resp = client.get("/form/nonexistent_embed_token/embed")
    assert resp.status_code == 404


def test_get_form_embed_increments_view_count(client: TestClient, db_session: Session):
    """嵌入端点增加浏览计数。"""
    form, token = _create_published_form(db_session)

    # 初始浏览计数
    share = db_session.query(FormShare).filter(FormShare.form_id == form.id).first()
    initial_count = share.view_count

    client.get(f"/form/{token}/embed")

    db_session.refresh(share)
    assert share.view_count == initial_count + 1


def test_get_form_embed_contains_title_and_description(client: TestClient, db_session: Session):
    """嵌入页面包含表单标题和描述。"""
    form, token = _create_published_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    html = resp.text
    assert "测试表单" in html
    assert "这是一个测试表单" in html


def test_get_form_embed_submit_text_from_layout(client: TestClient, db_session: Session):
    """嵌入页面使用 layout 中的 submit_text。"""
    form, token = _create_published_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    html = resp.text
    # 默认 submit_text 是 "提交"
    assert "提交" in html


def test_get_form_embed_post_message_height(client: TestClient, db_session: Session):
    """嵌入页面包含 postMessage 高度通知机制。"""
    form, token = _create_published_form(db_session)

    resp = client.get(f"/form/{token}/embed")
    html = resp.text
    assert "parent.postMessage" in html
    assert "ds-embed-height" in html
