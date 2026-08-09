"""E1 数据校验节点单测：每规则类型 + 两模式 + 边界 + validator 非法配置。"""
from __future__ import annotations

from typing import Any, Literal

import pytest

from app.engine import Edge, Flow, Node
from app.engine.dsl import DataFrame, ValidateConfig, ValidateRule
from app.engine.nodes import execute_validate
from app.engine.validator import DslValidationError, validate


def _df(records):
    return DataFrame.from_records(records)


def _vc(mode: Literal["report", "rows"], rules: list[dict[str, Any]]) -> ValidateConfig:
    return ValidateConfig(mode=mode, rules=[ValidateRule(**r) for r in rules])


# ---------- 单规则：not_null ----------

def test_not_null_report():
    df = _df([{"a": 1}, {"a": None}, {"a": ""}, {"a": "  "}, {"a": 0}])
    out = execute_validate(_vc("report", [{"field": "a", "type": "not_null"}]), df)
    assert out.records[0]["field"] == "a"
    assert out.records[0]["rule"] == "not_null"
    assert out.records[0]["pass_count"] == 2  # 1 与 0
    assert out.records[0]["fail_count"] == 3  # None / "" / "  "
    assert out.records[0]["sample_fail_values"] == [None, "", "  "]


def test_not_null_rows():
    df = _df([{"a": 1}, {"a": None}, {"a": "x"}])
    out = execute_validate(_vc("rows", [{"field": "a", "type": "not_null"}]), df)
    assert out.row_count == 1
    assert out.records[0]["a"] is None
    assert out.records[0]["_errors"] == "字段 a 不能为空"
    # 原字段保留 + _errors 追加
    assert [c.name for c in out.schema] == ["a", "_errors"]


def test_not_null_rows_custom_msg():
    df = _df([{"a": None}])
    out = execute_validate(
        _vc("rows", [{"field": "a", "type": "not_null", "msg": "库存不能为空"}]), df
    )
    assert out.records[0]["_errors"] == "库存不能为空"


# ---------- 单规则：type ----------

def test_type_rule():
    df = _df([{"v": 7}, {"v": 7.5}, {"v": "7"}, {"v": True}, {"v": None}])
    cfg = _vc("report", [{"field": "v", "type": "type", "params": {"expect": "integer"}}])
    out = execute_validate(cfg, df)
    row = out.records[0]
    assert row["pass_count"] == 1  # 只有 7
    assert row["fail_count"] == 4
    assert row["type"] == "expect=integer"


def test_type_float_accepts_int():
    df = _df([{"v": 7}, {"v": 7.5}, {"v": "x"}])
    out = execute_validate(
        _vc("report", [{"field": "v", "type": "type", "params": {"expect": "float"}}]), df
    )
    assert out.records[0]["pass_count"] == 2
    assert out.records[0]["fail_count"] == 1


def test_type_string_and_boolean():
    df = _df([{"v": "ok"}, {"v": 1}, {"v": True}])
    out = execute_validate(
        _vc("report", [{"field": "v", "type": "type", "params": {"expect": "string"}}]), df
    )
    assert out.records[0]["pass_count"] == 1  # 只有 "ok"
    out = execute_validate(
        _vc("report", [{"field": "v", "type": "type", "params": {"expect": "boolean"}}]), df
    )
    assert out.records[0]["pass_count"] == 1  # 只有 True


# ---------- 单规则：range ----------

def test_range_min_max():
    df = _df([{"n": 0}, {"n": 50}, {"n": 100}, {"n": 101}, {"n": -1}, {"n": "50"}, {"n": None}])
    out = execute_validate(
        _vc("report", [{"field": "n", "type": "range", "params": {"min": 0, "max": 100}}]), df
    )
    row = out.records[0]
    assert row["pass_count"] == 3  # 0 / 50 / 100（闭区间）
    assert row["fail_count"] == 4  # 101 / -1 / "50" / None
    assert row["type"] == "min=0, max=100"


def test_range_min_only_and_rows():
    df = _df([{"n": 5}, {"n": -5}, {"n": "x"}])
    out = execute_validate(
        _vc("rows", [{"field": "n", "type": "range", "params": {"min": 0}}]), df
    )
    assert out.row_count == 2
    assert out.records[0]["_errors"] == "字段 n 需满足 ≥ 0"
    assert out.records[1]["_errors"] == "字段 n 需满足 ≥ 0"


# ---------- 单规则：enum ----------

def test_enum_rule():
    df = _df([{"s": "PAID"}, {"s": "REFUNDED"}, {"s": "PENDING"}, {"s": None}])
    out = execute_validate(
        _vc("report", [{"field": "s", "type": "enum", "params": {"values": ["PAID", "REFUNDED"]}}]), df
    )
    row = out.records[0]
    assert row["pass_count"] == 2
    assert row["fail_count"] == 2
    assert row["type"] == "values=['PAID', 'REFUNDED']（2项）"


