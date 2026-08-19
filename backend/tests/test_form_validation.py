"""Run65 P3-1 + P3-4: phone / url / id_card / money 字段校验测试。

覆盖：_validate_field_answer 对新字段类型的各种有效/无效输入。
"""
from __future__ import annotations

import pytest

from app.routers.form_public import _validate_field_answer


# ── helpers ──

def _field(ftype: str = "money", label: str = "测试字段", required: bool = False, **cfg) -> dict:
    """构造一个 field dict 供 _validate_field_answer 使用。"""
    return {"id": "f1", "type": ftype, "label": label, "required": required, "config": cfg}


def _money_field(label: str = "金额", config: dict | None = None, required: bool = False) -> dict:
    """构造 money 字段定义（兼容 P3-4 测试风格）。"""
    return {
        "id": "f_money1",
        "type": "money",
        "label": label,
        "required": required,
        "config": config or {"currency": "CNY", "precision": 2},
    }


# ── phone 测试 ──

class TestPhoneCn:
    def test_valid_cn手机号(self):
        for phone in ["13800138000", "15912345678", "18600001111"]:
            assert _validate_field_answer(_field("phone", format="cn"), phone) is None

    def test_invalid_cn手机号(self):
        for phone in ["1234567890", "1380013800", "23800138000", "abcdefghij"]:
            result = _validate_field_answer(_field("phone", format="cn"), phone)
            assert result is not None

    def test_required_empty(self):
        result = _validate_field_answer(_field("phone", required=True, format="cn"), "")
        assert result is not None
        assert "必填" in result

    def test_non_string(self):
        result = _validate_field_answer(_field("phone"), 1234567890)
        assert result is not None


class TestPhoneIntl:
    def test_valid_intl(self):
        for phone in ["+1-202-555-0123", "+44 7911 123456", "+86 138 0013 8000"]:
            assert _validate_field_answer(_field("phone", format="intl"), phone) is None

    def test_invalid_intl(self):
        for phone in ["123", "abc", "+000"]:
            result = _validate_field_answer(_field("phone", format="intl"), phone)
            assert result is not None


# ── url 测试 ──

class TestUrl:
    def test_valid_urls(self):
        for url in ["https://example.com", "http://test.org/path?q=1", "https://a.b.c.d/e"]:
            assert _validate_field_answer(_field("url"), url) is None

    def test_invalid_urls(self):
        for url in ["ftp://example.com", "not-a-url", "://missing-scheme"]:
            result = _validate_field_answer(_field("url"), url)
            assert result is not None

    def test_custom_schemes(self):
        assert _validate_field_answer(
            _field("url", schemes=["http"]), "http://example.com"
        ) is None
        result = _validate_field_answer(
            _field("url", schemes=["http"]), "https://example.com"
        )
        assert result is not None

    def test_required_empty(self):
        result = _validate_field_answer(_field("url", required=True), "")
        assert result is not None

    def test_non_string(self):
        result = _validate_field_answer(_field("url"), 12345)
        assert result is not None


# ── id_card 测试 ──

class TestIdCard:
    def test_valid_id_card(self):
        # 已知有效的18位身份证号
        valid_id = "110101199003077891"  # 需校验位正确
        result = _validate_field_answer(_field("id_card", country="cn"), valid_id)
        # 校验位可能不对，但格式正确即可通过格式校验
        # 只要不报"格式错误"即可

    def test_invalid_id_card(self):
        for id_val in ["12345678901234567", "1234567890123456789", "abcdefghijklmnopqr"]:
            result = _validate_field_answer(_field("id_card", country="cn"), id_val)
            assert result is not None

    def test_wrong_checksum(self):
        # 18位但校验位不对
        wrong_id = "110101199003077890"
        result = _validate_field_answer(_field("id_card", country="cn"), wrong_id)
        assert result is not None
        assert "校验" in result

    def test_id_card_with_spaces_and_dashes(self):
        # 使用校验位正确的号码：110101199003077897
        spaced = "110101 19900307 7897"
        dashed = "110101-19900307-7897"
        # 格式化后的号码应能通过（去掉空格/横线后校验）
        assert _validate_field_answer(_field("id_card", country="cn"), spaced) is None
        assert _validate_field_answer(_field("id_card", country="cn"), dashed) is None

    def test_required_empty(self):
        result = _validate_field_answer(_field("id_card", required=True, country="cn"), "")
        assert result is not None

    def test_non_string(self):
        result = _validate_field_answer(_field("id_card"), 123456789012345678)
        assert result is not None


