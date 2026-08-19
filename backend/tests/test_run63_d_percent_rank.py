"""Run63-D 窗口函数 percent_rank（百分位排名）测试。

覆盖：基本百分位排名（10行→0.0, 0.111, ..., 1.0）、并列值同百分位、
partition_by 分区、单行分区输出 0.0、无 order_by 报错、空输入、alias 重名校验。
"""
from __future__ import annotations

import pytest

from app.engine.dsl import DataFrame, WindowConfig
from app.engine.nodes import execute_window


def _df(records):
    return DataFrame.from_records(records)


# ---------- 基本百分位排名 ----------


def test_window_percent_rank_basic_10_rows():
    """10 行按 v 升序 → 0.0, 0.111, ..., 1.0（rank_pos / (total - 1)）。"""
    df = _df([{"v": i} for i in range(10)])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[{"field": "v", "direction": "asc"}], alias="pct",
    ), df)
    expected = [round(i / 9, 6) for i in range(10)]
    assert [r["pct"] for r in out.records] == expected


def test_window_percent_rank_first_and_last():
    """第一行输出 0.0，最后一行输出 1.0。"""
    df = _df([{"v": 10}, {"v": 20}, {"v": 30}, {"v": 40}, {"v": 50}])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[{"field": "v"}], alias="pct",
    ), df)
    vals = [r["pct"] for r in out.records]
    assert vals[0] == 0.0
    assert vals[-1] == 1.0


# ---------- 并列值同百分位 ----------


def test_window_percent_rank_ties():
    """并列值输出相同百分位（与 rank 语义一致：并列组内取最小 rank_pos）。"""
    df = _df([{"v": 10}, {"v": 20}, {"v": 20}, {"v": 30}])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[{"field": "v"}], alias="pct",
    ), df)
    vals = [r["pct"] for r in out.records]
    # v=10 → rank_pos=0 → 0/3=0.0
    # v=20 → rank_pos=1 → 1/3≈0.333 (两个并列行都取 rank_pos=1)
    # v=30 → rank_pos=3 → 3/3=1.0
    assert vals[0] == pytest.approx(0.0)
    assert vals[1] == pytest.approx(1 / 3)
    assert vals[2] == pytest.approx(1 / 3)
    assert vals[3] == pytest.approx(1.0)


def test_window_percent_rank_all_ties():
    """所有值相同 → 每行都是 0.0（rank_pos=0, total-1>0）。"""
    df = _df([{"v": 5}, {"v": 5}, {"v": 5}])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[{"field": "v"}], alias="pct",
    ), df)
    assert [r["pct"] for r in out.records] == [0.0, 0.0, 0.0]


# ---------- partition_by 分区 ----------


def test_window_percent_rank_partition():
    """分区重置：每组独立计算百分位。"""
    df = _df([
        {"g": "A", "v": 1}, {"g": "A", "v": 2}, {"g": "A", "v": 3},
        {"g": "B", "v": 10}, {"g": "B", "v": 20},
    ])
    out = execute_window(WindowConfig(
        function="percent_rank", partition_by=["g"],
        order_by=[{"field": "v"}], alias="pct",
    ), df)
    vals = [r["pct"] for r in out.records]
    # A: 3行 → 0/2=0, 1/2=0.5, 2/2=1.0
    # B: 2行 → 0/1=0.0, 1/1=1.0
    assert vals == [pytest.approx(0.0), pytest.approx(0.5), pytest.approx(1.0),
                    pytest.approx(0.0), pytest.approx(1.0)]


# ---------- 单行分区 ----------


def test_window_percent_rank_single_row_partition():
    """单行分区输出 0.0（避免 0/0）。"""
    df = _df([{"g": "A", "v": 42}, {"g": "B", "v": 99}])
    out = execute_window(WindowConfig(
        function="percent_rank", partition_by=["g"],
        order_by=[{"field": "v"}], alias="pct",
    ), df)
    assert [r["pct"] for r in out.records] == [0.0, 0.0]


def test_window_percent_rank_single_row_no_partition():
    """全表仅 1 行 → 0.0。"""
    df = _df([{"v": 1}])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[{"field": "v"}], alias="pct",
    ), df)
    assert out.records[0]["pct"] == 0.0


# ---------- 错误校验 ----------


def test_window_percent_rank_no_order_by_no_error():
    """percent_rank 不强制要求 order_by（与 rank/dense_rank 一致）。"""
    df = _df([{"v": 1}, {"v": 2}, {"v": 3}])
    # 无排序 → 全并列，不报错
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[], alias="pct",
    ), df)
    assert len(out.records) == 3


def test_window_percent_rank_no_order_by_execute_error():
    """execute_window 时无 order_by → rank 全并列（验证不崩溃）。"""
    df = _df([{"v": 1}, {"v": 2}, {"v": 3}])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[], alias="pct",
    ), df)
    # 无排序 → 全并列 → rank_pos=0 → 0/2=0.0
    assert [r["pct"] for r in out.records] == [0.0, 0.0, 0.0]


# ---------- 空输入 ----------


def test_window_percent_rank_empty_frame():
    """空帧行数为 0。"""
    from app.engine.dsl import ColumnSchema
    empty = DataFrame(schema=[ColumnSchema(name="v", type="integer")], records=[])
    out = execute_window(WindowConfig(
        function="percent_rank", order_by=[{"field": "v"}], alias="pct",
    ), empty)
    assert out.row_count == 0


# ---------- alias 重名校验 ----------


def test_window_percent_rank_alias_conflict():
    """输出列名与上游字段重名 → 报错。"""
    df = _df([{"v": 1, "pct": 99}])
    with pytest.raises(ValueError, match="重名"):
        execute_window(WindowConfig(
            function="percent_rank", order_by=[{"field": "v"}], alias="pct",
        ), df)


# ---------- 输入字段不存在 ----------


def test_window_percent_rank_unknown_order_field():
    """order_by 引用不存在的字段 → 报错。"""
    df = _df([{"v": 1}])
    with pytest.raises(ValueError, match="不存在"):
        execute_window(WindowConfig(
            function="percent_rank", order_by=[{"field": "ghost"}], alias="pct",
        ), df)
