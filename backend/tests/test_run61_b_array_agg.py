"""Run61-B array_agg 分组值收集为列表测试。

覆盖（对照验收清单）：
- 基础收集：按分组收集非 None 值为 list，保持输入顺序
- 空值跳过：None 值不进入列表
- 全空组：分组内全部 None → 返回空列表 []
- 多类型混合：int/str/float/bool 混合收集，保持原始类型
- 单值组：只有一条记录的分组
- 与 string_agg 对比：同一数据 array_agg 返回 list，string_agg 返回拼接字符串
- 无 group_by：全表单组
- 浮点精度：保留原始精度（不 round）
- 自定义别名 as_
- 多聚合并存：array_agg + sum + count 同时使用
- 空输入：DataFrame 无记录 → 返回空帧
- DSL 校验：array_agg 是合法的 func 值
"""
from __future__ import annotations

import pytest

from app.engine.dsl import Aggregation, DataFrame, TransformConfig
from app.engine.nodes import execute_transform


def _agg(group_by: list[str], aggs: list[Aggregation], records: list[dict]) -> DataFrame:
    return execute_transform(
        TransformConfig(operation="aggregate", group_by=group_by, aggregations=aggs),
        DataFrame.from_records(records),
    )


# ---------- 基础收集 ----------

def test_array_agg_basic():
    """按分组收集非 None 值为 list，保持输入顺序。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": 20},
            {"g": "a", "v": 30},
            {"g": "b", "v": 100},
        ],
    )
    by_g = {r["g"]: r["items"] for r in out.records}
    assert by_g["a"] == [10, 20, 30]
    assert by_g["b"] == [100]


# ---------- 空值跳过 ----------

def test_array_agg_skips_none():
    """None 值不进入列表。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": None},
            {"g": "a", "v": 30},
        ],
    )
    assert out.records[0]["items"] == [10, 30]


# ---------- 全空组 ----------

def test_array_agg_all_none_group():
    """分组内全部 None → 返回空列表 []。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [
            {"g": "a", "v": None},
            {"g": "a", "v": None},
            {"g": "b", "v": 1},
        ],
    )
    by_g = {r["g"]: r["items"] for r in out.records}
    assert by_g["a"] == []
    assert by_g["b"] == [1]


# ---------- 多类型混合 ----------

def test_array_agg_mixed_types():
    """int/str/float/bool 混合收集，保持原始类型。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": "hello"},
            {"g": "a", "v": 3.14},
            {"g": "a", "v": True},
        ],
    )
    items = out.records[0]["items"]
    assert items == [1, "hello", 3.14, True]
    # 类型不被转换
    assert isinstance(items[0], int)
    assert isinstance(items[1], str)
    assert isinstance(items[2], float)
    assert isinstance(items[3], bool)


# ---------- 单值组 ----------

def test_array_agg_single_value():
    """只有一条记录的分组 → 列表只有一个元素。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [{"g": "a", "v": 42}],
    )
    assert out.records[0]["items"] == [42]


# ---------- 与 string_agg 对比 ----------

def test_array_agg_vs_string_agg():
    """同一数据：array_agg 返回 list，string_agg 返回拼接字符串。"""
    records = [
        {"g": "a", "tag": "x"},
        {"g": "a", "tag": "y"},
        {"g": "a", "tag": "z"},
    ]
    out = _agg(
        ["g"],
        [
            Aggregation(field="tag", func="array_agg", as_="tags"),
            Aggregation(field="tag", func="string_agg", as_="tags_str"),
        ],
        records,
    )
    row = out.records[0]
    assert row["tags"] == ["x", "y", "z"]
    assert row["tags_str"] == "x,y,z"


# ---------- 无 group_by ----------

def test_array_agg_no_group_by():
    """无 group_by：全表单组。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="array_agg", as_="all_v")],
        [
            {"v": 10},
            {"v": 20},
            {"v": None},
            {"v": 30},
        ],
    )
    assert len(out.records) == 1
    assert out.records[0]["all_v"] == [10, 20, 30]


# ---------- 浮点精度 ----------

def test_array_agg_float_precision():
    """浮点值经过 DataFrame.from_records 的 P1-3 clean_records（round 6 位）后保持一致。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [{"v": 1.123}, {"v": 2.987}],
    )
    items = out.records[0]["items"]
    assert items == [1.123, 2.987]


# ---------- 自定义别名 ----------

def test_array_agg_custom_alias():
    """自定义别名 as_ 生效。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="collected")],
        [{"g": "a", "v": 1}, {"g": "a", "v": 2}],
    )
    assert "collected" in out.records[0]
    assert out.records[0]["collected"] == [1, 2]


# ---------- 多聚合并存 ----------

def test_array_agg_with_other_agg():
    """array_agg + sum + count 同时使用。"""
    out = _agg(
        ["g"],
        [
            Aggregation(field="v", func="array_agg", as_="items"),
            Aggregation(field="v", func="sum", as_="total"),
            Aggregation(field="v", func="count", as_="cnt"),
        ],
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": 20},
            {"g": "b", "v": 100},
        ],
    )
    by_g = {r["g"]: r for r in out.records}
    assert by_g["a"]["items"] == [10, 20]
    assert by_g["a"]["total"] == 30
    assert by_g["a"]["cnt"] == 2
    assert by_g["b"]["items"] == [100]
    assert by_g["b"]["total"] == 100
    assert by_g["b"]["cnt"] == 1


# ---------- 空输入 ----------

def test_array_agg_empty_input():
    """空 DataFrame → 返回空帧。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="array_agg", as_="items")],
        [],
    )
    assert out.records == []


# ---------- DSL 校验 ----------

def test_array_agg_dsl_valid():
    """array_agg 是合法的 func 值，可通过 DSL 校验。"""
    from pydantic import ValidationError
    # 不应抛异常
    a = Aggregation(field="v", func="array_agg")
    assert a.func == "array_agg"


# ---------- 默认别名 ----------

def test_array_agg_default_alias():
    """无 as_ 时使用默认别名 array_agg_v。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="array_agg")],
        [{"v": 1}, {"v": 2}],
    )
    assert "array_agg_v" in out.records[0]
    assert out.records[0]["array_agg_v"] == [1, 2]