def test_enum_rows_message():
    df = _df([{"s": "PAID"}, {"s": "PENDING"}])
    out = execute_validate(
        _vc("rows", [{"field": "s", "type": "enum", "params": {"values": ["PAID"]}}]), df
    )
    assert out.records[0]["_errors"] == "字段 s 必须是 ['PAID'] 之一"


# ---------- 单规则：regex ----------

def test_regex_rule():
    df = _df([{"code": "AB-123"}, {"code": "ab-123"}, {"code": "123"}, {"code": None}, {"code": 42}])
    out = execute_validate(
        _vc("report", [{"field": "code", "type": "regex", "params": {"pattern": r"^[A-Z]{2}-\d+$"}}]), df
    )
    row = out.records[0]
    assert row["pass_count"] == 1  # 只有 AB-123（区分大小写）
    assert row["fail_count"] == 4
    assert row["type"] == "pattern=^[A-Z]{2}-\\d+$"


def test_regex_search_semantics():
    df = _df([{"code": "xabc123y"}])
    out = execute_validate(
        _vc("report", [{"field": "code", "type": "regex", "params": {"pattern": "abc\\d+"}}]), df
    )
    assert out.records[0]["pass_count"] == 1  # re.search 命中


def test_regex_bad_pattern_raises_friendly():
    df = _df([{"code": "x"}])
    with pytest.raises(ValueError, match="正则不合法"):
        execute_validate(
            _vc("report", [{"field": "code", "type": "regex", "params": {"pattern": "([unclosed"}}]), df
        )


# ---------- 两模式整体行为 ----------

def test_report_all_pass():
    df = _df([{"a": 1, "b": "x"}, {"a": 2, "b": "y"}])
    out = execute_validate(
        _vc("report", [
            {"field": "a", "type": "not_null"},
            {"field": "b", "type": "enum", "params": {"values": ["x", "y"]}},
        ]),
        df,
    )
    assert out.row_count == 2
    assert all(r["fail_count"] == 0 for r in out.records)


def test_rows_all_pass_empty_frame_keeps_schema():
    df = _df([{"a": 1, "b": "x"}])
    out = execute_validate(
        _vc("rows", [{"field": "a", "type": "not_null"}, {"field": "b", "type": "enum", "params": {"values": ["x"]}}]),
        df,
    )
    assert out.row_count == 0
    assert [c.name for c in out.schema] == ["a", "b", "_errors"]
    # 保留原字段类型
    types = {c.name: c.type for c in out.schema}
    assert types["a"] == "integer"
    assert types["b"] == "string"
    assert types["_errors"] == "string"


def test_empty_input_frame():
    df = DataFrame.empty()
    out = execute_validate(
        _vc("report", [{"field": "a", "type": "not_null"}]),
        df,
    )
    assert out.records[0]["pass_count"] == 0
    assert out.records[0]["fail_count"] == 0
    out = execute_validate(
        _vc("rows", [{"field": "a", "type": "not_null"}]),
        df,
    )
    assert out.row_count == 0


def test_multi_rule_stacking():
    """多规则叠加：一行同时违反多条规则时，_errors 逗号分隔全部信息。"""
    df = _df([{"stock": -5, "status": "X"}, {"stock": 20, "status": "PAID"}])
    out = execute_validate(
        _vc("rows", [
            {"field": "stock", "type": "range", "params": {"min": 0}},
            {"field": "status", "type": "enum", "params": {"values": ["PAID", "REFUNDED"]}},
        ]),
        df,
    )
    assert out.row_count == 1
    errors = out.records[0]["_errors"]
    assert errors == "字段 stock 需满足 ≥ 0, 字段 status 必须是 ['PAID', 'REFUNDED'] 之一"


def test_report_multi_rule_rows_per_rule():
    df = _df([{"a": 1, "b": "ok"}, {"a": None, "b": "bad"}])
    out = execute_validate(
        _vc("report", [
            {"field": "a", "type": "not_null"},
            {"field": "b", "type": "enum", "params": {"values": ["ok"]}},
        ]),
        df,
    )
    assert [r["field"] for r in out.records] == ["a", "b"]
    assert [r["rule"] for r in out.records] == ["not_null", "enum"]
    assert [r["fail_count"] for r in out.records] == [1, 1]


def test_sample_fail_values_capped_at_5():
    df = _df([{"v": i} for i in range(10)])
    out = execute_validate(
        _vc("report", [{"field": "v", "type": "range", "params": {"max": 0}}]), df
    )
    assert len(out.records[0]["sample_fail_values"]) == 5
    assert out.records[0]["fail_count"] == 9  # 1..9 全失败


def test_missing_field_counts_as_null():
    df = _df([{"a": 1}])
    out = execute_validate(
        _vc("report", [{"field": "ghost", "type": "not_null"}]), df
    )
    assert out.records[0]["fail_count"] == 1  # 缺字段视为 None → 非空失败


# ---------- validator：非法配置 422 友好信息 ----------

def _validate_flow(cfg):
    return validate(Flow(
        id=1, name="v",
        nodes=[Node(id="n1", type="validate", label="校验", config=cfg)],
        edges=[],
    ))


def test_validator_rejects_missing_field():
    with pytest.raises(DslValidationError, match="缺少 field"):
        _validate_flow({"mode": "report", "rules": [{"type": "not_null"}]})


