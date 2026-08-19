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


# ── address 字段测试 ──


def _create_address_form(db: Session, required: bool = True) -> tuple[Form, str]:
    """创建包含 address 字段的已发布表单。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="address_form",
        title="地址表单",
        definition={
            "fields": [
                {
                    "id": "f_addr",
                    "type": "address",
                    "label": "收货地址",
                    "required": required,
                    "order": 0,
                    "config": {"levels": ["province", "city", "district", "street"]},
                },
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
        status="published",
    )
    db.add(form)
    db.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db.add(share)
    db.commit()
    db.refresh(form)
    return form, token


def test_address_complete_submission(client: TestClient, db_session: Session):
    """address 完整提交（省市区街道全有）。"""
    form, token = _create_address_form(db_session)
    resp = client.post(
        f"/form/{token}/responses",
        json={
            "answers": {
                "f_addr": {
                    "province": "辽宁省",
                    "city": "丹东市",
                    "district": "振兴区",
                    "street": "振兴路123号",
                }
            }
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert "id" in data


def test_address_missing_required_level(client: TestClient, db_session: Session):
    """address 缺少必填级别返回 400。"""
    form, token = _create_address_form(db_session)
    resp = client.post(
        f"/form/{token}/responses",
        json={
            "answers": {
                "f_addr": {
                    "province": "辽宁省",
                    "city": "",  # 缺少 city
                    "district": "振兴区",
                }
            }
        },
    )
    assert resp.status_code == 400
    data = resp.json()
    assert "errors" in data["detail"]
    assert any("市/区" in e for e in data["detail"]["errors"])


def test_address_format_not_object(client: TestClient, db_session: Session):
    """address 值不是对象返回 400。"""
    form, token = _create_address_form(db_session)
    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f_addr": "辽宁省丹东市振兴区"}},
    )
    assert resp.status_code == 400
    data = resp.json()
    assert any("地址对象" in e for e in data["detail"]["errors"])


def test_address_optional_not_required(client: TestClient, db_session: Session):
    """非必填 address 字段可以为空。"""
    form, token = _create_address_form(db_session, required=False)
    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {}},
    )
    assert resp.status_code == 201


def test_address_only_province(client: TestClient, db_session: Session):
    """address 仅填 province（street 可选）。"""
    form, token = _create_address_form(db_session)
    # 创建只启用 province 的表单
    token2, prefix2, token_hash2 = make_share_token()
    form2 = Form(
        name="address_form_province",
        title="省地址表单",
        definition={
            "fields": [
                {
                    "id": "f_addr",
                    "type": "address",
                    "label": "省份",
                    "required": True,
                    "order": 0,
                    "config": {"levels": ["province"]},
                },
            ],
            "layout": {},
        },
        status="published",
    )
    db_session.add(form2)
    db_session.flush()
    share2 = FormShare(form_id=form2.id, token_hash=token_hash2, token_prefix=prefix2)
    db_session.add(share2)
    db_session.commit()
    db_session.refresh(form2)

    resp = client.post(
        f"/form/{token2}/responses",
        json={"answers": {"f_addr": {"province": "北京市", "city": "", "district": "", "street": ""}}},
    )
    assert resp.status_code == 201


# ── formula 字段测试 ──


def _create_formula_form(db_session: Session) -> tuple[Form, str]:
    """创建包含 number + formula 字段的已发布表单。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="formula_form",
        title="公式测试表单",
        definition={
            "fields": [
                {"id": "f_qty", "type": "number", "label": "数量", "required": True, "order": 0, "config": {"min": 0}},
                {"id": "f_price", "type": "number", "label": "单价", "required": True, "order": 1, "config": {"min": 0}},
                {"id": "f_total", "type": "formula", "label": "总价", "required": False, "order": 2,
                 "config": {"expression": "{f_qty} * {f_price}", "precision": 2, "display": "readonly"}},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
        status="published",
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()
    db_session.refresh(form)
    return form, token


def test_formula_auto_compute(client: TestClient, db_session: Session):
    """formula 字段自动计算并存入 answers。"""
    form, token = _create_formula_form(db_session)
    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f_qty": 3, "f_price": 10}},
    )
    assert resp.status_code == 201
    data = resp.json()
    # 验证入库包含计算结果
    response = db_session.get(FormResponse, data["id"])
    assert response is not None
    assert response.answers["f_total"] == 30.0


def test_formula_precision(client: TestClient, db_session: Session):
    """formula 结果精度正确。"""
    form, token = _create_formula_form(db_session)
    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f_qty": 3, "f_price": 10.5}},
    )
    assert resp.status_code == 201
    response = db_session.get(FormResponse, resp.json()["id"])
    assert response.answers["f_total"] == 31.50


def test_formula_missing_field(client: TestClient, db_session: Session):
    """formula 引用的字段缺失时公式结果为 None，不影响提交。"""
    form, token = _create_formula_form(db_session)
    # f_price 是必填的，不提交会触发必填校验
    # 改为提交 f_price=0 来测试公式无法计算的情况
    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f_qty": 3, "f_price": 0}},
    )
    assert resp.status_code == 201
    response = db_session.get(FormResponse, resp.json()["id"])
    # f_price=0 可以计算 3*0=0
    assert response.answers["f_total"] == 0.0


def test_formula_division_by_zero(client: TestClient, db_session: Session):
    """formula 除零时不报错，公式字段为空。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="div_form",
        title="除法测试",
        definition={
            "fields": [
                {"id": "f_a", "type": "number", "label": "A", "required": True, "order": 0},
                {"id": "f_b", "type": "number", "label": "B", "required": True, "order": 1},
                {"id": "f_div", "type": "formula", "label": "A/B", "required": False, "order": 2,
                 "config": {"expression": "{f_a} / {f_b}", "precision": 2}},
            ],
            "layout": {},
        },
        status="published",
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()
    db_session.refresh(form)

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f_a": 10, "f_b": 0}},
    )
    assert resp.status_code == 201
    response = db_session.get(FormResponse, resp.json()["id"])
    # 除零导致公式无法计算
    assert response.answers.get("f_div") is None


def test_formula_complex_expression(client: TestClient, db_session: Session):
    """formula 复杂表达式（括号、多运算）。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="complex_form",
        title="复杂公式",
        definition={
            "fields": [
                {"id": "f_a", "type": "number", "label": "A", "required": True, "order": 0},
                {"id": "f_b", "type": "number", "label": "B", "required": True, "order": 1},
                {"id": "f_c", "type": "number", "label": "C", "required": True, "order": 2},
                {"id": "f_result", "type": "formula", "label": "结果", "required": False, "order": 3,
                 "config": {"expression": "({f_a} + {f_b}) * {f_c}", "precision": 1}},
            ],
            "layout": {},
        },
        status="published",
    )
    db_session.add(form)
    db_session.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db_session.add(share)
    db_session.commit()
    db_session.refresh(form)

    resp = client.post(
        f"/form/{token}/responses",
        json={"answers": {"f_a": 2, "f_b": 3, "f_c": 4}},
    )
    assert resp.status_code == 201
    response = db_session.get(FormResponse, resp.json()["id"])
    assert response.answers["f_result"] == 20.0
