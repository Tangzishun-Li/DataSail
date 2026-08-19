"""Run64-D 校验规则扩展测试：date + ip_address + credit_card。

覆盖（对照验收清单）：
- date: ISO 格式通过 / 非日期失败 / 自定义 format (DD/MM/YYYY) / 自动检测多格式
- ip_address: IPv4 通过 / IPv6 通过 / 非法 IP 失败 / 空值跳过
- credit_card: Visa/Mastercard 测试号通过 / 非法号失败 / 带空格/横杠通过
- report 模式 + rows 模式各覆盖
- None / 空字符串跳过
"""
from __future__ import annotations

import pytest

from app.engine.dsl import DataFrame, ValidateConfig, ValidateRule
from app.engine.nodes.validate_window import (
    _check_rule,
    _compile_rule,
    _luhn_check,
    _rule_message,
    _rule_param_summary,
    _validate_report,
    _validate_rows,
    execute_validate,
)


# ---------- helpers ----------

def _report(rules: list[dict], records: list[dict]) -> list[dict]:
    """快速构造 report 模式输出。"""
    cfg = ValidateConfig(mode="report", rules=[ValidateRule(**r) for r in rules])
    df = DataFrame.from_records(records)
    out = execute_validate(cfg, df)
    return out.records


def _rows(rules: list[dict], records: list[dict]) -> list[dict]:
    """快速构造 rows 模式输出。"""
    cfg = ValidateConfig(mode="rows", rules=[ValidateRule(**r) for r in rules])
    df = DataFrame.from_records(records)
    out = execute_validate(cfg, df)
    return out.records


# ---------- Luhn ----------

class TestLuhn:
    """Luhn 算法单元测试。"""

    def test_valid_visa(self):
        """Visa 测试号 4111111111111111 通过 Luhn。"""
        assert _luhn_check("4111111111111111") is True

    def test_valid_mastercard(self):
        """Mastercard 测试号 5500000000000004 通过 Luhn。"""
        assert _luhn_check("5500000000000004") is True

    def test_invalid_number(self):
        """非法号码 1234567890 不通过 Luhn。"""
        assert _luhn_check("1234567890") is False


# ---------- date ----------

