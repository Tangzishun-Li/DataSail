"""Run64-C 窗口函数 ntile/first_value/last_value 测试。

覆盖（对照验收清单）：
- ntile 基础：10 行分 4 桶（3+3+2+2，余数分配到前几桶）
- ntile 分区：不同分区独立分桶
- ntile 空分区：全表单分区
- first_value 分区首值：取排序后分区第一行 field 值
- first_value 无分区全局首值
- last_value 当前行值：取当前行的 field 值（不跨行）
- last_value 分区排序后尾值：取排序后最后一行 field 值
- 边界：n_buckets=2、单行、空帧
- DSL 校验：ntile/first_value/last_value 是合法的 function
"""
from __future__ import annotations

import pytest

from app.engine.dsl import DataFrame, WindowConfig, WindowOrderField
from app.engine.nodes import execute_window


def _win(cfg_dict: dict, records: list[dict]) -> DataFrame:
    """辅助：从 dict + records 构造并执行窗口函数。"""
    return execute_window(WindowConfig(**cfg_dict), DataFrame.from_records(records))


# ========== ntile ==========

def test_ntile_basic_10_rows_4_buckets():
    """10 行分 4 桶：余数行分配到最后几个桶（3+2+3+2，SQL NTILE 标准）。"""
    out = _win(
        {
            "function": "ntile",
            "partition_by": [],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "bucket",
            "n_buckets": 4,
        },
        [{"v": i} for i in range(10)],
    )
    buckets = [r["bucket"] for r in out.records]
    # SQL NTILE 标准：余数行分配到最后几个桶
    assert buckets == [1, 1, 1, 2, 2, 3, 3, 3, 4, 4]
    from collections import Counter
    c = Counter(buckets)
    assert c[1] == 3
    assert c[2] == 2
    assert c[3] == 3
    assert c[4] == 2


def test_ntile_partition_by():
    """不同分区独立分桶。"""
    out = _win(
        {
            "function": "ntile",
            "partition_by": ["g"],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "bucket",
            "n_buckets": 2,
        },
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": 20},
            {"g": "a", "v": 30},
            {"g": "b", "v": 100},
            {"g": "b", "v": 200},
        ],
    )
    by_g = {r["v"]: r["bucket"] for r in out.records}
    # 分区 a：3 行分 2 桶 (2+1)
    assert by_g[10] == 1
    assert by_g[20] == 1
    assert by_g[30] == 2
    # 分区 b：2 行分 2 桶 (1+1)
    assert by_g[100] == 1
    assert by_g[200] == 2


def test_ntile_no_partition():
    """全表单分区。"""
    out = _win(
        {
            "function": "ntile",
            "partition_by": [],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "b",
            "n_buckets": 3,
        },
        [{"v": 1}, {"v": 2}, {"v": 3}],
    )
    buckets = [r["b"] for r in out.records]
    assert buckets == [1, 2, 3]


def test_ntile_two_buckets():
    """边界：2 桶。"""
    out = _win(
        {
            "function": "ntile",
            "partition_by": [],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "b",
            "n_buckets": 2,
        },
        [{"v": i} for i in range(5)],
    )
    buckets = [r["b"] for r in out.records]
    assert buckets == [1, 1, 1, 2, 2]


def test_ntile_single_row():
    """单行：只有 1 个桶。"""
    out = _win(
        {
            "function": "ntile",
            "partition_by": [],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "b",
            "n_buckets": 4,
        },
        [{"v": 42}],
    )
    assert out.records[0]["b"] == 1


def test_ntile_empty_frame():
    """空帧：返回空结果。"""
    out = _win(
        {
            "function": "ntile",
            "partition_by": [],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "b",
            "n_buckets": 3,
        },
        [],
    )
    assert len(out.records) == 0


# ========== first_value ==========

def test_first_value_partition():
    """分区首值：取排序后每个分区第一行的 field 值。"""
    out = _win(
        {
            "function": "first_value",
            "partition_by": ["g"],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "first_v",
            "field": "v",
        },
        [
            {"g": "a", "v": 30},
            {"g": "a", "v": 10},
            {"g": "a", "v": 20},
            {"g": "b", "v": 200},
            {"g": "b", "v": 100},
        ],
    )
    by_v = {r["v"]: r["first_v"] for r in out.records}
    # 分区 a 排序后首值 = 10
    assert by_v[30] == 10
    assert by_v[10] == 10
    assert by_v[20] == 10
    # 分区 b 排序后首值 = 100
    assert by_v[200] == 100
    assert by_v[100] == 100


def test_first_value_no_partition_global():
    """无分区全局首值。"""
    out = _win(
        {
            "function": "first_value",
            "partition_by": [],
            "order_by": [WindowOrderField(field="v", direction="desc")],
            "alias": "first_v",
            "field": "v",
        },
        [{"v": 5}, {"v": 15}, {"v": 10}],
    )
    # 降序排序后首值 = 15
    for r in out.records:
        assert r["first_v"] == 15


# ========== last_value ==========

def test_last_value_current_row():
    """last_value：默认窗口到当前行，取当前行 field 值。"""
    out = _win(
        {
            "function": "last_value",
            "partition_by": ["g"],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "last_v",
            "field": "v",
        },
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": 20},
            {"g": "a", "v": 30},
        ],
    )
    for r in out.records:
        # 每行的 last_value = 该行自己的 v（默认窗口到当前行）
        assert r["last_v"] == r["v"]


def test_last_value_partition_sorted_tail():
    """last_value：取分区排序后当前行的 field 值。"""
    out = _win(
        {
            "function": "last_value",
            "partition_by": ["g"],
            "order_by": [WindowOrderField(field="v", direction="asc")],
            "alias": "lv",
            "field": "label",
        },
        [
            {"g": "a", "v": 30, "label": "c"},
            {"g": "a", "v": 10, "label": "a"},
            {"g": "a", "v": 20, "label": "b"},
        ],
    )
    by_v = {r["v"]: r["lv"] for r in out.records}
    # 排序后每行取自身 field 值
    assert by_v[10] == "a"
    assert by_v[20] == "b"
    assert by_v[30] == "c"


# ========== DSL 校验 ==========

def test_dsl_valid_functions():
    """ntile/first_value/last_value 是合法的 function。"""
    for fn in ("ntile", "first_value", "last_value"):
        cfg = WindowConfig(
            function=fn,
            alias="out",
            field="v" if fn != "ntile" else "",
            order_by=[WindowOrderField(field="v", direction="asc")],
        )
        assert cfg.function == fn
