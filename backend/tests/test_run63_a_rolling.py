"""Run63-A transform rolling 滑动窗口聚合操作测试。

覆盖（对照验收清单）：
- moving_avg 基本计算（窗口内非空值之和 / 非空值个数）
- moving_sum 基本计算（窗口内非空值之和）
- moving_count 基本计算（窗口内非空值个数）
- 窗口边界：开头不足 window_size 行时只取已有行
- min_periods 控制：不足 min_periods 个非空值时输出 None
- 全 None 列：所有窗口内值为 None → 输出 None
- 空输入：空 records → 返回空帧
- 非法参数校验：rolling 无 rolling_field → ValidationError
- 原有字段保留：滚动列追加，不覆盖原字段
- 混合值类型：非数值跳过，只统计数值列
- min_periods > window：不可能满足 → 全列 None
- window=1：每行只看自身
- float 精度：round 6 位
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from typing import Literal

from app.engine.dsl import DataFrame, TransformConfig
from app.engine.nodes import execute_transform


def _rolling(
    func: Literal["moving_avg", "moving_sum", "moving_count"] = "moving_avg",
    field: str = "value",
    window: int = 3,
    min_periods: int = 1,
    records: list[dict] | None = None,
) -> DataFrame:
    cfg = TransformConfig(
        operation="rolling",
        rolling_func=func,
        rolling_field=field,
        rolling_window=window,
        rolling_min_periods=min_periods,
    )
    df = DataFrame.from_records(records or [])
    return execute_transform(cfg, df)


# ---------- moving_avg 基本计算 ----------


def test_moving_avg_basic():
    """moving_avg 基本计算：窗口内非空值之和 / 非空值个数"""
    out = _rolling(
        func="moving_avg",
        window=3,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
            {"id": 4, "value": 40},
            {"id": 5, "value": 50},
        ],
    )
    vals = [r["moving_avg_value"] for r in out.records]
    # row 0: [10] → 10
    # row 1: [10, 20] → 15
    # row 2: [10, 20, 30] → 20
    # row 3: [20, 30, 40] → 30
    # row 4: [30, 40, 50] → 40
    assert vals == [10.0, 15.0, 20.0, 30.0, 40.0]


# ---------- moving_sum 基本计算 ----------


def test_moving_sum_basic():
    """moving_sum 基本计算：窗口内非空值之和"""
    out = _rolling(
        func="moving_sum",
        window=3,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
            {"id": 4, "value": 40},
        ],
    )
    vals = [r["moving_sum_value"] for r in out.records]
    # row 0: [10] → 10
    # row 1: [10, 20] → 30
    # row 2: [10, 20, 30] → 60
    # row 3: [20, 30, 40] → 90
    assert vals == [10.0, 30.0, 60.0, 90.0]


# ---------- moving_count 基本计算 ----------


def test_moving_count_basic():
    """moving_count 基本计算：窗口内非空值个数"""
    out = _rolling(
        func="moving_count",
        window=3,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
            {"id": 4, "value": 40},
        ],
    )
    vals = [r["moving_count_value"] for r in out.records]
    # row 0: [10] → 1
    # row 1: [10, 20] → 2
    # row 2: [10, 20, 30] → 3
    # row 3: [20, 30, 40] → 3
    assert vals == [1, 2, 3, 3]


# ---------- 窗口边界：开头不足 window_size 行 ----------


def test_window_boundary_start():
    """开头不足 window_size 时只取已有行"""
    out = _rolling(
        func="moving_sum",
        window=5,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
        ],
    )
    vals = [r["moving_sum_value"] for r in out.records]
    # row 0: [10] → 10
    # row 1: [10, 20] → 30
    assert vals == [10.0, 30.0]


# ---------- min_periods 控制 ----------


def test_min_periods_insufficient():
    """min_periods 不足时输出 None"""
    out = _rolling(
        func="moving_avg",
        window=3,
        min_periods=3,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
            {"id": 4, "value": 40},
        ],
    )
    vals = [r["moving_avg_value"] for r in out.records]
    # row 0: 1 non-null < 3 → None
    # row 1: 2 non-null < 3 → None
    # row 2: 3 non-null → (10+20+30)/3 = 20
    # row 3: 3 non-null → (20+30+40)/3 = 30
    assert vals[0] is None
    assert vals[1] is None
    assert vals[2] == 20.0
    assert vals[3] == 30.0


# ---------- 全 None 列 ----------


def test_all_none_column():
    """所有窗口内值为 None → 输出 None"""
    out = _rolling(
        func="moving_sum",
        window=3,
        records=[
            {"id": 1, "value": None},
            {"id": 2, "value": None},
            {"id": 3, "value": None},
        ],
    )
    vals = [r["moving_sum_value"] for r in out.records]
    assert vals == [None, None, None]


# ---------- 空输入 ----------


def test_empty_records():
    """空帧输入 → 返回空帧"""
    out = _rolling(records=[])
    assert out.records == []


# ---------- 非法参数校验 ----------


def test_dsl_rolling_no_field_raises():
    """rolling 无 rolling_field → ValidationError"""
    with pytest.raises(ValidationError, match="滑动窗口聚合需要提供聚合字段"):
        TransformConfig(operation="rolling")


# ---------- 原有字段保留 ----------


def test_original_fields_preserved():
    """滚动列追加，不覆盖原有字段"""
    out = _rolling(
        func="moving_avg",
        window=3,
        records=[{"id": 1, "value": 10}, {"id": 2, "value": 20}],
    )
    assert list(out.records[0].keys()) == ["id", "value", "moving_avg_value"]
    assert out.records[0]["id"] == 1
    assert out.records[0]["value"] == 10


# ---------- 混合值类型：非数值跳过 ----------


def test_non_numeric_skipped():
    """非数值（字符串）在窗口内跳过，只统计数值"""
    out = _rolling(
        func="moving_sum",
        window=3,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": "abc"},
            {"id": 3, "value": 30},
        ],
    )
    vals = [r["moving_sum_value"] for r in out.records]
    # row 0: [10] → 10
    # row 1: [10] (abc skipped) → 10
    # row 2: [10, 30] (abc skipped) → 40
    assert vals == [10.0, 10.0, 40.0]


# ---------- min_periods > window → 全列 None ----------


def test_min_periods_exceeds_window():
    """min_periods > window → 不可能满足 → 全列 None"""
    out = _rolling(
        func="moving_avg",
        window=2,
        min_periods=5,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
        ],
    )
    vals = [r["moving_avg_value"] for r in out.records]
    assert all(v is None for v in vals)


# ---------- window=1：每行只看自身 ----------


def test_window_1():
    """window=1 时每行只看自身值"""
    out = _rolling(
        func="moving_avg",
        window=1,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
        ],
    )
    vals = [r["moving_avg_value"] for r in out.records]
    assert vals == [10.0, 20.0, 30.0]


# ---------- float 精度 ----------


def test_float_precision():
    """浮点数结果保留 6 位小数"""
    out = _rolling(
        func="moving_avg",
        window=3,
        records=[
            {"id": 1, "value": 1.0},
            {"id": 2, "value": 2.0},
            {"id": 3, "value": 3.0},
        ],
    )
    vals = [r["moving_avg_value"] for r in out.records]
    # row 2: (1+2+3)/3 = 2.0
    assert vals[2] == 2.0
    # 浮点精度检查
    assert round(vals[2], 6) == vals[2]


# ---------- min_periods=1（默认）：有至少一个非空值就计算 ----------


def test_min_periods_1_default():
    """min_periods=1 时有至少一个非空值就计算（含 None 混入）"""
    out = _rolling(
        func="moving_avg",
        window=3,
        min_periods=1,
        records=[
            {"id": 1, "value": None},
            {"id": 2, "value": 20},
            {"id": 3, "value": None},
        ],
    )
    vals = [r["moving_avg_value"] for r in out.records]
    # row 0: 0 non-null < 1 → None
    # row 1: [20] → 20.0
    # row 2: [20] (3 is None) → 20.0
    assert vals[0] is None
    assert vals[1] == 20.0
    assert vals[2] == 20.0


# ---------- 大窗口覆盖全量 ----------


def test_large_window():
    """窗口大于总行数时，等效于全量累积"""
    out = _rolling(
        func="moving_sum",
        window=100,
        records=[
            {"id": 1, "value": 10},
            {"id": 2, "value": 20},
            {"id": 3, "value": 30},
        ],
    )
    vals = [r["moving_sum_value"] for r in out.records]
    assert vals == [10.0, 30.0, 60.0]


# ---------- bool 值跳过（bool 是 int 子类） ----------


def test_bool_skipped():
    """布尔值 True/False 虽然是 int 子类，但不参与数值统计"""
    out = _rolling(
        func="moving_sum",
        window=3,
        records=[
            {"id": 1, "value": True},
            {"id": 2, "value": 10},
        ],
    )
    vals = [r["moving_sum_value"] for r in out.records]
    # row 0: True is bool → skipped → 0 non-null < 1 → None
    # row 1: [10] → 10
    assert vals[0] is None
    assert vals[1] == 10.0
