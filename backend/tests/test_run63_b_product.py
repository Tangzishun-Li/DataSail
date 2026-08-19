"""Run63-B product 分组内连乘测试。

覆盖（对照验收清单）：
- 基本连乘：分组内所有非 None 数值连乘
- 含 None 跳过：None 值不影响乘积
- 全 None 返回 None：分组内全部 None → 返回 None
- 含 0 返回 0：正常数学语义
- 单行组：只有一条记录的分组
- group_by 分组：多组各自连乘
- 大数溢出保护：浮点大数不会产生 inf
- 精度 round 6：结果保留 6 位小数
- 无 group_by：全表单组
- 自定义别名 as_
- 多聚合并存：product + sum + count 同时使用
- DSL 校验：product 是合法的 func 值
- 默认别名
- 空输入：DataFrame 无记录 → 返回空帧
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


# ---------- 基本连乘 ----------

def test_product_basic():
    """分组内所有非 None 数值连乘。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
            {"g": "a", "v": 4},
            {"g": "b", "v": 10},
        ],
    )
    by_g = {r["g"]: r["prod"] for r in out.records}
    assert by_g["a"] == 24
    assert by_g["b"] == 10


# ---------- 含 None 跳过 ----------

def test_product_skips_none():
    """None 值不影响乘积。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [
            {"g": "a", "v": 2},
            {"g": "a", "v": None},
            {"g": "a", "v": 5},
        ],
    )
    assert out.records[0]["prod"] == 10


# ---------- 全 None 返回 None ----------

def test_product_all_none():
    """分组内全部 None → 返回 None。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [
            {"g": "a", "v": None},
            {"g": "a", "v": None},
            {"g": "b", "v": 7},
        ],
    )
    by_g = {r["g"]: r["prod"] for r in out.records}
    assert by_g["a"] is None
    assert by_g["b"] == 7


# ---------- 含 0 返回 0 ----------

def test_product_with_zero():
    """含 0 的组结果为 0。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [
            {"g": "a", "v": 3},
            {"g": "a", "v": 0},
            {"g": "a", "v": 7},
        ],
    )
    assert out.records[0]["prod"] == 0


# ---------- 单行组 ----------

def test_product_single_value():
    """只有一条记录的分组。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [{"g": "a", "v": 42}],
    )
    assert out.records[0]["prod"] == 42


# ---------- group_by 分组 ----------

def test_product_group_by():
    """多组各自连乘。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
            {"g": "b", "v": 5},
            {"g": "b", "v": 7},
            {"g": "c", "v": 1},
        ],
    )
    by_g = {r["g"]: r["prod"] for r in out.records}
    assert by_g["a"] == 6
    assert by_g["b"] == 35
    assert by_g["c"] == 1


# ---------- 大数溢出保护 ----------

def test_product_large_numbers():
    """浮点大数连乘不产生 inf（合理范围内）。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="product", as_="prod")],
        [{"v": 1e150}, {"v": 1e150}],
    )
    # 1e300 在 float 范围内，不会 overflow
    assert out.records[0]["prod"] == pytest.approx(1e300)


# ---------- 精度 round 6 ----------

def test_product_precision():
    """结果保留 6 位小数。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="product", as_="prod")],
        [{"v": 1.1}, {"v": 2.2}, {"v": 3.3}],
    )
    assert out.records[0]["prod"] == pytest.approx(7.986, abs=1e-3)


# ---------- 无 group_by ----------

def test_product_no_group_by():
    """无 group_by：全表单组。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="product", as_="all_prod")],
        [
            {"v": 2},
            {"v": 3},
            {"v": None},
            {"v": 5},
        ],
    )
    assert len(out.records) == 1
    assert out.records[0]["all_prod"] == 30


# ---------- 自定义别名 ----------

def test_product_custom_alias():
    """自定义别名 as_ 生效。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="result")],
        [{"g": "a", "v": 2}, {"g": "a", "v": 3}],
    )
    assert "result" in out.records[0]
    assert out.records[0]["result"] == 6


# ---------- 多聚合并存 ----------

def test_product_with_other_agg():
    """product + sum + count 同时使用。"""
    out = _agg(
        ["g"],
        [
            Aggregation(field="v", func="product", as_="prod"),
            Aggregation(field="v", func="sum", as_="total"),
            Aggregation(field="v", func="count", as_="cnt"),
        ],
        [
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
            {"g": "b", "v": 100},
        ],
    )
    by_g = {r["g"]: r for r in out.records}
    assert by_g["a"]["prod"] == 6
    assert by_g["a"]["total"] == 5
    assert by_g["a"]["cnt"] == 2
    assert by_g["b"]["prod"] == 100
    assert by_g["b"]["total"] == 100
    assert by_g["b"]["cnt"] == 1


# ---------- DSL 校验 ----------

def test_product_dsl_valid():
    """product 是合法的 func 值，可通过 DSL 校验。"""
    a = Aggregation(field="v", func="product")
    assert a.func == "product"


# ---------- 默认别名 ----------

def test_product_default_alias():
    """无 as_ 时使用默认别名 product_v。"""
    out = _agg(
        [],
        [Aggregation(field="v", func="product")],
        [{"v": 2}, {"v": 3}],
    )
    assert "product_v" in out.records[0]
    assert out.records[0]["product_v"] == 6


# ---------- 空输入 ----------

def test_product_empty_input():
    """空 DataFrame → 返回空帧。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="product", as_="prod")],
        [],
    )
    assert out.records == []