class TestDate:
    """日期格式校验。"""

    def test_iso_format_pass(self):
        """ISO 格式 YYYY-MM-DD 通过。"""
        out = _report(
            [{"field": "dob", "type": "date"}],
            [{"dob": "2025-06-15"}, {"dob": "2000-12-31"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_non_date_fail(self):
        """非日期字符串失败。"""
        out = _report(
            [{"field": "dob", "type": "date"}],
            [{"dob": "not-a-date"}, {"dob": "2025-13-01"}],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 2
        assert "not-a-date" in out[0]["sample_fail_values"]

    def test_custom_format_ddmmyyyy(self):
        """自定义 format DD/MM/YYYY 通过。"""
        out = _report(
            [{"field": "dt", "type": "date", "params": {"format": "%d/%m/%Y"}}],
            [{"dt": "15/06/2025"}, {"dt": "31/12/2000"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_custom_format_wrong_style_fail(self):
        """格式不匹配时失败。"""
        out = _report(
            [{"field": "dt", "type": "date", "params": {"format": "%d/%m/%Y"}}],
            [{"dt": "2025-06-15"}],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 1

    def test_auto_detect_yyyymmdd(self):
        """自动检测 YYYY/MM/DD 通过。"""
        out = _report(
            [{"field": "dt", "type": "date"}],
            [{"dt": "2025/06/15"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_auto_detect_with_time(self):
        """自动检测带时间的格式通过。"""
        out = _report(
            [{"field": "dt", "type": "date"}],
            [{"dt": "2025-06-15 14:30:00"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_none_skip(self):
        """None 跳过。"""
        out = _report(
            [{"field": "dt", "type": "date"}],
            [{"dt": None}, {"dt": "2025-01-01"}],
        )
        assert out[0]["pass_count"] == 2  # None 跳过算 pass
        assert out[0]["fail_count"] == 0

    def test_empty_string_skip(self):
        """空字符串跳过。"""
        out = _report(
            [{"field": "dt", "type": "date"}],
            [{"dt": ""}, {"dt": "2025-01-01"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_rows_mode_fail(self):
        """rows 模式下失败行带 _errors。"""
        out = _rows(
            [{"field": "dt", "type": "date"}],
            [{"dt": "bad"}, {"dt": "2025-01-01"}],
        )
        assert len(out) == 1
        assert "日期格式" in out[0]["_errors"]

    def test_param_summary_with_format(self):
        """带 format 的 param_summary。"""
        rule = ValidateRule(field="dt", type="date", params={"format": "%Y-%m-%d"})
        assert _rule_param_summary(rule) == "日期格式(%Y-%m-%d)"

    def test_param_summary_auto_detect(self):
        """无 format 的 param_summary。"""
        rule = ValidateRule(field="dt", type="date")
        assert _rule_param_summary(rule) == "日期格式(自动检测)"

    def test_rule_message_with_format(self):
        """失败消息包含 format。"""
        rule = ValidateRule(field="dt", type="date", params={"format": "%d/%m/%Y"})
        msg = _rule_message(rule, "bad")
        assert "dt" in msg
        assert "%d/%m/%Y" in msg

    def test_rule_message_auto(self):
        """无 format 的失败消息。"""
        rule = ValidateRule(field="dt", type="date")
        msg = _rule_message(rule, "bad")
        assert "dt" in msg
        assert "日期格式" in msg


# ---------- ip_address ----------

class TestIpAddress:
    """IP 地址校验。"""

    def test_ipv4_pass(self):
        """IPv4 地址通过。"""
        out = _report(
            [{"field": "ip", "type": "ip_address"}],
            [{"ip": "192.168.1.1"}, {"ip": "10.0.0.1"}, {"ip": "255.255.255.255"}],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_ipv6_pass(self):
        """IPv6 地址通过。"""
        out = _report(
            [{"field": "ip", "type": "ip_address"}],
            [{"ip": "::1"}, {"ip": "fe80::1"}, {"ip": "2001:db8::1"}],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_invalid_ip_fail(self):
        """非法 IP 失败。"""
        out = _report(
            [{"field": "ip", "type": "ip_address"}],
            [{"ip": "999.999.999.999"}, {"ip": "not-an-ip"}, {"ip": "256.1.1.1"}],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 3

    def test_none_skip(self):
        """None 跳过。"""
        out = _report(
            [{"field": "ip", "type": "ip_address"}],
            [{"ip": None}, {"ip": "1.1.1.1"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_empty_string_skip(self):
        """空字符串跳过。"""
        out = _report(
            [{"field": "ip", "type": "ip_address"}],
            [{"ip": ""}, {"ip": "1.1.1.1"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_rows_mode_fail(self):
        """rows 模式下失败行带 _errors。"""
        out = _rows(
            [{"field": "ip", "type": "ip_address"}],
            [{"ip": "bad"}, {"ip": "1.1.1.1"}],
        )
        assert len(out) == 1
        assert "IP 地址" in out[0]["_errors"]

    def test_param_summary(self):
        """param_summary 无参数。"""
        rule = ValidateRule(field="ip", type="ip_address")
        assert _rule_param_summary(rule) == "IP地址格式"

    def test_rule_message(self):
        """失败消息。"""
        rule = ValidateRule(field="ip", type="ip_address")
        msg = _rule_message(rule, "bad")
        assert "IP 地址" in msg


# ---------- credit_card ----------

class TestCreditCard:
    """信用卡号（Luhn）校验。"""

    def test_visa_pass(self):
        """Visa 测试号通过。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "4111111111111111"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_mastercard_pass(self):
        """Mastercard 测试号通过。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "5500000000000004"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_with_spaces_pass(self):
        """带空格的卡号通过。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "4111 1111 1111 1111"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_with_dashes_pass(self):
        """带横杠的卡号通过。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "4111-1111-1111-1111"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_invalid_number_fail(self):
        """非法卡号失败。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "1234567890"}, {"cc": "1111111111"}],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 2

    def test_non_numeric_fail(self):
        """非数字字符串失败。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "not-a-card"}],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 1

    def test_none_skip(self):
        """None 跳过。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": None}, {"cc": "4111111111111111"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_empty_string_skip(self):
        """空字符串跳过。"""
        out = _report(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": ""}, {"cc": "4111111111111111"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_rows_mode_fail(self):
        """rows 模式下失败行带 _errors。"""
        out = _rows(
            [{"field": "cc", "type": "credit_card"}],
            [{"cc": "bad"}, {"cc": "4111111111111111"}],
        )
        assert len(out) == 1
        assert "Luhn" in out[0]["_errors"]

    def test_param_summary(self):
        """param_summary 无参数。"""
        rule = ValidateRule(field="cc", type="credit_card")
        assert _rule_param_summary(rule) == "信用卡号(Luhn)"

    def test_rule_message(self):
        """失败消息。"""
        rule = ValidateRule(field="cc", type="credit_card")
        msg = _rule_message(rule, "bad")
        assert "Luhn" in msg


# ---------- combined report + rows ----------

class TestCombined:
    """date/ip_address/credit_card 在 report 和 rows 模式下的综合场景。"""

    def test_report_multi_rules(self):
        """report 模式多规则同时校验。"""
        out = _report(
            [
                {"field": "dob", "type": "date"},
                {"field": "ip", "type": "ip_address"},
                {"field": "cc", "type": "credit_card"},
            ],
            [
                {"dob": "2025-01-01", "ip": "1.1.1.1", "cc": "4111111111111111"},
                {"dob": "bad", "ip": "bad", "cc": "bad"},
            ],
        )
        assert len(out) == 3
        # date: 1 pass, 1 fail
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 1
        # ip: 1 pass, 1 fail
        assert out[1]["pass_count"] == 1
        assert out[1]["fail_count"] == 1
        # cc: 1 pass, 1 fail
        assert out[2]["pass_count"] == 1
        assert out[2]["fail_count"] == 1

    def test_rows_multi_rules(self):
        """rows 模式：只有不通过的行才出现。"""
        out = _rows(
            [
                {"field": "dob", "type": "date"},
                {"field": "ip", "type": "ip_address"},
            ],
            [
                {"dob": "2025-01-01", "ip": "1.1.1.1"},
                {"dob": "bad", "ip": "bad"},
                {"dob": "2025-02-02", "ip": "2.2.2.2"},
            ],
        )
        assert len(out) == 1
        assert "日期格式" in out[0]["_errors"]
        assert "IP 地址" in out[0]["_errors"]


# ---------- DSL validation ----------

class TestDslValidation:
    """DSL 层面验证新规则类型合法。"""

    def test_validate_rule_types_accept_new(self):
        """新规则类型在 validator 中合法（不会 422）。"""
        from app.engine.validator import VALIDATE_RULE_TYPES
        for t in ("date", "ip_address", "credit_card"):
            assert t in VALIDATE_RULE_TYPES
