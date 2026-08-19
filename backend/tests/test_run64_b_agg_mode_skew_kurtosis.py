"""Run64-B 聚合新增 mode/skew/kurtosis（众数+偏度+峰度）测试。

覆盖（对照验收清单）：
- mode: 基本众数、并列众数取较小值、空组
- skew: 对称分布=0、右偏>0、左偏<0
- kurtosis: 均匀分布≈-1.2、尖峰>0
- group_by + mode/skew/kurtosis 组合
- 空帧/单行兜底
所有 skew/kurtosis 期望值与 scipy.stats.skew/kurtosis(bias=False, fisher=True) 对齐。
"""
from __future__ import annotations

import math

import pytest

from app.engine.dsl import Aggregation, DataFrame, TransformConfig
from app.engine.nodes import execute_transform


def _agg(group_by: list[str], aggs: list[Aggregation], records: list[dict]) -> DataFrame:
    return execute_transform(
        TransformConfig(operation="aggregate", group_by=group_by, aggregations=aggs),
        DataFrame.from_records(records),
    )


# ---------- mode: 基本众数 ----------

def test_mode_basic():
    """基本众数：出现频率最高的值。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
        ],
    )
    assert out.records[0]["m"] == 2


def test_mode_tie_returns_smaller():
    """并列众数取较小值（与 pandas mode 一致）。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
            {"g": "a", "v": 2},
        ],
    )
    assert out.records[0]["m"] == 1


def test_mode_empty_group():
    """空组（全部 None）返回 None。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [
            {"g": "a", "v": None},
            {"g": "a", "v": None},
        ],
    )
    assert out.records[0]["m"] is None


def test_mode_skips_none():
    """None 值不参与统计。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [
            {"g": "a", "v": None},
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
            {"g": "a", "v": None},
        ],
    )
    assert out.records[0]["m"] == 5


def test_mode_group_by():
    """多组分组 mode。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
            {"g": "a", "v": 2},
            {"g": "b", "v": 10},
            {"g": "b", "v": 20},
            {"g": "b", "v": 10},
        ],
    )
    by_g = {r["g"]: r for r in out.records}
    assert by_g["a"]["m"] == 2
    assert by_g["b"]["m"] == 10


def test_mode_empty_input():
    """空 DataFrame 返回空帧。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [],
    )
    assert out.records == []


def test_mode_single_value():
    """单值组返回该值。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="mode", as_="m")],
        [{"g": "a", "v": 42}],
    )
    assert out.records[0]["m"] == 42


# ---------- skew: 偏度 ----------

def test_symmetric_skew_zero():
    """对称分布偏度=0。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
            {"g": "a", "v": 4},
            {"g": "a", "v": 5},
        ],
    )
    assert abs(out.records[0]["sk"]) < 0.001


def test_right_skew_positive():
    """右偏分布偏度>0。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 10},
        ],
    )
    assert out.records[0]["sk"] > 0


def test_left_skew_negative():
    """左偏分布偏度<0。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 10},
            {"g": "a", "v": 10},
            {"g": "a", "v": 10},
        ],
    )
    assert out.records[0]["sk"] < 0


def test_skew_known_value():
    """已知数据集偏度计算验证（与 scipy.stats.skew(bias=False) 对齐）。"""
    # [1, 1, 1, 1, 100] — heavy right tail
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 100},
        ],
    )
    # scipy.stats.skew([1,1,1,1,100], bias=False) = 2.236068
    sk = out.records[0]["sk"]
    assert sk is not None
    assert abs(sk - 2.236068) < 0.001


def test_skew_integer_values():
    """整数值偏度验证。"""
    # [1, 1, 1, 10] → skew = 2.0 (scipy verified)
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 10},
        ],
    )
    assert abs(out.records[0]["sk"] - 2.0) < 0.001


def test_skew_insufficient_data():
    """不足 3 个点返回 None。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
        ],
    )
    assert out.records[0]["sk"] is None


def test_skew_all_same():
    """全部相同值（零方差）返回 None。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="skew", as_="sk")],
        [
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
        ],
    )
    assert out.records[0]["sk"] is None


