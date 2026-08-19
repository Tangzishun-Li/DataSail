"""Run64-A transform split_rows 分列展开/一列拆多行操作测试。

覆盖（对照验收清单）：
- 基本逗号分隔展开
- 自定义分隔符（|）
- 空值跳过（None → 不产出行）
- 非字符串值自动转 str 后 split
- 空字符串产生一行空值
- 输出列名自定义
- 多字段行保留原字段
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.engine.dsl import DataFrame, TransformConfig
from app.engine.nodes import execute_transform


def _split(field: str, separator: str = ",", output: str = "value", records: list[dict] | None = None) -> DataFrame:
    cfg = TransformConfig(
        operation="split_rows",
        split_rows_field=field,
        split_rows_separator=separator,
        split_rows_output=output,
    )
    df = DataFrame.from_records(records or [])
    return execute_transform(cfg, df)


# ---------- 基本逗号分隔展开 ----------

def test_basic_comma_split():
    """基本逗号分隔展开"""
    out = _split(
        field="tags",
        separator=",",
        output="tag",
        records=[
            {"name": "张三", "tags": "Python,Go,Rust"},
            {"name": "李四", "tags": "Java"},
        ],
    )
    assert out.records == [
        {"name": "张三", "tags": "Python,Go,Rust", "tag": "Python"},
        {"name": "张三", "tags": "Python,Go,Rust", "tag": "Go"},
        {"name": "张三", "tags": "Python,Go,Rust", "tag": "Rust"},
        {"name": "李四", "tags": "Java", "tag": "Java"},
    ]


# ---------- 自定义分隔符 ----------

def test_custom_separator_pipe():
    """自定义分隔符 |"""
    out = _split(
        field="items",
        separator="|",
        output="item",
        records=[
            {"id": 1, "items": "A|B|C"},
        ],
    )
    assert out.records == [
        {"id": 1, "items": "A|B|C", "item": "A"},
        {"id": 1, "items": "A|B|C", "item": "B"},
        {"id": 1, "items": "A|B|C", "item": "C"},
    ]


# ---------- 空值跳过 ----------

def test_none_value_skipped():
    """None 值跳过，不产出行"""
    out = _split(
        field="tags",
        records=[
            {"name": "张三", "tags": "Python,Go"},
            {"name": "李四", "tags": None},
            {"name": "王五", "tags": "Java"},
        ],
    )
    assert len(out.records) == 3  # 张三 2 行 + 王五 1 行
    names = [r["name"] for r in out.records]
    assert names == ["张三", "张三", "王五"]


# ---------- 非字符串值自动转 str ----------

def test_non_string_auto_convert():
    """非字符串值自动转 str 后 split"""
    out = _split(
        field="codes",
        separator=",",
        records=[
            {"id": 1, "codes": 123},
            {"id": 2, "codes": True},
        ],
    )
    assert out.records == [
        {"id": 1, "codes": 123, "value": "123"},
        {"id": 2, "codes": True, "value": "True"},
    ]


# ---------- 空字符串产生一行空值 ----------

def test_empty_string_produces_single_empty():
    """空字符串产生一行空值"""
    out = _split(
        field="tags",
        records=[
            {"name": "张三", "tags": "Python"},
            {"name": "李四", "tags": ""},
        ],
    )
    # 李四的空字符串 split(",") → [""]
    assert out.records == [
        {"name": "张三", "tags": "Python", "value": "Python"},
        {"name": "李四", "tags": "", "value": ""},
    ]


# ---------- 输出列名自定义 ----------

def test_custom_output_column_name():
    """输出列名自定义"""
    out = _split(
        field="tags",
        separator=",",
        output="category",
        records=[
            {"name": "张三", "tags": "A,B"},
        ],
    )
    assert out.records == [
        {"name": "张三", "tags": "A,B", "category": "A"},
        {"name": "张三", "tags": "A,B", "category": "B"},
    ]


# ---------- 多字段行保留原字段 ----------

def test_multi_field_row_preserves_original():
    """多字段行保留原字段"""
    out = _split(
        field="tags",
        separator=",",
        output="tag",
        records=[
            {"id": 1, "name": "张三", "age": 20, "tags": "X,Y"},
        ],
    )
    assert len(out.records) == 2
    for rec in out.records:
        assert rec["id"] == 1
        assert rec["name"] == "张三"
        assert rec["age"] == 20
        assert rec["tags"] == "X,Y"
    assert out.records[0]["tag"] == "X"
    assert out.records[1]["tag"] == "Y"


# ---------- DSL 校验：split_rows 无 field → ValidationError ----------

def test_dsl_validation_split_rows_no_field():
    """split_rows 无 split_rows_field → ValidationError"""
    with pytest.raises(ValidationError):
        TransformConfig(operation="split_rows")


# ---------- 空帧输入 ----------

def test_empty_frame():
    """空帧输入 → 返回空帧"""
    out = _split(field="tags", records=[])
    assert out.records == []
    assert out.row_count == 0
