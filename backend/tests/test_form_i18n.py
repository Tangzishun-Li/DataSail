"""表单多语言 i18n 测试（Run65 P4-5）。

覆盖：
- GET /form/{token}?lang=en 返回英文翻译
- Accept-Language 头回退
- 无 i18n 配置时正常返回默认语言
- 部分翻译 + 布局文本翻译
- definition JSON 包含 i18n 字段的 CRUD 验证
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
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_i18n.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def client(db_session: Session):
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _create_i18n_form(db: Session, token: str) -> tuple[Form, str]:
    """创建带 i18n 配置的已发布表单。"""
    token_hash = hash_token(token)
    prefix = token[:8]

    form = Form(
        name="i18n_test_form",
        title="满意度调查",
        description="请对我们的服务进行评价",
        definition={
            "fields": [
                {
                    "id": "f1",
                    "type": "text",
                    "label": "您的姓名",
                    "placeholder": "请输入姓名",
                    "description": "必填",
                    "required": True,
                    "order": 0,
                },
                {
                    "id": "f2",
                    "type": "select",
                    "label": "满意度",
                    "placeholder": "",
                    "description": "",
                    "required": True,
                    "order": 1,
                    "config": {
                        "options": [
                            {"label": "非常满意", "value": "5"},
                            {"label": "满意", "value": "4"},
                            {"label": "一般", "value": "3"},
                            {"label": "不满意", "value": "2"},
                        ],
                    },
                },
                {
                    "id": "f3",
                    "type": "textarea",
                    "label": "建议",
                    "placeholder": "请输入您的建议",
                    "description": "选填",
                    "required": False,
                    "order": 2,
                },
            ],
            "layout": {
                "columns": 1,
                "submit_text": "提交",
                "success_message": "感谢您的填写！",
            },
            "i18n": {
                "supported_languages": ["zh", "en"],
                "default_language": "zh",
                "translations": {
                    "en": {
                        "fields": {
                            "f1": {
                                "label": "Your Name",
                                "placeholder": "Enter your name",
                                "description": "Required",
                            },
                            "f2": {
                                "label": "Satisfaction",
                                "placeholder": "",
                                "description": "",
                            },
                        },
                        "layout": {
                            "submit_text": "Submit",
                            "success_message": "Thank you!",
                        },
                    },
                },
            },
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


class TestFormI18n:
    """表单多语言测试套件。"""

    def test_no_lang_returns_default(self, client: TestClient, db_session: Session):
        """无 lang 参数时返回默认语言（中文）。"""
        _, token = _create_i18n_form(db_session, "i18n_default_token")
        resp = client.get(f"/form/{token}")
        assert resp.status_code == 200
        data = resp.json()
        fields = data["fields"]
        assert fields[0]["label"] == "您的姓名"
        assert fields[0]["placeholder"] == "请输入姓名"
        assert fields[1]["label"] == "满意度"
        assert data["layout"]["submit_text"] == "提交"

    def test_lang_en_returns_english(self, client: TestClient, db_session: Session):
        """?lang=en 返回英文翻译。"""
        _, token = _create_i18n_form(db_session, "i18n_en_token")
        resp = client.get(f"/form/{token}?lang=en")
        assert resp.status_code == 200
        data = resp.json()
        fields = data["fields"]
        # f1 有英文翻译
        assert fields[0]["label"] == "Your Name"
        assert fields[0]["placeholder"] == "Enter your name"
        assert fields[0]["description"] == "Required"
        # f2 有英文翻译
        assert fields[1]["label"] == "Satisfaction"
        # f3 没有英文翻译，fallback 到默认
        assert fields[2]["label"] == "建议"
        # layout 翻译
        assert data["layout"]["submit_text"] == "Submit"
        assert data["layout"]["success_message"] == "Thank you!"

    def test_accept_language_header(self, client: TestClient, db_session: Session):
        """Accept-Language 头触发语言解析。"""
        _, token = _create_i18n_form(db_session, "i18n_accept_lang_token")
        resp = client.get(
            f"/form/{token}",
            headers={"Accept-Language": "en-US,en;q=0.9"},
        )
        assert resp.status_code == 200
        data = resp.json()
        fields = data["fields"]
        assert fields[0]["label"] == "Your Name"

    def test_accept_language_zh_no_change(self, client: TestClient, db_session: Session):
        """Accept-Language zh 不触发翻译（已是默认语言）。"""
        _, token = _create_i18n_form(db_session, "i18n_zh_accept_token")
        resp = client.get(
            f"/form/{token}",
            headers={"Accept-Language": "zh-CN,zh;q=0.9"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["fields"][0]["label"] == "您的姓名"
        assert data["layout"]["submit_text"] == "提交"

    def test_partial_translation_fallback(self, client: TestClient, db_session: Session):
        """f3 没有英文翻译时 fallback 到中文默认值。"""
        _, token = _create_i18n_form(db_session, "i18n_fallback_token")
        resp = client.get(f"/form/{token}?lang=en")
        assert resp.status_code == 200
        fields = resp.json()["fields"]
        # f3 没有翻译 → 使用中文默认值
        assert fields[2]["label"] == "建议"
        assert fields[2]["placeholder"] == "请输入您的建议"

    def test_unknown_lang_returns_default(self, client: TestClient, db_session: Session):
        """未知语言参数返回默认语言。"""
        _, token = _create_i18n_form(db_session, "i18n_unknown_token")
        resp = client.get(f"/form/{token}?lang=fr")
        assert resp.status_code == 200
        data = resp.json()
        # 默认语言是中文
        assert data["fields"][0]["label"] == "您的姓名"

    def test_no_i18n_config_normal(self, client: TestClient, db_session: Session):
        """没有 i18n 配置的表单，?lang=en 不影响返回。"""
        token_hash = hash_token("no_i18n_token")
        form = Form(
            name="no_i18n_form",
            title="无多语言表单",
            definition={
                "fields": [
                    {"id": "f1", "type": "text", "label": "测试", "required": True},
                ],
                "layout": {"submit_text": "提交"},
            },
            status="published",
        )
        db_session.add(form)
        db_session.flush()
        share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix="no_i18n_")
        db_session.add(share)
        db_session.commit()

        resp = client.get("/form/no_i18n_token?lang=en")
        assert resp.status_code == 200
        assert resp.json()["fields"][0]["label"] == "测试"

    def test_definition_with_i18n_field_accepted(
        self, client: TestClient, db_session: Session
    ):
        """包含 i18n 字段的 definition JSON 在公开端点中正常处理。"""
        # 直接通过公开端点验证 i18n 字段不影响字段解析
        _, token = _create_i18n_form(db_session, "i18n_def_token")
        resp = client.get(f"/form/{token}")
        assert resp.status_code == 200
        # i18n 配置存在于 definition 中但不影响 fields 返回
        assert len(resp.json()["fields"]) == 3

    def test_translation_empty_string_fallback(
        self, client: TestClient, db_session: Session
    ):
        """翻译中空字符串 placeholder 表示 fallback 到默认语言。"""
        _, token = _create_i18n_form(db_session, "i18n_empty_token")
        resp = client.get(f"/form/{token}?lang=en")
        assert resp.status_code == 200
        fields = resp.json()["fields"]
        # f2 翻译中 placeholder="" → fallback 到中文默认值 ""
        # （原值也是空字符串，所以不变）
        assert fields[1]["placeholder"] == ""
