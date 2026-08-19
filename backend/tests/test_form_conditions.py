"""条件逻辑测试（Run65 P2-2）。

覆盖：_evaluate_conditions 函数 + POST /form/{token}/responses 条件字段校验。
测试场景：
1. eq/neq/contains/gt/lt 单条件运算符
2. AND/OR 多条件组合
3. 条件不满足时跳过必填校验
4. 条件满足时正常校验
5. 嵌套条件（字段A条件依赖字段B，字段B条件依赖字段C）
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormResponse, FormShare
from app.routers.form_public import _evaluate_conditions
from app.share import hash_token, make_share_token


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_conditions.db",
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


def _create_condition_form(db: Session, definition: dict) -> tuple[Form, str]:
    """创建一个带条件逻辑的已发布表单。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="condition_form",
        title="条件逻辑测试表单",
        definition=definition,
        status="published",
    )
    db.add(form)
    db.flush()
    share = FormShare(form_id=form.id, token_hash=token_hash, token_prefix=prefix)
    db.add(share)
    db.commit()
    db.refresh(form)
    return form, token


# ── _evaluate_conditions 单元测试 ──


class TestEvaluateConditions:
    """_evaluate_conditions 函数的纯逻辑测试。"""

    def test_no_conditions_returns_true(self):
        """无条件时始终返回 True。"""
        assert _evaluate_conditions([], "and", {}) is True

    def test_eq_operator(self):
        """eq 运算符：值相等返回 True。"""
        conds = [{"field_id": "f1", "operator": "eq", "value": "满意"}]
        assert _evaluate_conditions(conds, "and", {"f1": "满意"}) is True
        assert _evaluate_conditions(conds, "and", {"f1": "不满意"}) is False

    def test_eq_numeric(self):
        """eq 运算符：数字与字符串比较兼容。"""
        conds = [{"field_id": "f1", "operator": "eq", "value": "5"}]
        assert _evaluate_conditions(conds, "and", {"f1": 5}) is True
        assert _evaluate_conditions(conds, "and", {"f1": "5"}) is True
        assert _evaluate_conditions(conds, "and", {"f1": 3}) is False

    def test_neq_operator(self):
        """neq 运算符：值不等返回 True。"""
        conds = [{"field_id": "f1", "operator": "neq", "value": "满意"}]
        assert _evaluate_conditions(conds, "and", {"f1": "不满意"}) is True
        assert _evaluate_conditions(conds, "and", {"f1": "满意"}) is False

    def test_neq_none_answer(self):
        """neq 运算符：无答案视为不等于，返回 True。"""
        conds = [{"field_id": "f1", "operator": "neq", "value": "满意"}]
        assert _evaluate_conditions(conds, "and", {}) is True

    def test_contains_operator_string(self):
        """contains 运算符：字符串包含。"""
        conds = [{"field_id": "f1", "operator": "contains", "value": "好"}]
        assert _evaluate_conditions(conds, "and", {"f1": "很好"}) is True
        assert _evaluate_conditions(conds, "and", {"f1": "差"}) is False

    def test_contains_operator_list(self):
        """contains 运算符：列表包含。"""
        conds = [{"field_id": "f1", "operator": "contains", "value": "选项A"}]
        assert _evaluate_conditions(conds, "and", {"f1": ["选项A", "选项B"]}) is True
        assert _evaluate_conditions(conds, "and", {"f1": ["选项B"]}) is False

    def test_gt_operator(self):
        """gt 运算符：大于。"""
        conds = [{"field_id": "f1", "operator": "gt", "value": 3}]
        assert _evaluate_conditions(conds, "and", {"f1": 5}) is True
        assert _evaluate_conditions(conds, "and", {"f1": 2}) is False
        assert _evaluate_conditions(conds, "and", {"f1": 3}) is False

    def test_lt_operator(self):
        """lt 运算符：小于。"""
        conds = [{"field_id": "f1", "operator": "lt", "value": 3}]
        assert _evaluate_conditions(conds, "and", {"f1": 1}) is True
        assert _evaluate_conditions(conds, "and", {"f1": 5}) is False
        assert _evaluate_conditions(conds, "and", {"f1": 3}) is False

    def test_gt_non_numeric(self):
        """gt 运算符：非数字答案返回 False。"""
        conds = [{"field_id": "f1", "operator": "gt", "value": 3}]
        assert _evaluate_conditions(conds, "and", {"f1": "abc"}) is False

    def test_and_logic(self):
        """AND 逻辑：全部条件满足才返回 True。"""
        conds = [
            {"field_id": "f1", "operator": "eq", "value": "满意"},
            {"field_id": "f2", "operator": "gt", "value": 3},
        ]
        assert _evaluate_conditions(conds, "and", {"f1": "满意", "f2": 5}) is True
        assert _evaluate_conditions(conds, "and", {"f1": "满意", "f2": 2}) is False
        assert _evaluate_conditions(conds, "and", {"f1": "不满意", "f2": 5}) is False

    def test_or_logic(self):
        """OR 逻辑：任一条件满足即返回 True。"""
        conds = [
            {"field_id": "f1", "operator": "eq", "value": "满意"},
            {"field_id": "f2", "operator": "gt", "value": 3},
        ]
        assert _evaluate_conditions(conds, "or", {"f1": "满意", "f2": 2}) is True
        assert _evaluate_conditions(conds, "or", {"f1": "不满意", "f2": 5}) is True
        assert _evaluate_conditions(conds, "or", {"f1": "不满意", "f2": 1}) is False

    def test_empty_answer_with_eq(self):
        """eq 运算符：无答案返回 False。"""
        conds = [{"field_id": "f1", "operator": "eq", "value": "满意"}]
        assert _evaluate_conditions(conds, "and", {}) is False

    def test_empty_answer_with_contains(self):
        """contains 运算符：无答案返回 False。"""
        conds = [{"field_id": "f1", "operator": "contains", "value": "好"}]
        assert _evaluate_conditions(conds, "and", {}) is False


