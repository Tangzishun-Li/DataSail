"""money 字段校验测试（Run65 P3-4）。

覆盖：有效金额、超出 min/max、精度不匹配、不同货币格式。
直接测试 _validate_field_answer() 单元函数。
"""
from __future__ import annotations

from app.routers.form_public import _validate_field_answer


def _field(label: str = "金额", config: dict | None = None, required: bool = False) -> dict:
    """构造 money 字段定义。"""
    return {
        "id": "f_money1",
        "type": "money",
        "label": label,
        "required": required,
        "config": config or {"currency": "CNY", "precision": 2},
    }


# ── 有效金额 ──


class TestMoneyValid:
    def test_integer(self):
        """整数金额通过校验。"""
        assert _validate_field_answer(_field(), 100) is None

    def test_float(self):
        """浮点金额通过校验。"""
        assert _validate_field_answer(_field(), 99.99) is None

    def test_zero(self):
        """零值通过校验。"""
        assert _validate_field_answer(_field(), 0) is None

    def test_string_number(self):
        """字符串形式的数字通过校验（前端可能传字符串）。"""
        assert _validate_field_answer(_field(), "123.45") is None

    def test_large_amount(self):
        """大金额通过校验。"""
        assert _validate_field_answer(_field(), 99999999.99) is None

    def test_precision_two(self):
        """精度 2 位小数的合法值。"""
        assert _validate_field_answer(_field(config={"precision": 2}), 123.45) is None

    def test_precision_zero(self):
        """精度 0（整数）通过校验。"""
        assert _validate_field_answer(_field(config={"precision": 0}), 100) is None

    def test_precision_five(self):
        """精度 5 位小数的合法值。"""
        assert _validate_field_answer(_field(config={"precision": 5}), 1.12345) is None


# ── 无效类型 ──


class TestMoneyInvalidType:
    def test_string_not_number(self):
        """非数字字符串报错。"""
        err = _validate_field_answer(_field(), "abc")
        assert err is not None
        assert "数字" in err

    def test_boolean(self):
        """布尔值在 Python 中是 int 子类（True == 1），通过数字校验。"""
        assert _validate_field_answer(_field(), True) is None

    def test_list(self):
        """列表报错。"""
        err = _validate_field_answer(_field(), [1, 2, 3])
        assert err is not None
        assert "数字" in err


# ── min/max 范围 ──


class TestMoneyMinMax:
    def test_below_min(self):
        """低于 min 报错。"""
        err = _validate_field_answer(
            _field(config={"min": 10, "precision": 2}), 5
        )
        assert err is not None
        assert "不能小于 10" in err

    def test_above_max(self):
        """高于 max 报错。"""
        err = _validate_field_answer(
            _field(config={"max": 100, "precision": 2}), 200
        )
        assert err is not None
        assert "不能大于 100" in err

    def test_at_min(self):
        """恰好等于 min 通过。"""
        assert _validate_field_answer(
            _field(config={"min": 10, "precision": 2}), 10
        ) is None

    def test_at_max(self):
        """恰好等于 max 通过。"""
        assert _validate_field_answer(
            _field(config={"max": 100, "precision": 2}), 100
        ) is None

    def test_min_max_range(self):
        """范围内通过。"""
        assert _validate_field_answer(
            _field(config={"min": 0, "max": 1000, "precision": 2}), 500
        ) is None


# ── 精度校验 ──


class TestMoneyPrecision:
    def test_precision_two_pass(self):
        """2 位小数通过。"""
        assert _validate_field_answer(
            _field(config={"precision": 2}), 99.99
        ) is None

    def test_precision_two_fail(self):
        """超过 2 位小数报错。"""
        err = _validate_field_answer(
            _field(config={"precision": 2}), 99.999
        )
        assert err is not None
        assert "2 位小数" in err

    def test_precision_zero_fail(self):
        """精度 0 时小数报错。"""
        err = _validate_field_answer(
            _field(config={"precision": 0}), 99.5
        )
        assert err is not None
        assert "0 位小数" in err

    def test_precision_one_pass(self):
        """1 位小数通过。"""
        assert _validate_field_answer(
            _field(config={"precision": 1}), 99.5
        ) is None

    def test_precision_one_fail(self):
        """超过 1 位小数报错。"""
        err = _validate_field_answer(
            _field(config={"precision": 1}), 99.55
        )
        assert err is not None
        assert "1 位小数" in err


# ── 不同货币（精度可能不同）──


class TestMoneyCurrency:
    def test_usd(self):
        """USD 2 位小数通过。"""
        field = _field(config={"currency": "USD", "precision": 2})
        assert _validate_field_answer(field, 49.99) is None

    def test_jpy_precision_zero(self):
        """JPY 通常 0 位小数（日元无辅币）。"""
        field = _field(config={"currency": "JPY", "precision": 0})
        assert _validate_field_answer(field, 1000) is None

    def test_eur_precision(self):
        """EUR 2 位小数通过。"""
        field = _field(config={"currency": "EUR", "precision": 2})
        assert _validate_field_answer(field, 1234.56) is None


# ── 必填 ──


class TestMoneyRequired:
    def test_required_empty(self):
        """必填字段空值报错。"""
        err = _validate_field_answer(_field(required=True), None)
        assert err is not None
        assert "必填" in err

    def test_required_value(self):
        """必填字段有值通过。"""
        assert _validate_field_answer(_field(required=True), 100) is None

    def test_optional_empty(self):
        """非必填字段空值通过。"""
        assert _validate_field_answer(_field(required=False), None) is None
        assert _validate_field_answer(_field(required=False), "") is None
