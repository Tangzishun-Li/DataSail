"""Run63-C 校验规则测试：positive + negative（数值非负/非正）。

覆盖（对照验收清单）：
- positive 正数通过、零失败、负数失败、非数值失败、None 失败、bool 失败
- negative 负数通过、零失败、正数失败、非数值失败、None 失败、bool 失败
- report 模式统计 + rows 模式异常行
- 自定义 msg 覆盖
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


# ---------- positive ----------

class TestPositive:
    """严格正数校验：value > 0 通过。"""

    def test_positive_integers_pass(self):
        """正整数通过。"""
        out = _report(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": 1},
                {"amount": 100},
                {"amount": 999999},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_positive_floats_pass(self):
        """正小数通过。"""
        out = _report(
            [{"field": "price", "type": "positive"}],
            [
                {"price": 0.01},
                {"price": 3.14},
                {"price": 100.0},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_zero_fails(self):
        """零值失败。"""
        out = _report(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": 0},
                {"amount": 0.0},
                {"amount": 1},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2
        assert out[0]["sample_fail_values"] == [0, 0.0]

    def test_negative_fails(self):
        """负数失败。"""
        out = _report(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": -1},
                {"amount": -100.5},
                {"amount": 5},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2

    def test_non_numeric_fails(self):
        """非数值（字符串）失败。"""
        out = _report(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": "hello"},
                {"amount": "123"},
                {"amount": 10},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2

    def test_none_fails(self):
        """None 判失败。"""
        out = _report(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": None},
                {"amount": 1},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 1

    def test_bool_fails(self):
        """bool 判失败。"""
        out = _report(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": True},
                {"amount": False},
                {"amount": 1},
            ],
        )
        # bool 类型 → isinstance(value, bool) → False
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2

    def test_positive_param_summary(self):
        """参数摘要。"""
        rule = ValidateRule(field="amount", type="positive")
        assert _rule_param_summary(rule) == "严格正数(>0)"

    def test_positive_error_message(self):
        """错误信息。"""
        rule = ValidateRule(field="amount", type="positive")
        msg = _rule_message(rule, 0)
        assert "amount" in msg
        assert "> 0" in msg

    def test_positive_custom_msg(self):
        """自定义 msg 覆盖。"""
        rule = ValidateRule(field="amount", type="positive", msg="金额必须为正")
        assert _rule_message(rule, 0) == "金额必须为正"


# ---------- negative ----------

class TestNegative:
    """严格负数校验：value < 0 通过。"""

    def test_negative_integers_pass(self):
        """负整数通过。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": -1},
                {"change": -100},
                {"change": -999999},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_negative_floats_pass(self):
        """负小数通过。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": -0.01},
                {"change": -3.14},
                {"change": -100.0},
            ],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0

    def test_zero_fails(self):
        """零值失败。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": 0},
                {"change": 0.0},
                {"change": -1},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2
        assert out[0]["sample_fail_values"] == [0, 0.0]

    def test_positive_fails(self):
        """正数失败。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": 1},
                {"change": 100.5},
                {"change": -5},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2

    def test_non_numeric_fails(self):
        """非数值失败。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": "hello"},
                {"change": "-123"},
                {"change": -10},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2

    def test_none_fails(self):
        """None 判失败。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": None},
                {"change": -1},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 1

    def test_bool_fails(self):
        """bool 判失败。"""
        out = _report(
            [{"field": "change", "type": "negative"}],
            [
                {"change": True},
                {"change": False},
                {"change": -1},
            ],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2

    def test_negative_param_summary(self):
        """参数摘要。"""
        rule = ValidateRule(field="change", type="negative")
        assert _rule_param_summary(rule) == "严格负数(<0)"

    def test_negative_error_message(self):
        """错误信息。"""
        rule = ValidateRule(field="change", type="negative")
        msg = _rule_message(rule, 0)
        assert "change" in msg
        assert "< 0" in msg

    def test_negative_custom_msg(self):
        """自定义 msg 覆盖。"""
        rule = ValidateRule(field="change", type="negative", msg="变动值必须为负")
        assert _rule_message(rule, 0) == "变动值必须为负"


# ---------- report / rows mode ----------

class TestPositiveNegativeReportMode:
    """report 模式：positive + negative 混合统计。"""

    def test_mixed_report(self):
        """同一数据帧同时用 positive 和 negative 校验不同字段。"""
        out = _report(
            [
                {"field": "income", "type": "positive"},
                {"field": "expense", "type": "negative"},
            ],
            [
                {"income": 100, "expense": -50},
                {"income": 0, "expense": 0},
                {"income": -10, "expense": 10},
            ],
        )
        assert len(out) == 2
        # income: 1 pass (100), 2 fail (0, -10)
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 2
        # expense: 1 pass (-50), 2 fail (0, 10)
        assert out[1]["pass_count"] == 1
        assert out[1]["fail_count"] == 2


class TestPositiveNegativeRowsMode:
    """rows 模式：异常行输出。"""

    def test_rows_positive(self):
        """positive 失败出现在 rows 模式异常行。"""
        out = _rows(
            [{"field": "amount", "type": "positive"}],
            [
                {"amount": 10},
                {"amount": 0},
                {"amount": -5},
            ],
        )
        assert len(out) == 2
        assert all("_errors" in r and "正数" in r["_errors"] for r in out)

    def test_rows_negative(self):
        """negative 失败出现在 rows 模式异常行。"""
        out = _rows(
            [{"field": "change", "type": "negative"}],
            [
                {"change": -10},
                {"change": 0},
                {"change": 5},
            ],
        )
        assert len(out) == 2
        assert all("_errors" in r and "负数" in r["_errors"] for r in out)

    def test_rows_all_pass_empty(self):
        """全部通过时 rows 模式输出空帧。"""
        out = _rows(
            [{"field": "amount", "type": "positive"}],
            [{"amount": 1}, {"amount": 2}],
        )
        assert out == []


# ---------- compile ----------

class TestCompile:
    """编译规则参数。"""

    def test_compile_positive_no_extra(self):
        rule = ValidateRule(field="x", type="positive")
        compiled = _compile_rule(rule)
        assert "regex" not in compiled
        assert "min_len" not in compiled

    def test_compile_negative_no_extra(self):
        rule = ValidateRule(field="x", type="negative")
        compiled = _compile_rule(rule)
        assert "regex" not in compiled
        assert "min_len" not in compiled


# ---------- HTTP 层 422 ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run63c")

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


def test_http_save_flow_with_positive_negative(client):
    """新增规则类型（positive/negative）可通过 DSL 保存。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {
                "id": "n2", "type": "validate", "label": "校验",
                "config": {
                    "mode": "report",
                    "rules": [
                        {"field": "amount", "type": "positive"},
                        {"field": "change", "type": "negative"},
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
        json={"name": "validate-pos-neg", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text


def test_http_debug_run_validate_positive(client):
    """constant 源 + positive 规则 → debug-run 输出含正数检测报告。"""
    token = _admin(client)
    headers = {"Authorization": f"Bearer {token}"}
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "数据",
                "config": {
                    "rows": [
                        {"amount": 100},
                        {"amount": 0},
                        {"amount": -50},
                    ],
                },
            },
            {
                "id": "n2", "type": "validate", "label": "校验",
                "config": {
                    "mode": "report",
                    "rules": [{"field": "amount", "type": "positive"}],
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
        json={"name": "debug-positive", "description": "", "dsl": dsl},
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
    assert result.get("node_outputs") is not None
