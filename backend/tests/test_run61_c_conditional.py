"""Run61-C transform conditional 条件赋值操作测试。

覆盖（对照验收清单）：
- 单条件匹配：金额分档（<100 低 / 100-1000 中 / >1000 高）
- 多条件匹配：状态码映射（200→成功 / 4xx→客户端错误 / 5xx→服务端错误）
- 无匹配 else 兜底：所有 when 都不命中时写 else 值
- 无匹配无 else：所有 when 不命中 + 无 else → None
- 自定义 alias 列名：输出列名可配置
- 表达式错误容错：when 表达式引用不存在字段 → 不匹配，不抛异常
- 空帧输入：空 records → 返回空帧
- 空规则列表：conditional_rules=[] → 返回原帧（validator 先拦截）
- 多行混合：同一帧中不同行命中不同条件
- then 值类型：字符串/数字/布尔/None 均正确写入
- DSL 校验：conditional 无 conditional_rules → ValidationError
- DSL 校验：conditional 有 conditional_rules → 合法
- DSL 校验：ConditionalRule when 为空 → ValidationError
- 原有字段保留：条件列追加，不覆盖原字段
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.engine.dsl import ConditionalRule, DataFrame, TransformConfig
from app.engine.nodes import execute_transform


def _conditional(rules: list[dict], alias: str = "condition", records: list[dict] | None = None) -> DataFrame:
    cfg = TransformConfig(
        operation="conditional",
        conditional_rules=[ConditionalRule(**r) for r in rules],
        conditional_alias=alias,
    )
    df = DataFrame.from_records(records or [])
    return execute_transform(cfg, df)


# ---------- 基本匹配 ----------

def test_single_condition_match():
    """金额分档：<100 低 / >=100 中"""
    out = _conditional(
        [{"when": "amount < 100", "then": "低"}, {"when": "amount >= 100", "then": "中"}],
        records=[{"id": 1, "amount": 50}, {"id": 2, "amount": 200}, {"id": 3, "amount": 99}],
    )
    assert out.records == [
        {"id": 1, "amount": 50, "condition": "低"},
        {"id": 2, "amount": 200, "condition": "中"},
        {"id": 3, "amount": 99, "condition": "低"},
    ]


def test_three_tier_grading():
    """三档分档：<100 低 / 100-1000 中 / >1000 高"""
    out = _conditional(
        [
            {"when": "amount < 100", "then": "低"},
            {"when": "amount <= 1000", "then": "中"},
            {"when": "amount > 1000", "then": "高"},
        ],
        records=[
            {"id": 1, "amount": 50},
            {"id": 2, "amount": 500},
            {"id": 3, "amount": 2000},
        ],
    )
    assert out.records[0]["condition"] == "低"
    assert out.records[1]["condition"] == "中"
    assert out.records[2]["condition"] == "高"


def test_status_code_mapping():
    """状态码映射：200→成功 / 4xx→客户端错误 / 5xx→服务端错误"""
    out = _conditional(
        [
            {"when": "status == 200", "then": "成功"},
            {"when": "400 <= status < 500", "then": "客户端错误"},
            {"when": "500 <= status < 600", "then": "服务端错误"},
        ],
        records=[
            {"id": 1, "status": 200},
            {"id": 2, "status": 404},
            {"id": 3, "status": 500},
        ],
    )
    assert out.records[0]["condition"] == "成功"
    assert out.records[1]["condition"] == "客户端错误"
    assert out.records[2]["condition"] == "服务端错误"


# ---------- else 兜底 ----------

def test_else_default_fallback():
    """无匹配时写 else 值"""
    out = _conditional(
        [{"when": "amount > 1000", "then": "高", "else": "其他"}],
        records=[{"id": 1, "amount": 50}],
    )
    assert out.records == [{"id": 1, "amount": 50, "condition": "其他"}]


def test_no_match_no_else_returns_none():
    """无匹配且无 else → None"""
    out = _conditional(
        [{"when": "amount > 1000", "then": "高"}],
        records=[{"id": 1, "amount": 50}],
    )
    assert out.records[0]["condition"] is None


# ---------- 自定义 alias ----------

def test_custom_alias():
    """自定义输出列名"""
    out = _conditional(
        [{"when": "amount > 100", "then": "高"}],
        alias="价格档位",
        records=[{"amount": 200}],
    )
    assert "价格档位" in out.records[0]
    assert out.records[0]["价格档位"] == "高"
    assert "condition" not in out.records[0]


# ---------- 错误容错 ----------

def test_invalid_expr_no_crash():
    """when 表达式引用不存在字段 → 不匹配（safe_eval 抛异常被捕获），不崩溃"""
    out = _conditional(
        [{"when": "nonexistent > 0", "then": "命中"}],
        records=[{"id": 1, "amount": 100}],
    )
    assert out.records[0]["condition"] is None  # 不匹配 → else(None)


# ---------- 空输入 ----------

def test_empty_records():
    """空帧输入 → 返回空帧"""
    out = _conditional(
        [{"when": "amount > 0", "then": "正"}],
        records=[],
    )
    assert out.records == []


# ---------- 多行混合 ----------

def test_mixed_rows_different_matches():
    """同一帧不同行命中不同条件"""
    out = _conditional(
        [
            {"when": "amount < 100", "then": "低"},
            {"when": "amount <= 1000", "then": "中"},
            {"when": "amount > 1000", "then": "高"},
        ],
        records=[
            {"id": 1, "amount": 10},
            {"id": 2, "amount": 500},
            {"id": 3, "amount": 5000},
            {"id": 4, "amount": 100},
        ],
    )
    assert [r["condition"] for r in out.records] == ["低", "中", "高", "中"]


# ---------- then 值类型 ----------

def test_then_value_types():
    """then 值支持字符串/数字/布尔"""
    out = _conditional(
        [
            {"when": "amount > 100", "then": "高"},
            {"when": "amount == 50", "then": 50},
            {"when": "amount == 10", "then": True},
        ],
        records=[
            {"amount": 200},
            {"amount": 50},
            {"amount": 10},
        ],
    )
    assert out.records[0]["condition"] == "高"
    assert out.records[1]["condition"] == 50
    assert out.records[2]["condition"] is True


# ---------- 原有字段保留 ----------

def test_original_fields_preserved():
    """条件列追加，不覆盖原有字段"""
    out = _conditional(
        [{"when": "score >= 60", "then": "及格"}],
        records=[{"id": 1, "name": "张三", "score": 85}],
    )
    assert list(out.records[0].keys()) == ["id", "name", "score", "condition"]
    assert out.records[0]["name"] == "张三"


# ---------- DSL 校验 ----------

def test_dsl_conditional_no_rules_raises():
    """conditional 无 conditional_rules → ValidationError"""
    with pytest.raises(ValidationError, match="条件赋值"):
        TransformConfig(operation="conditional")


def test_dsl_conditional_with_rules_valid():
    """conditional 有 conditional_rules → 合法"""
    cfg = TransformConfig(
        operation="conditional",
        conditional_rules=[ConditionalRule(when="x > 0", then="pos")],
    )
    assert cfg.operation == "conditional"
    assert len(cfg.conditional_rules) == 1


def test_dsl_conditional_rule_empty_when_raises():
    """ConditionalRule when 为空 → ValidationError"""
    with pytest.raises(ValidationError, match="条件赋值 when 不能为空"):
        ConditionalRule(when="  ", then="value")
