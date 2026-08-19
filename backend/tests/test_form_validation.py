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