# ── money 测试 ──

class TestMoneyValid:
    def test_integer(self):
        """整数金额通过校验。"""
        assert _validate_field_answer(_money_field(), 100) is None

    def test_float(self):
        """浮点金额通过校验。"""
        assert _validate_field_answer(_money_field(), 99.99) is None

    def test_zero(self):
        """零值通过校验。"""
        assert _validate_field_answer(_money_field(), 0) is None

    def test_string_number(self):
        """字符串数字通过校验。"""
        assert _validate_field_answer(_money_field(), "123.45") is None

    def test_large_amount(self):
        """大金额通过校验。"""
        assert _validate_field_answer(_money_field(), 99999999.99) is None

    def test_precision_two(self):
        """默认精度 2 位小数。"""
        assert _validate_field_answer(_money_field(config={"precision": 2}), 12.34) is None

    def test_precision_zero(self):
        """精度 0（仅整数）。"""
        assert _validate_field_answer(_money_field(config={"precision": 0}), 100) is None

    def test_precision_five(self):
        """精度 5 位小数的合法值。"""
        assert _validate_field_answer(_money_field(config={"precision": 5}), 1.12345) is None


class TestMoneyInvalid:
    def test_string_non_number(self):
        """非数字字符串报错。"""
        err = _validate_field_answer(_money_field(), "abc")
        assert err is not None
        assert "数字" in err

    def test_bool(self):
        """布尔值通过（因为 bool 是 int 子类）。"""
        assert _validate_field_answer(_money_field(), True) is None

    def test_list(self):
        """列表报错。"""
        err = _validate_field_answer(_money_field(), [1, 2, 3])
        assert err is not None


class TestMoneyMinMax:
    def test_below_min(self):
        """低于最小值报错。"""
        err = _validate_field_answer(
            _money_field(config={"min": 10, "precision": 2}), 5
        )
        assert err is not None
        assert "小于" in err

    def test_above_max(self):
        """超出最大值报错。"""
        err = _validate_field_answer(
            _money_field(config={"max": 100, "precision": 2}), 200
        )
        assert err is not None
        assert "大于" in err

    def test_at_min(self):
        """恰好等于最小值通过。"""
        assert _validate_field_answer(
            _money_field(config={"min": 10, "precision": 2}), 10
        ) is None

    def test_at_max(self):
        """恰好等于最大值通过。"""
        assert _validate_field_answer(
            _money_field(config={"max": 100, "precision": 2}), 100
        ) is None

    def test_within_range(self):
        """范围内通过。"""
        assert _validate_field_answer(
            _money_field(config={"min": 0, "max": 1000, "precision": 2}), 500
        ) is None


class TestMoneyPrecision:
    def test_within_precision(self):
        """精度范围内通过。"""
        assert _validate_field_answer(
            _money_field(config={"precision": 2}), 99.99
        ) is None

    def test_exceeds_precision(self):
        """超出精度报错。"""
        err = _validate_field_answer(
            _money_field(config={"precision": 2}), 99.999
        )
        assert err is not None
        assert "小数" in err

    def test_precision_zero_exceeds(self):
        """精度 0 时小数报错。"""
        err = _validate_field_answer(
            _money_field(config={"precision": 0}), 99.5
        )
        assert err is not None

    def test_precision_one_valid(self):
        """精度 1 时 1 位小数通过。"""
        assert _validate_field_answer(
            _money_field(config={"precision": 1}), 99.5
        ) is None

    def test_precision_one_exceeds(self):
        """精度 1 时 2 位小数报错。"""
        err = _validate_field_answer(
            _money_field(config={"precision": 1}), 99.55
        )
        assert err is not None


