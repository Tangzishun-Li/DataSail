"""Run64-E：表达式新增 concat/reverse/clamp/title/map_value 五函数单测。

覆盖验收标准：
- concat: 多参拼接、None 混入、空串
- reverse: 普通反转、空串、Unicode
- clamp: 在区间内、低于下限、高于上限、None 值
- title: 单词/多词/已有大写
- map_value: 命中、未命中走默认、无默认值抛错
- 各函数在 compute 表达式中组合使用
"""
from __future__ import annotations

import pytest

from app.engine.nodes import safe_eval


def _ev(expr: str, ctx: dict | None = None):
    return safe_eval(expr, ctx or {})


# ---------- concat ----------

def test_concat_basic():
    assert _ev("concat('a', 'b', 'c')") == "abc"


def test_concat_with_separator():
    assert _ev("concat(name, '_', dept)", {"name": "张三", "dept": "技术部"}) == "张三_技术部"


def test_concat_none_skipped():
    assert _ev("concat(a, '_', b)", {"a": "hello", "b": None}) == "hello_"


def test_concat_all_none():
    assert _ev("concat(a, b)", {"a": None, "b": None}) == ""


def test_concat_empty():
    assert _ev("concat('')") == ""


def test_concat_numbers():
    assert _ev("concat(1, 2, 3)") == "123"


# ---------- reverse ----------

def test_reverse_basic():
    assert _ev("reverse('hello')") == "olleh"


def test_reverse_empty():
    assert _ev("reverse('')") == ""


def test_reverse_unicode():
    assert _ev("reverse('你好')") == "好你"


def test_reverse_non_string_passthrough():
    assert _ev("reverse(123)") == 123


# ---------- clamp ----------

def test_clamp_in_range():
    assert _ev("clamp(5, 0, 10)") == 5


def test_clamp_below():
    assert _ev("clamp(-1, 0, 10)") == 0


def test_clamp_above():
    assert _ev("clamp(15, 0, 10)") == 10


def test_clamp_none_passthrough():
    assert _ev("clamp(None, 0, 10)") is None


def test_clamp_float():
    assert _ev("clamp(2.5, 0, 1)") == 1


# ---------- title ----------

def test_title_basic():
    assert _ev("title('hello world')") == "Hello World"


def test_title_single_word():
    assert _ev("title('python')") == "Python"


def test_title_already_titled():
    assert _ev("title('Hello World')") == "Hello World"


def test_title_empty():
    assert _ev("title('')") == ""


def test_title_non_string_passthrough():
    assert _ev("title(42)") == 42


# ---------- map_value ----------

def test_map_value_hit():
    assert _ev("map_value(status, 'active', '活跃', 'inactive', '停用', '未知')", {"status": "active"}) == "活跃"


def test_map_value_default():
    assert _ev("map_value(status, 'active', '活跃', 'inactive', '停用', '未知')", {"status": "deleted"}) == "未知"


def test_map_value_no_default():
    with pytest.raises(ValueError):
        _ev("map_value(status, 'active', '活跃')", {"status": "deleted"})


def test_map_value_numeric():
    assert _ev("map_value(level, 1, '低', 2, '中', 3, '高', '其他')", {"level": 2}) == "中"


def test_map_value_first_match():
    assert _ev("map_value(x, 'a', 1, 'b', 2, 3)", {"x": "a"}) == 1


# ---------- 组合使用 ----------

def test_concat_reverse_combo():
    assert _ev("reverse(concat('a', 'b', 'c'))") == "cba"


def test_clamp_in_concat():
    assert _ev("concat('value: ', str(clamp(v, 0, 100)))", {"v": 150}) == "value: 100"


def test_map_value_in_title():
    assert _ev("title(map_value(role, 'dev', 'developer', 'qa', 'tester', 'user'))", {"role": "dev"}) == "Developer"


def test_title_concat_combo():
    assert _ev("concat(title(first), ' ', title(last))", {"first": "john", "last": "doe"}) == "John Doe"