def test_validator_rejects_illegal_rule_type():
    with pytest.raises(DslValidationError, match="规则类型"):
        _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "magic"}]})


def test_validator_rejects_enum_without_array():
    with pytest.raises(DslValidationError, match="非空数组"):
        _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "enum"}]})
    with pytest.raises(DslValidationError, match="非空数组"):
        _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "enum", "params": {"values": "PAID"}}]})


def test_validator_rejects_range_without_min_max():
    with pytest.raises(DslValidationError, match="min 或 params.max 至少其一"):
        _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "range"}]})
    # 只给一侧是合法的
    _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "range", "params": {"min": 0}}]})


def test_validator_rejects_bad_regex():
    with pytest.raises(DslValidationError, match="正则不合法"):
        _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "regex", "params": {"pattern": "([unclosed"}}]})


def test_validator_rejects_bad_expect_type():
    with pytest.raises(DslValidationError, match="params.expect 非法"):
        _validate_flow({"mode": "report", "rules": [{"field": "a", "type": "type", "params": {"expect": "date"}}]})


def test_validator_rejects_illegal_mode():
    with pytest.raises(DslValidationError, match="模式"):
        _validate_flow({"mode": "stream", "rules": []})


def test_validator_accepts_legal_validate_node():
    _validate_flow({"mode": "rows", "rules": [
        {"field": "stock", "type": "range", "params": {"min": 0}},
        {"field": "status", "type": "enum", "params": {"values": ["PAID"]}},
        {"field": "code", "type": "regex", "params": {"pattern": r"^\d+$"}},
        {"field": "id", "type": "type", "params": {"expect": "integer"}},
        {"field": "name", "type": "not_null"},
    ]})


# ---------- 完整流程（引擎级） ----------

def test_full_flow_constant_validate_rows(engine):
    """常量 → 校验(rows) → 输出：异常行模式全链路。"""
    flow = Flow(
        id=1, name="validate-flow",
        nodes=[
            Node(id="c", type="constant", config={
                "fields": ["sku", "stock", "status"],
                "rows": [
                    {"sku": "A-1", "stock": 10, "status": "PAID"},
                    {"sku": "B-2", "stock": -3, "status": "PAID"},
                    {"sku": "C-3", "stock": 5, "status": "HOLD"},
                    {"sku": "D-4", "stock": 0, "status": "PAID"},
                ],
            }),
            Node(id="v", type="validate", label="库存校验", config={
                "mode": "rows",
                "rules": [
                    {"field": "stock", "type": "range", "params": {"min": 0}, "msg": "库存不能为负"},
                    {"field": "status", "type": "enum", "params": {"values": ["PAID", "REFUNDED"]}},
                ],
            }),
            Node(id="o", type="output", config={}),
        ],
        edges=[
            Edge(id="e1", source="c", target="v"),
            Edge(id="e2", source="v", target="o"),
        ],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.output["count"] == 2  # B-2 与 C-3 两行异常
    by_sku = {r["sku"]: r for r in result.output["records"]}
    assert "库存不能为负" in by_sku["B-2"]["_errors"]
    assert "status" in by_sku["C-3"]["_errors"]
    assert "A-1" not in by_sku  # 正常行不出现在异常输出
    # 试运行节点状态
    assert result.node_status["v"] == "ok"


def test_full_flow_validate_report(engine):
    """常量 → 校验(report) → 输出：报告帧全链路。"""
    flow = Flow(
        id=1, name="validate-report",
        nodes=[
            Node(id="c", type="constant", config={
                "fields": ["stock"],
                "rows": [{"stock": 5}, {"stock": -1}, {"stock": 9}],
            }),
            Node(id="v", type="validate", config={
                "mode": "report",
                "rules": [{"field": "stock", "type": "range", "params": {"min": 0, "max": 10}}],
            }),
            Node(id="o", type="output", config={}),
        ],
        edges=[
            Edge(id="e1", source="c", target="v"),
            Edge(id="e2", source="v", target="o"),
        ],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    report = result.output["records"][0]
    assert report["field"] == "stock"
    assert report["pass_count"] == 2
    assert report["fail_count"] == 1
    assert report["sample_fail_values"] == [-1]


def test_full_flow_validate_all_pass_rows_empty(engine):
    flow = Flow(
        id=1, name="validate-clean",
        nodes=[
            Node(id="c", type="constant", config={
                "fields": ["a"],
                "rows": [{"a": 1}, {"a": 2}],
            }),
            Node(id="v", type="validate", config={
                "mode": "rows",
                "rules": [{"field": "a", "type": "not_null"}],
            }),
            Node(id="o", type="output", config={}),
        ],
        edges=[
            Edge(id="e1", source="c", target="v"),
            Edge(id="e2", source="v", target="o"),
        ],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.output["count"] == 0
    # 空帧但保留 schema：输出节点仍能看到字段列表
    df = result.node_outputs["v"]
    assert df.row_count == 0
    assert [c.name for c in df.schema] == ["a", "_errors"]