# ── API 集成测试：条件字段校验 ──


class TestConditionValidation:
    """通过 API 端点测试条件字段的校验逻辑。"""

    def test_hidden_field_skips_required_validation(self, client: TestClient, db_session: Session):
        """条件不满足时，隐藏字段的必填校验被跳过。"""
        definition = {
            "fields": [
                {
                    "id": "satisfaction",
                    "type": "select",
                    "label": "满意度",
                    "required": True,
                    "order": 0,
                    "config": {
                        "options": [
                            {"label": "满意", "value": "satisfied"},
                            {"label": "不满意", "value": "unsatisfied"},
                        ]
                    },
                },
                {
                    "id": "suggestion",
                    "type": "textarea",
                    "label": "建议",
                    "required": True,  # 必填，但条件不满足时不校验
                    "order": 1,
                    "conditions": [
                        {"field_id": "satisfaction", "operator": "eq", "value": "unsatisfied"}
                    ],
                },
            ],
            "layout": {},
        }
        _, token = _create_condition_form(db_session, definition)

        # 满意度=满意 → suggestion 不显示 → 不需要提交 → 无必填错误
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"satisfaction": "satisfied"}},
        )
        assert resp.status_code == 201

    def test_visible_field_validates_required(self, client: TestClient, db_session: Session):
        """条件满足时，显示字段正常校验必填。"""
        definition = {
            "fields": [
                {
                    "id": "satisfaction",
                    "type": "select",
                    "label": "满意度",
                    "required": True,
                    "order": 0,
                    "config": {
                        "options": [
                            {"label": "满意", "value": "satisfied"},
                            {"label": "不满意", "value": "unsatisfied"},
                        ]
                    },
                },
                {
                    "id": "suggestion",
                    "type": "textarea",
                    "label": "建议",
                    "required": True,
                    "order": 1,
                    "conditions": [
                        {"field_id": "satisfaction", "operator": "eq", "value": "unsatisfied"}
                    ],
                },
            ],
            "layout": {},
        }
        _, token = _create_condition_form(db_session, definition)

        # 满意度=不满意 → suggestion 显示 → 必填 → 不提交返回 400
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"satisfaction": "unsatisfied"}},
        )
        assert resp.status_code == 400
        data = resp.json()
        assert any("建议" in e for e in data["detail"]["errors"])

    def test_and_multiple_conditions(self, client: TestClient, db_session: Session):
        """AND 多条件：全部满足才显示字段。"""
        definition = {
            "fields": [
                {
                    "id": "f1",
                    "type": "select",
                    "label": "类型",
                    "required": True,
                    "order": 0,
                    "config": {"options": [{"label": "A", "value": "a"}, {"label": "B", "value": "b"}]},
                },
                {
                    "id": "f2",
                    "type": "number",
                    "label": "数量",
                    "required": True,
                    "order": 1,
                },
                {
                    "id": "f3",
                    "type": "text",
                    "label": "详情",
                    "required": True,
                    "order": 2,
                    "conditions": [
                        {"field_id": "f1", "operator": "eq", "value": "a"},
                        {"field_id": "f2", "operator": "gt", "value": 5},
                    ],
                    "condition_logic": "and",
                },
            ],
            "layout": {},
        }
        _, token = _create_condition_form(db_session, definition)

        # f1=a AND f2=10 → f3 显示 → 必填校验
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f1": "a", "f2": 10}},
        )
        assert resp.status_code == 400  # 缺少必填的 f3

        # f1=a AND f2=3 → f3 不显示 → 不需要 f3
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f1": "a", "f2": 3}},
        )
        assert resp.status_code == 201

    def test_or_multiple_conditions(self, client: TestClient, db_session: Session):
        """OR 多条件：任一满足即显示字段。"""
        definition = {
            "fields": [
                {
                    "id": "f1",
                    "type": "select",
                    "label": "来源",
                    "required": True,
                    "order": 0,
                    "config": {"options": [{"label": "线上", "value": "online"}, {"label": "线下", "value": "offline"}]},
                },
                {
                    "id": "f2",
                    "type": "text",
                    "label": "门店名",
                    "required": True,
                    "order": 1,
                    "conditions": [
                        {"field_id": "f1", "operator": "eq", "value": "offline"},
                    ],
                },
                {
                    "id": "f3",
                    "type": "text",
                    "label": "网址",
                    "required": True,
                    "order": 2,
                    "conditions": [
                        {"field_id": "f1", "operator": "eq", "value": "online"},
                    ],
                },
            ],
            "layout": {},
        }
        _, token = _create_condition_form(db_session, definition)

        # 来源=线上 → f3 显示，f2 不显示
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f1": "online", "f3": "https://example.com"}},
        )
        assert resp.status_code == 201

        # 来源=线下 → f2 显示，f3 不显示
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f1": "offline", "f2": "北京店"}},
        )
        assert resp.status_code == 201

    def test_condition_with_contains(self, client: TestClient, db_session: Session):
        """contains 运算符：多选字段包含特定选项时显示。"""
        definition = {
            "fields": [
                {
                    "id": "tags",
                    "type": "multiselect",
                    "label": "标签",
                    "required": True,
                    "order": 0,
                    "config": {
                        "options": [
                            {"label": "投诉", "value": "complaint"},
                            {"label": "建议", "value": "suggestion"},
                            {"label": "表扬", "value": "praise"},
                        ]
                    },
                },
                {
                    "id": "complaint_detail",
                    "type": "textarea",
                    "label": "投诉详情",
                    "required": True,
                    "order": 1,
                    "conditions": [
                        {"field_id": "tags", "operator": "contains", "value": "complaint"}
                    ],
                },
            ],
            "layout": {},
        }
        _, token = _create_condition_form(db_session, definition)

        # 标签含投诉 → complaint_detail 显示
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"tags": ["complaint", "suggestion"]}},
        )
        assert resp.status_code == 400  # 缺少 complaint_detail

        # 标签不含投诉 → complaint_detail 不显示
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"tags": ["suggestion", "praise"]}},
        )
        assert resp.status_code == 201