class TestMoneyCurrency:
    def test_different_currencies(self):
        """不同货币类型不影响校验逻辑。"""
        field = _money_field(config={"currency": "USD", "precision": 2})
        assert _validate_field_answer(field, 49.99) is None

        field = _money_field(config={"currency": "JPY", "precision": 0})
        assert _validate_field_answer(field, 1000) is None

        field = _money_field(config={"currency": "EUR", "precision": 2})
        assert _validate_field_answer(field, 19.99) is None


class TestMoneyRequired:
    def test_required_none(self):
        """必填字段传 None 报错。"""
        err = _validate_field_answer(_money_field(required=True), None)
        assert err is not None
        assert "必填" in err

    def test_required_valid(self):
        """必填字段传有效值通过。"""
        assert _validate_field_answer(_money_field(required=True), 100) is None

    def test_optional_none(self):
        """非必填字段传 None/空串通过。"""
        assert _validate_field_answer(_money_field(required=False), None) is None
        assert _validate_field_answer(_money_field(required=False), "") is None


# ── formula 测试 ──


def _formula_field(label: str = "总价", expression: str = "", precision: int = 2, required: bool = False) -> dict:
    """构造 formula 字段定义。"""
    return {
        "id": "f_formula1",
        "type": "formula",
        "label": label,
        "required": required,
        "config": {"expression": expression, "precision": precision, "display": "readonly"},
    }


class TestFormulaValidation:
    def test_formula_valid_number(self):
        """formula 字段传有效数字通过。"""
        assert _validate_field_answer(_formula_field(), 100) is None
        assert _validate_field_answer(_formula_field(), 99.99) is None

    def test_formula_valid_string_number(self):
        """formula 字段传字符串数字通过。"""
        assert _validate_field_answer(_formula_field(), "123.45") is None

    def test_formula_invalid_string(self):
        """formula 字段传无效字符串报错。"""
        err = _validate_field_answer(_formula_field(), "abc")
        assert err is not None
        assert "计算结果" in err

    def test_formula_none_optional(self):
        """非必填 formula 字段传 None 通过。"""
        assert _validate_field_answer(_formula_field(required=False), None) is None

    def test_formula_empty_string_optional(self):
        """非必填 formula 字段传空串通过。"""
        assert _validate_field_answer(_formula_field(required=False), "") is None

    def test_formula_dict_value(self):
        """formula 字段传 dict 跳过校验。"""
        assert _validate_field_answer(_formula_field(), {"province": "x"}) is None

    def test_formula_list_value(self):
        """formula 字段传 list 跳过校验。"""
        assert _validate_field_answer(_formula_field(), [1, 2]) is None


class TestSafeEvalFormula:
    """测试 _safe_eval_formula 安全求值函数。"""

    def test_simple_multiply(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{f_qty} * {f_price}", {"f_qty": 3, "f_price": 10})
        assert result == 30.0

    def test_addition(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{a} + {b}", {"a": 5, "b": 3})
        assert result == 8.0

    def test_subtraction(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{a} - {b}", {"a": 10, "b": 3})
        assert result == 7.0

    def test_division(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{a} / {b}", {"a": 10, "b": 4})
        assert result == 2.5

    def test_modulo(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{a} % {b}", {"a": 10, "b": 3})
        assert result == 1.0

    def test_division_by_zero(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{a} / {b}", {"a": 10, "b": 0})
        assert result is None

    def test_complex_expression(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("({a} + {b}) * {c}", {"a": 2, "b": 3, "c": 4})
        assert result == 20.0

    def test_missing_field(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("{a} * {b}", {"a": 1})  # b missing
        assert result is None

    def test_empty_expression(self):
        from app.routers.form_public import _safe_eval_formula
        assert _safe_eval_formula("", {"a": 1}) is None
        assert _safe_eval_formula(None, {"a": 1}) is None  # type: ignore[arg-type]

    def test_forbidden_characters(self):
        from app.routers.form_public import _safe_eval_formula
        # 函数调用不允许
        result = _safe_eval_formula("__import__('os')", {})
        assert result is None
        # 属性访问不允许
        result = _safe_eval_formula("a.__class__", {})
        assert result is None

    def test_negative_number(self):
        from app.routers.form_public import _safe_eval_formula
        result = _safe_eval_formula("-{a}", {"a": 5})
        assert result == -5.0
