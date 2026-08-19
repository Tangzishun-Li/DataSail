"""引用字段测试（Run65 P4-4）。

覆盖：GET /api/forms/{id}/reference-data 端点 + reference 校验。
使用 TestClient + 内存 SQLite。
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormResponse, FormShare
from app.routers.deps import get_current_user
from app.share import hash_token, make_share_token


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_reference.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def client(db_session: Session):
    """创建 TestClient 并覆盖数据库依赖 + 用户依赖。"""
    def _override_get_db():
        yield db_session

    # 创建 mock 用户
    mock_user = MagicMock()
    mock_user.id = 1
    mock_user.is_admin = False

    def _override_get_current_user():
        return mock_user

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = _override_get_current_user
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _create_form_with_user(db: Session, name: str, definition: dict) -> Form:
    """创建表单（需要 owner_id，使用默认用户 1）。"""
    form = Form(
        name=name,
        title=name,
        definition=definition,
        status="draft",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _create_published_form_with_token(db: Session, name: str, definition: dict) -> tuple[Form, str]:
    """创建已发布表单 + 分享链接，返回 (form, token)。"""
    form = Form(
        name=name,
        title=name,
        definition=definition,
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.flush()

    token, prefix, token_hash = make_share_token()
    share = FormShare(
        form_id=form.id,
        token_hash=token_hash,
        token_prefix=prefix,
    )
    db.add(share)
    db.commit()
    db.refresh(form)
    return form, token


# ── reference-data 端点测试 ──


class TestReferenceDataEndpoint:
    """GET /api/forms/{id}/reference-data 测试。"""

    def test_basic_reference_data(self, client: TestClient, db_session: Session):
        """基本场景：来源表单有回复，返回去重后的选项列表。"""
        # 创建来源表单（有回复数据）
        source = _create_published_form_with_token(
            db_session,
            "客户表",
            {
                "fields": [
                    {"id": "f_name", "type": "text", "label": "客户名称"},
                    {"id": "f_contact", "type": "text", "label": "联系人"},
                ],
                "layout": {},
            },
        )[0]

        # 给来源表单添加回复
        for name, contact in [("客户A", "张三"), ("客户B", "李四"), ("客户A", "张三")]:
            resp = FormResponse(
                form_id=source.id,
                answers={"f_name": name, "f_contact": contact},
            )
            db_session.add(resp)
        db_session.commit()

        # 创建目标表单（含 reference 字段）
        target = _create_form_with_user(
            db_session,
            "订单表",
            {
                "fields": [
                    {
                        "id": "f_ref",
                        "type": "reference",
                        "label": "关联客户",
                        "config": {
                            "source_form_id": source.id,
                            "source_field_id": "f_name",
                            "display_field_id": "f_contact",
                        },
                    }
                ],
                "layout": {},
            },
        )

        # 调用 reference-data 端点
        resp = client.get(f"/api/forms/{target.id}/reference-data?field_id=f_ref")
        assert resp.status_code == 200
        data = resp.json()
        options = data["options"]
        # 客户A 去重后只出现一次
        assert len(options) == 2
        values = [o["value"] for o in options]
        assert "客户A" in values
        assert "客户B" in values
        # label 使用 display_field_id (f_contact) 的值
        labels = {o["value"]: o["label"] for o in options}
        assert labels["客户A"] == "张三"
        assert labels["客户B"] == "李四"

    def test_reference_no_display_field(self, client: TestClient, db_session: Session):
        """无 display_field_id 时，label 等于 value。"""
        source = _create_published_form_with_token(
            db_session,
            "产品表",
            {
                "fields": [{"id": "f_prod", "type": "text", "label": "产品名"}],
                "layout": {},
            },
        )[0]

        for name in ["产品X", "产品Y"]:
            db_session.add(FormResponse(form_id=source.id, answers={"f_prod": name}))
        db_session.commit()

        target = _create_form_with_user(
            db_session,
            "采购表",
            {
                "fields": [
                    {
                        "id": "f_prod_ref",
                        "type": "reference",
                        "label": "选择产品",
                        "config": {
                            "source_form_id": source.id,
                            "source_field_id": "f_prod",
                        },
                    }
                ],
                "layout": {},
            },
        )

        resp = client.get(f"/api/forms/{target.id}/reference-data?field_id=f_prod_ref")
        assert resp.status_code == 200
        options = resp.json()["options"]
        assert len(options) == 2
        for opt in options:
            assert opt["label"] == opt["value"]

    def test_reference_field_not_found(self, client: TestClient, db_session: Session):
        """字段 ID 不存在时返回 404。"""
        form = _create_form_with_user(
            db_session,
            "简单表",
            {"fields": [{"id": "f1", "type": "text", "label": "文本"}], "layout": {}},
        )
        resp = client.get(f"/api/forms/{form.id}/reference-data?field_id=nonexistent")
        assert resp.status_code == 404

    def test_reference_field_wrong_type(self, client: TestClient, db_session: Session):
        """字段类型不是 reference 时返回 404。"""
        form = _create_form_with_user(
            db_session,
            "普通表",
            {"fields": [{"id": "f1", "type": "text", "label": "文本"}], "layout": {}},
        )
        resp = client.get(f"/api/forms/{form.id}/reference-data?field_id=f1")
        assert resp.status_code == 404

    def test_reference_missing_config(self, client: TestClient, db_session: Session):
        """reference 字段缺少 source_form_id 时返回 422。"""
        form = _create_form_with_user(
            db_session,
            "坏表",
            {
                "fields": [
                    {
                        "id": "f_bad",
                        "type": "reference",
                        "label": "坏引用",
                        "config": {},
                    }
                ],
                "layout": {},
            },
        )
        resp = client.get(f"/api/forms/{form.id}/reference-data?field_id=f_bad")
        assert resp.status_code == 422

    def test_reference_source_form_not_exist(self, client: TestClient, db_session: Session):
        """来源表单不存在时返回 404。"""
        form = _create_form_with_user(
            db_session,
            "幽灵引用表",
            {
                "fields": [
                    {
                        "id": "f_ghost",
                        "type": "reference",
                        "label": "幽灵引用",
                        "config": {
                            "source_form_id": 99999,
                            "source_field_id": "f_x",
                        },
                    }
                ],
                "layout": {},
            },
        )
        resp = client.get(f"/api/forms/{form.id}/reference-data?field_id=f_ghost")
        assert resp.status_code == 404

    def test_reference_empty_responses(self, client: TestClient, db_session: Session):
        """来源表单无回复时返回空选项列表。"""
        source = _create_published_form_with_token(
            db_session,
            "空表",
            {"fields": [{"id": "f1", "type": "text", "label": "文本"}], "layout": {}},
        )[0]

        target = _create_form_with_user(
            db_session,
            "引用空表",
            {
                "fields": [
                    {
                        "id": "f_empty_ref",
                        "type": "reference",
                        "label": "引用空表",
                        "config": {
                            "source_form_id": source.id,
                            "source_field_id": "f1",
                        },
                    }
                ],
                "layout": {},
            },
        )

        resp = client.get(f"/api/forms/{target.id}/reference-data?field_id=f_empty_ref")
        assert resp.status_code == 200
        assert resp.json()["options"] == []


# ── reference 校验测试 ──


class TestReferenceValidation:
    """reference 字段校验测试（通过提交回复触发）。"""

    def test_reference_valid_string(self, client: TestClient, db_session: Session):
        """提交有效的 reference 字符串值，校验通过。"""
        source = _create_published_form_with_token(
            db_session,
            "客户表2",
            {"fields": [{"id": "f1", "type": "text", "label": "客户名"}], "layout": {}},
        )[0]
        db_session.add(FormResponse(form_id=source.id, answers={"f1": "客户A"}))
        db_session.commit()

        target, token = _create_published_form_with_token(
            db_session,
            "订单表2",
            {
                "fields": [
                    {
                        "id": "f_ref",
                        "type": "reference",
                        "label": "客户",
                        "required": True,
                        "config": {
                            "source_form_id": source.id,
                            "source_field_id": "f1",
                        },
                    }
                ],
                "layout": {},
            },
        )

        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_ref": "客户A"}},
        )
        assert resp.status_code == 201

    def test_reference_empty_required(self, client: TestClient, db_session: Session):
        """必填 reference 字段提交空值，校验失败。"""
        source = _create_published_form_with_token(
            db_session,
            "客户表3",
            {"fields": [{"id": "f1", "type": "text", "label": "客户名"}], "layout": {}},
        )[0]

        target, token = _create_published_form_with_token(
            db_session,
            "订单表3",
            {
                "fields": [
                    {
                        "id": "f_ref",
                        "type": "reference",
                        "label": "客户",
                        "required": True,
                        "config": {
                            "source_form_id": source.id,
                            "source_field_id": "f1",
                        },
                    }
                ],
                "layout": {},
            },
        )

        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_ref": ""}},
        )
        assert resp.status_code == 400
        errors = resp.json()["detail"]["errors"]
        assert any("客户" in e for e in errors)

    def test_reference_invalid_type(self, client: TestClient, db_session: Session):
        """reference 字段提交非字符串值，校验失败。"""
        source = _create_published_form_with_token(
            db_session,
            "客户表4",
            {"fields": [{"id": "f1", "type": "text", "label": "客户名"}], "layout": {}},
        )[0]

        target, token = _create_published_form_with_token(
            db_session,
            "订单表4",
            {
                "fields": [
                    {
                        "id": "f_ref",
                        "type": "reference",
                        "label": "客户",
                        "required": True,
                        "config": {
                            "source_form_id": source.id,
                            "source_field_id": "f1",
                        },
                    }
                ],
                "layout": {},
            },
        )

        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_ref": 123}},
        )
        assert resp.status_code == 400
        errors = resp.json()["detail"]["errors"]
        assert any("文本" in e for e in errors)
