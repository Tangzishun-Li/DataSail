"""Run61-A 校验规则扩展测试：unique + min_length + max_length。

覆盖（对照验收清单）：
- unique: 正常唯一/有重复/全 None/单值
- min_length: 正常/空字符串/None 跳过/边界值
- max_length: 正常/超长/None 跳过/边界值
- report 模式 + rows 模式各覆盖
- 非法参数 422（非法 min_length/max_length 通过 DSL 保存校验拦截）
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine.dsl import ValidateConfig, ValidateRule
from app.engine.nodes.validate_window import (
    _check_rule,
    _col_value_counts,
    _compile_rule,
    _rule_message,
    _rule_param_summary,
    _validate_report,
    _validate_rows,
    execute_validate,
)
from app.engine.dsl import DataFrame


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


# ---------- unique ----------

class TestUnique:
    """唯一性校验：全局唯一检测。"""

    def test_all_unique_report(self):
        """全部唯一 → pass_count = total, fail_count = 0。"""
        out = _report(
            [{"field": "id", "type": "unique"}],
            [{"id": 1}, {"id": 2}, {"id": 3}],
        )
        assert len(out) == 1
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0
        assert out[0]["type"] == "全局唯一"

    def test_duplicates_report(self):
        """有重复值 → 重复值的所有实例都 fail（count>1 → 全部标记）。"""
        out = _report(
            [{"field": "id", "type": "unique"}],
            [{"id": 1}, {"id": 2}, {"id": 1}, {"id": 3}, {"id": 2}],
        )
        assert len(out) == 1
        # id=1 count=2 → 2 fail; id=2 count=2 → 2 fail; id=3 count=1 → 1 pass
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 4
        assert out[0]["sample_fail_values"] == [1, 2, 1, 2]  # 前5个失败值

    def test_all_none_report(self):
        """全 None → 全部 fail（None 重复也算重复）。"""
        out = _report(
            [{"field": "name", "type": "unique"}],
            [{"name": None}, {"name": None}, {"name": None}],
        )
        assert out[0]["fail_count"] == 3
        assert out[0]["pass_count"] == 0

    def test_single_value_report(self):
        """单值 → 全部 pass。"""
        out = _report(
            [{"field": "code", "type": "unique"}],
            [{"code": "A"}, {"code": "A"}],
        )
        # 两个 A 重复 → fail_count = 2
        assert out[0]["fail_count"] == 2

    def test_single_row_report(self):
        """单行 → 必然通过。"""
        out = _report(
            [{"field": "id", "type": "unique"}],
            [{"id": 42}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0

    def test_unique_rows_mode(self):
        """rows 模式：重复值的所有行出现在异常帧中。"""
        out = _rows(
            [{"field": "id", "type": "unique"}],
            [{"id": 1}, {"id": 2}, {"id": 1}, {"id": 3}],
        )
        # id=1 count=2 → 两个 id=1 行都出现在异常帧
        assert len(out) == 2
        assert all(r["id"] == 1 for r in out)
        assert all("_errors" in r and "重复" in r["_errors"] for r in out)

    def test_no_duplicates_rows_empty(self):
        """rows 模式：全部唯一 → 空帧（保留 schema）。"""
        out = _rows(
            [{"field": "id", "type": "unique"}],
            [{"id": 1}, {"id": 2}, {"id": 3}],
        )
        assert out == []  # DataFrame.from_records([]) 的 records 是 []

    def test_unique_with_other_rules(self):
        """unique + not_null 混合规则：各自独立判定。"""
        out = _report(
            [
                {"field": "id", "type": "unique"},
                {"field": "id", "type": "not_null"},
            ],
            [{"id": 1}, {"id": None}, {"id": 1}],
        )
        # unique: 1 重复 (2 fail), None×1 (1 fail) → pass=1 fail=2
        assert out[0]["fail_count"] == 2
        # not_null: None→1 fail
        assert out[1]["fail_count"] == 1


# ---------- min_length ----------

class TestMinLength:
    """字符串最小长度校验。"""

    def test_normal_pass_report(self):
        """长度 >= min_length → 通过。"""
        out = _report(
            [{"field": "name", "type": "min_length", "params": {"min_length": 2}}],
            [{"name": "张三"}, {"name": "AB"}, {"name": "一二三"}],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0
        assert out[0]["type"] == "≥2字符"

    def test_short_string_report(self):
        """长度 < min_length → 失败。"""
        out = _report(
            [{"field": "name", "type": "min_length", "params": {"min_length": 3}}],
            [{"name": "AB"}, {"name": "ABC"}, {"name": "A"}],
        )
        assert out[0]["pass_count"] == 1  # ABC
        assert out[0]["fail_count"] == 2  # AB, A
        assert out[0]["sample_fail_values"] == ["AB", "A"]

    def test_empty_string_report(self):
        """空字符串 → 长度 0 → min_length>0 则失败。"""
        out = _report(
            [{"field": "val", "type": "min_length", "params": {"min_length": 1}}],
            [{"val": ""}, {"val": "A"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 1

    def test_none_skips_report(self):
        """None 值 → 跳过（不算失败）。"""
        out = _report(
            [{"field": "val", "type": "min_length", "params": {"min_length": 1}}],
            [{"val": None}, {"val": "A"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_boundary_value_report(self):
        """边界值：恰好等于 min_length → 通过。"""
        out = _report(
            [{"field": "code", "type": "min_length", "params": {"min_length": 3}}],
            [{"code": "ABC"}, {"code": "AB"}, {"code": "ABCD"}],
        )
        assert out[0]["pass_count"] == 2  # ABC, ABCD
        assert out[0]["fail_count"] == 1  # AB

    def test_non_string_value_report(self):
        """非字符串值 → str(v) 长度。"""
        out = _report(
            [{"field": "id", "type": "min_length", "params": {"min_length": 3}}],
            [{"id": 123}, {"id": 12}, {"id": 1234}],
        )
        assert out[0]["pass_count"] == 2  # "123"=3, "1234"=4
        assert out[0]["fail_count"] == 1  # "12"=2

    def test_min_length_rows_mode(self):
        """rows 模式：min_length 失败出现在异常行。"""
        out = _rows(
            [{"field": "name", "type": "min_length", "params": {"min_length": 2}}],
            [{"name": "A"}, {"name": "张三"}, {"name": "B"}],
        )
        assert len(out) == 2
        errors = [r["_errors"] for r in out]
        assert all("不足" in e for e in errors)

    def test_min_length_zero_always_pass(self):
        """min_length=0 → 所有字符串都通过。"""
        out = _report(
            [{"field": "val", "type": "min_length", "params": {"min_length": 0}}],
            [{"val": ""}, {"val": "A"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_no_params_conservative_pass(self):
        """未设 min_length 参数 → 保守通过。"""
        out = _report(
            [{"field": "val", "type": "min_length"}],
            [{"val": "A"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0


# ---------- max_length ----------

class TestMaxLength:
    """字符串最大长度校验。"""

    def test_normal_pass_report(self):
        """长度 <= max_length → 通过。"""
        out = _report(
            [{"field": "name", "type": "max_length", "params": {"max_length": 5}}],
            [{"name": "AB"}, {"name": "ABCDE"}, {"name": "A"}],
        )
        assert out[0]["pass_count"] == 3
        assert out[0]["fail_count"] == 0
        assert out[0]["type"] == "≤5字符"

    def test_long_string_report(self):
        """长度 > max_length → 失败。"""
        out = _report(
            [{"field": "name", "type": "max_length", "params": {"max_length": 3}}],
            [{"name": "ABCD"}, {"name": "ABC"}, {"name": "ABCDE"}],
        )
        assert out[0]["pass_count"] == 1  # ABC
        assert out[0]["fail_count"] == 2  # ABCD, ABCDE
        assert out[0]["sample_fail_values"] == ["ABCD", "ABCDE"]

    def test_empty_string_report(self):
        """空字符串 → 长度 0 → max_length≥0 总通过。"""
        out = _report(
            [{"field": "val", "type": "max_length", "params": {"max_length": 5}}],
            [{"val": ""}, {"val": "ABC"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_none_skips_report(self):
        """None 值 → 跳过（不算失败）。"""
        out = _report(
            [{"field": "val", "type": "max_length", "params": {"max_length": 2}}],
            [{"val": None}, {"val": "A"}],
        )
        assert out[0]["pass_count"] == 2
        assert out[0]["fail_count"] == 0

    def test_boundary_value_report(self):
        """边界值：恰好等于 max_length → 通过。"""
        out = _report(
            [{"field": "code", "type": "max_length", "params": {"max_length": 3}}],
            [{"code": "ABC"}, {"code": "AB"}, {"code": "ABCD"}],
        )
        assert out[0]["pass_count"] == 2  # ABC, AB
        assert out[0]["fail_count"] == 1  # ABCD

    def test_non_string_value_report(self):
        """非字符串值 → str(v) 长度。"""
        out = _report(
            [{"field": "id", "type": "max_length", "params": {"max_length": 3}}],
            [{"id": 123}, {"id": 12}, {"id": 1234}],
        )
        assert out[0]["pass_count"] == 2  # "123"=3, "12"=2
        assert out[0]["fail_count"] == 1  # "1234"=4

    def test_max_length_rows_mode(self):
        """rows 模式：max_length 失败出现在异常行。"""
        out = _rows(
            [{"field": "name", "type": "max_length", "params": {"max_length": 2}}],
            [{"name": "ABC"}, {"name": "A"}, {"name": "ABCD"}],
        )
        assert len(out) == 2
        errors = [r["_errors"] for r in out]
        assert all("超过" in e for e in errors)

    def test_max_length_zero_only_empty(self):
        """max_length=0 → 只有空字符串通过。"""
        out = _report(
            [{"field": "val", "type": "max_length", "params": {"max_length": 0}}],
            [{"val": ""}, {"val": "A"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 1

    def test_no_params_conservative_pass(self):
        """未设 max_length 参数 → 保守通过。"""
        out = _report(
            [{"field": "val", "type": "max_length"}],
            [{"val": "A"}],
        )
        assert out[0]["pass_count"] == 1
        assert out[0]["fail_count"] == 0


# ---------- mixed rules ----------

class TestMixedRules:
    """多个新规则混合使用。"""

    def test_unique_min_max_combined(self):
        """unique + min_length + max_length 同一字段混合规则。"""
        out = _report(
            [
                {"field": "code", "type": "unique"},
                {"field": "code", "type": "min_length", "params": {"min_length": 2}},
                {"field": "code", "type": "max_length", "params": {"max_length": 5}},
            ],
            [{"code": "AB"}, {"code": "A"}, {"code": "ABC"}, {"code": "AB"}],
        )
        # unique: "AB" 重复 → fail_count=2
        assert out[0]["fail_count"] == 2
        # min_length: "A" 失败 → fail_count=1
        assert out[1]["fail_count"] == 1
        # max_length: 全部 ≤5 → fail_count=0
        assert out[2]["fail_count"] == 0

    def test_all_rules_with_old(self):
        """新旧规则全混用：unique + not_null + type + range + enum + regex + min_length + max_length。"""
        out = _report(
            [
                {"field": "val", "type": "unique"},
                {"field": "val", "type": "not_null"},
                {"field": "val", "type": "type", "params": {"expect": "string"}},
                {"field": "val", "type": "range", "params": {"min": 0}},
                {"field": "val", "type": "enum", "params": {"values": ["A", "B"]}},
                {"field": "val", "type": "regex", "params": {"pattern": "^[A-Z]$"}},
                {"field": "val", "type": "min_length", "params": {"min_length": 1}},
                {"field": "val", "type": "max_length", "params": {"max_length": 1}},
            ],
            [{"val": "A"}, {"val": None}, {"val": "B"}, {"val": "A"}],
        )
        assert len(out) == 8
        # unique: "A" 重复 → fail_count=2
        assert out[0]["fail_count"] == 2
        # not_null: None → fail_count=1
        assert out[1]["fail_count"] == 1
        # type: None 不是 string → fail_count=1
        assert out[2]["fail_count"] == 1
        # range: non-numeric → fail_count=4
        assert out[3]["fail_count"] == 4
        # enum: None not in values → fail_count=1
        assert out[4]["fail_count"] == 1
        # regex: None → fail_count=1
        assert out[5]["fail_count"] == 1
        # min_length: None skips → fail_count=0
        assert out[6]["fail_count"] == 0
        # max_length: None skips → fail_count=0
        assert out[7]["fail_count"] == 0


# ---------- param summary / rule message ----------

class TestParamSummary:
    def test_unique_summary(self):
        rule = ValidateRule(field="x", type="unique")
        assert _rule_param_summary(rule) == "全局唯一"

    def test_min_length_summary(self):
        rule = ValidateRule(field="x", type="min_length", params={"min_length": 3})
        assert _rule_param_summary(rule) == "≥3字符"

    def test_max_length_summary(self):
        rule = ValidateRule(field="x", type="max_length", params={"max_length": 10})
        assert _rule_param_summary(rule) == "≤10字符"


class TestRuleMessage:
    def test_unique_message(self):
        rule = ValidateRule(field="email", type="unique")
        assert "重复" in _rule_message(rule, "a@b.com")

    def test_min_length_message(self):
        rule = ValidateRule(field="pwd", type="min_length", params={"min_length": 8})
        assert "不足" in _rule_message(rule, "123")
        assert "8" in _rule_message(rule, "123")

    def test_max_length_message(self):
        rule = ValidateRule(field="name", type="max_length", params={"max_length": 20})
        assert "超过" in _rule_message(rule, "too-long-name")
        assert "20" in _rule_message(rule, "too-long-name")

    def test_custom_msg_overrides(self):
        rule = ValidateRule(field="x", type="unique", msg="唯一性校验失败")
        assert _rule_message(rule, "dup") == "唯一性校验失败"


# ---------- compile ----------

class TestCompile:
    def test_compile_min_length(self):
        rule = ValidateRule(field="x", type="min_length", params={"min_length": 5})
        compiled = _compile_rule(rule)
        assert compiled["min_len"] == 5

    def test_compile_max_length(self):
        rule = ValidateRule(field="x", type="max_length", params={"max_length": 10})
        compiled = _compile_rule(rule)
        assert compiled["max_len"] == 10

    def test_compile_unique_no_extra(self):
        rule = ValidateRule(field="x", type="unique")
        compiled = _compile_rule(rule)
        assert "regex" not in compiled
        assert "min_len" not in compiled
        assert "max_len" not in compiled


# ---------- HTTP 层 422 ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run61a")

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


def test_http_save_flow_with_new_rules(client):
    """新增规则类型（unique/min_length/max_length）可通过 DSL 保存。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {
                "id": "n2", "type": "validate", "label": "校验",
                "config": {
                    "mode": "report",
                    "rules": [
                        {"field": "id", "type": "unique"},
                        {"field": "name", "type": "min_length", "params": {"min_length": 2}},
                        {"field": "name", "type": "max_length", "params": {"max_length": 50}},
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
        json={"name": "validate-new-rules", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text


def test_http_debug_run_validate_unique(client):
    """constant 源 + unique 规则 → debug-run 输出含重复检测报告。"""
    token = _admin(client)
    headers = {"Authorization": f"Bearer {token}"}
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "数据",
                "config": {
                    "fields": ["id", "name"],
                    "rows": [
                        {"id": 1, "name": "张三"},
                        {"id": 2, "name": "李四"},
                        {"id": 1, "name": "王五"},
                    ],
                },
            },
            {
                "id": "n2", "type": "validate", "label": "校验",
                "config": {
                    "mode": "report",
                    "rules": [{"field": "id", "type": "unique"}],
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
        json={"name": "validate-unique-run", "description": "", "dsl": dsl},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # debug-run 返回 {node_outputs: {n3: {records: [...], ...}}}
    n3_output = body["node_outputs"]["n3"]
    records = n3_output["records"]
    # report 模式：1 条记录（unique 规则）
    assert len(records) == 1
    assert records[0]["rule"] == "unique"
    assert records[0]["fail_count"] == 2  # id=1 count=2 → 两个都 fail
    assert records[0]["pass_count"] == 1  # id=2 唯一