# ---------- kurtosis: 峰度 ----------

def test_uniform_kurtosis_negative():
    """均匀对称分布 [1..5] 峰度=-1.2（与 scipy.stats.kurtosis(bias=False) 对齐）。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="kurtosis", as_="kt")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
            {"g": "a", "v": 4},
            {"g": "a", "v": 5},
        ],
    )
    # scipy.stats.kurtosis([1,2,3,4,5], bias=False, fisher=True) = -1.2
    assert abs(out.records[0]["kt"] - (-1.2)) < 0.001


def test_leptokurtic_positive():
    """尖峰分布峰度>0。"""
    # [1, 1, 1, 1, 1, 100] — concentrated mean + outlier → leptokurtic
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="kurtosis", as_="kt")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 100},
        ],
    )
    # scipy.stats.kurtosis([1,1,1,1,1,100], bias=False) = 6.0
    assert abs(out.records[0]["kt"] - 6.0) < 0.001


def test_kurtosis_known_value():
    """已知数据集峰度验证（与 scipy.stats.kurtosis(bias=False, fisher=True) 对齐）。"""
    # [1, 1, 1, 1, 100] → kurtosis = 5.0 (scipy verified)
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="kurtosis", as_="kt")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 100},
        ],
    )
    kt = out.records[0]["kt"]
    assert kt is not None
    assert abs(kt - 5.0) < 0.001


def test_kurtosis_insufficient_data():
    """不足 3 个点返回 None。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="kurtosis", as_="kt")],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
        ],
    )
    assert out.records[0]["kt"] is None


def test_kurtosis_all_same():
    """全部相同值（零方差）返回 None。"""
    out = _agg(
        ["g"],
        [Aggregation(field="v", func="kurtosis", as_="kt")],
        [
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
        ],
    )
    assert out.records[0]["kt"] is None


# ---------- group_by + mode/skew/kurtosis 组合 ----------

def test_group_by_mode_skew_kurtosis_combined():
    """group_by + mode + skew + kurtosis 同时使用。"""
    out = _agg(
        ["g"],
        [
            Aggregation(field="v", func="mode", as_="m"),
            Aggregation(field="v", func="skew", as_="sk"),
            Aggregation(field="v", func="kurtosis", as_="kt"),
        ],
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 2},
            {"g": "a", "v": 3},
            {"g": "a", "v": 4},
            {"g": "a", "v": 5},
            {"g": "b", "v": 10},
            {"g": "b", "v": 20},
            {"g": "b", "v": 30},
            {"g": "b", "v": 40},
        ],
    )
    by_g = {r["g"]: r for r in out.records}
    # mode: a→1 (tie, smaller wins), b→10 (tie, smaller wins)
    assert by_g["a"]["m"] == 1
    assert by_g["b"]["m"] == 10
    # skew: both symmetric → 0
    assert abs(by_g["a"]["sk"]) < 0.001
    assert abs(by_g["b"]["sk"]) < 0.001
    # kurtosis: uniform [1..5] ≈ -1.2, uniform [10..40 step 10] also uniform
    assert abs(by_g["a"]["kt"] - (-1.2)) < 0.001


# ---------- 空帧 ----------

def test_empty_input():
    """空 DataFrame 返回空帧。"""
    out = _agg(
        ["g"],
        [
            Aggregation(field="v", func="mode", as_="m"),
            Aggregation(field="v", func="skew", as_="sk"),
            Aggregation(field="v", func="kurtosis", as_="kt"),
        ],
        [],
    )
    assert out.records == []


# ---------- DSL 校验 ----------

def test_dsl_validation_mode():
    """mode 是合法的 func 值。"""
    a = Aggregation(field="v", func="mode")
    assert a.func == "mode"


def test_dsl_validation_skew():
    """skew 是合法的 func 值。"""
    a = Aggregation(field="v", func="skew")
    assert a.func == "skew"


def test_dsl_validation_kurtosis():
    """kurtosis 是合法的 func 值。"""
    a = Aggregation(field="v", func="kurtosis")
    assert a.func == "kurtosis"