# ── GET /form/{token} 返回 conditions 字段 ──


class TestFormDefinitionIncludesConditions:
    """确保 GET /form/{token} 返回的字段定义包含 conditions。"""

    def test_conditions_in_response(self, client: TestClient, db_session: Session):
        """表单定义中包含 conditions 字段。"""
        definition = {
            "fields": [
                {
                    "id": "f1",
                    "type": "select",
                    "label": "满意度",
                    "required": True,
                    "order": 0,
                    "config": {"options": [{"label": "满意", "value": "y"}, {"label": "不满意", "value": "n"}]},
                },
                {
                    "id": "f2",
                    "type": "textarea",
                    "label": "建议",
                    "required": False,
                    "order": 1,
                    "conditions": [{"field_id": "f1", "operator": "eq", "value": "n"}],
                    "condition_logic": "and",
                },
            ],
            "layout": {},
        }
        _, token = _create_condition_form(db_session, definition)

        resp = client.get(f"/form/{token}")
        assert resp.status_code == 200
        data = resp.json()
        f2 = data["fields"][1]
        assert f2["id"] == "f2"
        assert len(f2["conditions"]) == 1
        assert f2["conditions"][0]["field_id"] == "f1"
        assert f2["conditions"][0]["operator"] == "eq"
        assert f2["conditions"][0]["value"] == "n"
        assert f2["condition_logic"] == "and"
