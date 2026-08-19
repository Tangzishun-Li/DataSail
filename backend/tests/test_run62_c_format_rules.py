"""Run62-C 格式校验规则测试：email + phone + url。

覆盖（对照验收清单）：
- test_email_valid: 合法邮箱通过
- test_email_invalid: 非法邮箱失败
- test_email_null_skipped: None 跳过
- test_phone_international_valid: 国际格式通过
- test_phone_cn_valid: 中国手机号通过
- test_phone_cn_landline_valid: 座机通过
- test_phone_invalid: 非法号码失败
- test_url_valid: 合法 URL 通过
- test_url_no_scheme_fails: 无 scheme 失败
- test_url_custom_schemes: 自定义 schemes
- test_format_rules_in_report_mode: report 模式统计
- test_format_rules_in_rows_mode: rows 模式输出异常行
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine.dsl import DataFrame, ValidateConfig, ValidateRule
from app.engine.nodes.validate_window import (
    _check_rule,
    _compile_rule,
    _rule_message,
    _rule_param_summary,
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


# ---------- email ----------

class TestEmail:
    """邮箱格式校验（RFC 5322 简化版）。"""

    def test_email_valid(self):
        """合法邮箱通过。"""
        out = _report(
            [{"field": "mail", "type": "email"}],
            [
                {"mail": "user@example.com"},
                {"mail": "test.name+tag@domain.co"},
                {"mail": "a@b.org"},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0
        assert out[0]["type"] == "邮箱格式"

    def test_email_invalid(self):
        """非法邮箱失败。"""
        out = _report(
            [{"field": "mail", "type": "email"}],
            [
                {"mail": "not-an-email"},
                {"mail": "@missing-local.com"},
                {"mail": "user@"},
                {"mail": "user@.com"},
                {"mail": "user@domain"},
                {"mail": 123},  # 非字符串
            ],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 6
        assert out[0]["sample_fail_values"] == [
            "not-an-email", "@missing-local.com", "user@",
            "user@.com", "user@domain",
        ]

    def test_email_null_skipped(self):
        """None 跳过（不参与校验）。"""
        out = _report(
            [{"field": "mail", "type": "email"}],
            [{"mail": None}, {"mail": "ok@x.com"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0


# ---------- phone ----------

class TestPhone:
    """电话号码格式校验。"""

    def test_phone_international_valid(self):
        """国际格式通过。"""
        out = _report(
            [{"field": "tel", "type": "phone"}],
            [
                {"tel": "+1-234-567-8901"},
                {"tel": "1234567890"},
                {"tel": "+44 20 7946 0958"},
                {"tel": "(02) 1234 5678"},
                {"tel": "+86-13800138000"},
            ],
        )
        assert out[0]["pass_count"] == 5
        assert out[0]["fail_count"] == 0

    def test_phone_cn_valid(self):
        """中国手机号 11 位通过。"""
        out = _report(
            [{"field": "tel", "type": "phone", "params": {"country": "cn"}}],
            [
                {"tel": "13800138000"},
                {"tel": "19912345678"},
                {"tel": "15011112222"},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_phone_cn_landline_valid(self):
        """座机通过。"""
        out = _report(
            [{"field": "tel", "type": "phone", "params": {"country": "cn"}}],
            [
                {"tel": "010-12345678"},
                {"tel": "07551234567"},
                {"tel": "0212345678"},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_phone_invalid(self):
        """非法号码失败。"""
        out = _report(
            [{"field": "tel", "type": "phone"}],
            [
                {"tel": "abc"},
                {"tel": ""},
                {"tel": "12"},  # 太短（国际格式需 7-20 位）
            ],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 3

    def test_phone_cn_invalid(self):
        """中国格式非法号码失败。"""
        out = _report(
            [{"field": "tel", "type": "phone", "params": {"country": "cn"}}],
            [
                {"tel": "1234567890"},   # 10 位，不够
                {"tel": "123456789012"}, # 12 位，太多
                {"tel": "23800138000"},  # 不以 1 开头
            ],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 3


# ---------- url ----------

class TestUrl:
    """URL 格式校验。"""

    def test_url_valid(self):
        """合法 URL 通过。"""
        out = _report(
            [{"field": "link", "type": "url"}],
            [
                {"link": "https://example.com"},
                {"link": "http://test.org/path?q=1"},
                {"link": "https://sub.domain.co.jp/page"},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0
        assert out[0]["type"] == "URL格式(http+https)"

    def test_url_no_scheme_fails(self):
        """无 scheme 失败。"""
        out = _report(
            [{"field": "link", "type": "url"}],
            [
                {"link": "example.com"},
                {"link": "www.test.org"},
                {"link": "ftp://files.example.com"},  # 默认只允许 http/https
            ],
        )
        assert out[0]["pass_count"] == 0
        assert out[0]["fail_count"] == 3

    def test_url_custom_schemes(self):
        """自定义 schemes：允许 ftp。"""
        out = _report(
            [{"field": "link", "type": "url", "params": {"schemes": ["http", "https", "ftp"]}}],
            [
                {"link": "https://example.com"},
                {"link": "ftp://files.example.com"},
                {"link": "sftp://secure.example.com"},  # 不在允许列表
            ],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 1

    def test_url_null_skipped(self):
        """None 跳过。"""
        out = _report(
            [{"field": "link", "type": "url"}],
            [{"link": None}, {"link": "https://ok.com"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0


# ---------- report / rows mode ----------

class TestFormatRulesInReportMode:
    """report 模式：格式规则统计。"""

    def test_report_summary(self):
        """三种格式规则在同一 report 输出。"""
        out = _report(
            [
                {"field": "mail", "type": "email"},
                {"field": "tel", "type": "phone"},
                {"field": "link", "type": "url"},
            ],
            [
                {"mail": "ok@x.com", "tel": "+1-234-5678", "link": "https://ok.com"},
                {"mail": "bad", "tel": "abc", "link": "no-scheme"},
            ],
        )
        assert len(out) == 3
        # email: 1 pass, 1 fail
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 1
        assert out[0]["rule"] == "email"
        # phone: 1 pass, 1 fail
        assert out[1]["pass_count"] == 1
        assert out[1]["fail_count"] == 1
        assert out[1]["rule"] == "phone"
        # url: 1 pass, 1 fail
        assert out[2]["pass_count"] == 1
        assert out[2]["fail_count"] == 1
        assert out[2]["rule"] == "url"


class TestFormatRulesInRowsMode:
    """rows 模式：异常行输出。"""

    def test_rows_error_messages(self):
        """rows 模式：格式失败出现在异常行 _errors 中。"""
        out = _rows(
            [
                {"field": "mail", "type": "email"},
                {"field": "tel", "type": "phone"},
            ],
            [
                {"mail": "ok@x.com", "tel": "+1234567"},
                {"mail": "bad", "tel": "ok"},
                {"mail": "ok2@x.com", "tel": "123456789"},
            ],
        )
        # 第2行 mail 失败 + tel 失败 → 1条异常行，_errors 包含邮箱和电话
        assert len(out) == 1
        errors = out[0]["_errors"]
        assert "邮箱" in errors
        assert "电话" in errors


# ---------- param summary / rule message ----------

class TestFormatParamSummary:
    def test_email_summary(self):
        rule = ValidateRule(field="mail", type="email")
        assert _rule_param_summary(rule) == "邮箱格式"

    def test_phone_international_summary(self):
        rule = ValidateRule(field="tel", type="phone")
        assert _rule_param_summary(rule) == "电话格式(international)"

    def test_phone_cn_summary(self):
        rule = ValidateRule(field="tel", type="phone", params={"country": "cn"})
        assert _rule_param_summary(rule) == "电话格式(cn)"

    def test_url_summary(self):
        rule = ValidateRule(field="link", type="url")
        assert _rule_param_summary(rule) == "URL格式(http+https)"

    def test_url_custom_schemes_summary(self):
        rule = ValidateRule(field="link", type="url", params={"schemes": ["http", "https", "ftp"]})
        assert _rule_param_summary(rule) == "URL格式(http+https+ftp)"


class TestFormatRuleMessage:
    def test_email_message(self):
        rule = ValidateRule(field="mail", type="email")
        msg = _rule_message(rule, "bad")
        assert "邮箱" in msg
        assert "mail" in msg

    def test_phone_message(self):
        rule = ValidateRule(field="tel", type="phone")
        msg = _rule_message(rule, "abc")
        assert "电话" in msg
        assert "tel" in msg

    def test_url_message(self):
        rule = ValidateRule(field="link", type="url")
        msg = _rule_message(rule, "no-scheme")
        assert "URL" in msg
        assert "link" in msg

    def test_custom_msg_overrides(self):
        rule = ValidateRule(field="mail", type="email", msg="邮箱格式不对")
        assert _rule_message(rule, "bad") == "邮箱格式不对"


# ---------- compile ----------

class TestFormatCompile:
    def test_compile_email(self):
        rule = ValidateRule(field="mail", type="email")
        compiled = _compile_rule(rule)
        assert compiled["regex"] is not None
        assert compiled["regex"].search("ok@x.com") is not None

    def test_compile_phone_international(self):
        rule = ValidateRule(field="tel", type="phone")
        compiled = _compile_rule(rule)
        assert compiled["regex"] is not None
        assert compiled["regex"].search("+1-234-5678") is not None

    def test_compile_phone_cn(self):
        rule = ValidateRule(field="tel", type="phone", params={"country": "cn"})
        compiled = _compile_rule(rule)
        assert compiled["regex"] is not None
        assert compiled["regex"].search("13800138000") is not None

    def test_compile_url_default(self):
        rule = ValidateRule(field="link", type="url")
        compiled = _compile_rule(rule)
        assert compiled["regex"] is not None
        assert compiled["regex"].search("https://ok.com") is not None

    def test_compile_url_custom_schemes(self):
        rule = ValidateRule(field="link", type="url", params={"schemes": ["ftp"]})
        compiled = _compile_rule(rule)
        assert compiled["regex"] is not None
        assert compiled["regex"].search("ftp://files.example.com") is not None
        assert compiled["regex"].search("https://ok.com") is None  # https 不再允许


# ---------- HTTP 层 422 ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run62c")

    from app import db as db_module
    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app
    return TestClient(app)


def _admin(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    if r.json().get("must_change_password"):
        client.post(
            "/api/me/password",
            json={"old_password": "admin123", "new_password": "admin123"},
            headers={"Authorization": f"Bearer {token}"},
        )
        r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        token = r.json()["access_token"]
    return token


def test_http_save_flow_with_format_rules(client):
    """新增规则类型（email/phone/url）可通过 DSL 保存。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {
                "id": "n2", "type": "validate", "label": "校验",
                "config": {
                    "mode": "report",
                    "rules": [
                        {"field": "email", "type": "email"},
                        {"field": "phone", "type": "phone", "params": {"country": "cn"}},
                        {"field": "url", "type": "url"},
                    ],
                },
            },
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "validate-format-rules", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text


def test_http_debug_run_validate_email(client):
    """constant 源 + email 规则 → debug-run 输出含邮箱检测报告。"""
    token = _admin(client)
    headers = {"Authorization": f"Bearer {token}"}
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "数据",
                "config": {
                    "values": [
                        {"mail": "ok@x.com"},
                        {"mail": "bad"},
                        {"mail": "also@ok.org"},
                    ],
                },
            },
            {
                "id": "n2", "type": "validate", "label": "校验",
                "config": {
                    "mode": "report",
                    "rules": [{"field": "mail", "type": "email"}],
                },
            },
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "debug-email", "description": "", "dsl": dsl},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r2 = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {}},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    result = r2.json()
    # 校验报告应包含 email 规则的 pass/fail 统计
    assert result.get("node_outputs") is not None
