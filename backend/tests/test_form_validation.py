"""Run65 P3-1: phone / url / id_card 字段校验测试。

覆盖：_validate_field_answer 对三种新字段类型的各种有效/无效输入，
以及可选配置参数（format / schemes / country）的生效。
"""
from __future__ import annotations

import pytest

from app.routers.form_public import _validate_field_answer


# ── helpers ──

def _field(ftype: str, label: str = "测试字段", required: bool = False, **cfg) -> dict:
    """构造一个 field dict 供 _validate_field_answer 使用。"""
    return {"id": "f1", "type": ftype, "label": label, "required": required, "config": cfg}


def _valid_cn_id() -> str:
    """生成一个校验位正确的中国 18 位身份证号。"""
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check_chars = "10X98765432"
    base = "11010119900307001"  # 17 位
    total = sum(int(base[i]) * weights[i] for i in range(17))
    return base + check_chars[total % 11]


# ── phone: cn format ──

class TestPhoneCN:
    """中国手机号校验（默认 format="cn"）。"""

    @pytest.mark.parametrize("phone", [
        "13800138000",
        "+86-13800138000",
        "138 0013 8000",
        "010-12345678",
        "0755-12345678",
    ])
    def test_valid_cn(self, phone: str):
        assert _validate_field_answer(_field("phone", format="cn"), phone) is None

    @pytest.mark.parametrize("phone", [
        "12345",          # 太短
        "23800138000",    # 非法开头
        "abcdefghijk",    # 非数字
        "",               # 空 (required=False, 空跳过)
        "138001380001",   # 12 位
    ])
    def test_invalid_cn(self, phone: str):
        result = _validate_field_answer(_field("phone", format="cn"), phone)
        if phone == "":
            assert result is None  # 空值非必填跳过
        else:
            assert result is not None

    def test_required_empty(self):
        result = _validate_field_answer(_field("phone", required=True, format="cn"), "")
        assert result is not None
        assert "必填" in result

    def test_non_string(self):
        result = _validate_field_answer(_field("phone"), 1234567890)
        assert result is not None
        assert "文本" in result


# ── phone: intl format ──

class TestPhoneIntl:
    """国际电话号码校验（format="intl"）。"""

    @pytest.mark.parametrize("phone", [
        "+1-202-555-0123",
        "+44 20 7946 0958",
        "+86 13800138000",
        "2025550123",
        "+33 1 23 45 67 89",
    ])
    def test_valid_intl(self, phone: str):
        assert _validate_field_answer(_field("phone", format="intl"), phone) is None

    @pytest.mark.parametrize("phone", [
        "1234567",   # 7 位，太短
        "abcdefgh",  # 非数字
        "123",       # 太短
    ])
    def test_invalid_intl(self, phone: str):
        result = _validate_field_answer(_field("phone", format="intl"), phone)
        assert result is not None


# ── url ──

class TestUrl:
    """URL 格式校验。"""

    @pytest.mark.parametrize("url", [
        "https://example.com",
        "http://localhost:3000/path",
        "https://docs.example.com/a/b?c=1#top",
        "https://192.168.1.1:8080/api",
        "http://example.com/path/to/resource.html",
    ])
    def test_valid_url(self, url: str):
        assert _validate_field_answer(_field("url"), url) is None

    @pytest.mark.parametrize("url", [
        "ftp://files.example.com",          # 默认不支持 ftp
        "not-a-url",                        # 无协议
        "https://",                          # 无域名
        "javascript:alert(1)",              # 伪协议
        "",                                 # 空 (非必填跳过)
    ])
    def test_invalid_url(self, url: str):
        result = _validate_field_answer(_field("url"), url)
        if url == "":
            assert result is None
        else:
            assert result is not None

    def test_custom_schemes(self):
        """自定义 schemes 配置生效：仅允许 http。"""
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
        assert "必填" in result

    def test_non_string(self):
        result = _validate_field_answer(_field("url"), 12345)
        assert result is not None
        assert "文本" in result


# ── id_card ──

class TestIdCard:
    """中国身份证号校验（含 GB 11643-1999 校验位算法）。"""

    def test_valid_id_card(self):
        """使用程序生成的有效身份证号。"""
        valid_id = _valid_cn_id()
        assert len(valid_id) == 18
        assert _validate_field_answer(_field("id_card", country="cn"), valid_id) is None

    @pytest.mark.parametrize("id_val", [
        "1101011990030700123",  # 19 位
        "11010119900307001",   # 17 位
        "110101199003071",     # 15 位
        "abcdefghij12345678",  # 含字母（非校验位位置）
        "11010119900307001Y",  # 校验位无效字符
    ])
    def test_invalid_id_card(self, id_val: str):
        result = _validate_field_answer(_field("id_card", country="cn"), id_val)
        assert result is not None

    def test_id_card_wrong_checksum(self):
        """校验位错误的身份证号。"""
        valid = _valid_cn_id()
        # 翻转最后一位
        wrong_check = "X" if valid[-1] != "X" else "1"
        wrong_id = valid[:-1] + wrong_check
        result = _validate_field_answer(_field("id_card", country="cn"), wrong_id)
        assert result is not None
        assert "校验位" in result

    def test_id_card_with_spaces_and_dashes(self):
        """带空格或横线的身份证号应自动去除后校验。"""
        valid = _valid_cn_id()
        spaced = f"{valid[:6]} {valid[6:14]} {valid[14:]}"
        assert _validate_field_answer(_field("id_card", country="cn"), spaced) is None

        dashed = f"{valid[:6]}-{valid[6:14]}-{valid[14:]}"
        assert _validate_field_answer(_field("id_card", country="cn"), dashed) is None

    def test_required_empty(self):
        result = _validate_field_answer(_field("id_card", required=True, country="cn"), "")
        assert result is not None
        assert "必填" in result

    def test_non_string(self):
        result = _validate_field_answer(_field("id_card"), 123456789012345678)
        assert result is not None
        assert "文本" in result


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