"""Run59-B：正则表达式函数单测（common.py _SAFE_BUILTINS 新增 regex_extract/regex_replace）。

覆盖（验收标准）：regex_extract 基础提取 / group=0 整个匹配 / group=2 第二组 /
无匹配 / None 输入 / 非字符串输入 / 无效正则 / group 越界；regex_replace 基础替换 /
无匹配 / None 输入 / 反向引用 / 无效正则；两函数与既有函数混合使用。

容错约定与既有函数一致：宽容优先——非法输入返回 None/原值，不抛异常。
"""
from __future__ import annotations

import pytest

from app.engine.nodes import safe_eval


def _ev(expr: str, ctx: dict | None = None):
    return safe_eval(expr, ctx or {})


# ---------- regex_extract ----------

def test_regex_extract_basic():
    # 默认 group=1：提取第一个捕获组
    assert _ev("regex_extract('订单号: A-2026-0001', 'A-(\\\\d+)')") == "2026"
    assert _ev("regex_extract('phone: 138-1234-5678', '(\\\\d{3})-(\\\\d{4})-(\\\\d{4})')") == "138"


def test_regex_extract_group0():
    # group=0 返回整个匹配
    assert _ev("regex_extract('2026-08-12', '(\\\\d{4})-(\\\\d{2})', group=0)") == "2026-08"
    assert _ev("regex_extract('abc', '(b)', group=0)") == "b"


def test_regex_extract_group2():
    assert _ev("regex_extract('138-1234-5678', '(\\\\d{3})-(\\\\d{4})-(\\\\d{4})', group=2)") == "1234"
    assert _ev("regex_extract('2026-08-12', '(\\\\d{4})-(\\\\d{2})', group=2)") == "08"


def test_regex_extract_no_match():
    assert _ev("regex_extract('hello world', '(\\\\d+)')") is None
    assert _ev("regex_extract('abc', '(z)')") is None


def test_regex_extract_none_and_nonstring():
    assert _ev("regex_extract(v, '(\\\\d+)')", {"v": None}) is None
    assert _ev("regex_extract(12345, '(\\\\d+)')") is None       # 非字符串
    assert _ev("regex_extract('abc123', None)") is None          # pattern None
    assert _ev("regex_extract('abc123', 123)") is None           # pattern 非字符串
    assert _ev("regex_extract('abc123', '')") is None            # 空 pattern


def test_regex_extract_invalid_pattern_and_group():
    assert _ev("regex_extract('abc', '(')") is None              # 无效正则不抛异常
    assert _ev("regex_extract('abc', '(b)', group=9)") is None   # group 越界
    assert _ev("regex_extract('abc', '(b)', group='x')") is None # group 非数字


# ---------- regex_replace ----------

def test_regex_replace_basic():
    assert _ev("regex_replace('a1b2c3', '\\\\d', '#')") == "a#b#c#"
    assert _ev("regex_replace('2026-08-12', '-', '/')") == "2026/08/12"
    # 反向引用 \1
    assert _ev("regex_replace('2026-08-12', '(\\\\d{4})-(\\\\d{2})-(\\\\d{2})', '\\\\1/\\\\2/\\\\3')") == "2026/08/12"


def test_regex_replace_no_match():
    assert _ev("regex_replace('hello', '\\\\d', '#')") == "hello"


def test_regex_replace_none_and_nonstring():
    assert _ev("regex_replace(v, '\\\\d', '#')", {"v": None}) is None
    assert _ev("regex_replace(12345, '\\\\d', '#')") == 12345     # 非字符串原样
    assert _ev("regex_replace('abc123', None, '#')") == "abc123"  # pattern None 原样
    assert _ev("regex_replace('abc123', 456, '#')") == "abc123"   # pattern 非字符串原样
    assert _ev("regex_replace('abc123', '', '#')") == "abc123"  # 空 pattern 原样


def test_regex_replace_invalid_pattern():
    assert _ev("regex_replace('abc', '(', '#')") == "abc"         # 无效正则原样返回


# ---------- 混合使用 ----------

def test_regex_compose_with_other_functions():
    # 提取 → 转整数 → 运算
    assert _ev("to_int(regex_extract('数量: 42 件', '(\\\\d+)')) + 8") == 50
    # 替换 → 截取 → 比较
    assert _ev("substr(regex_replace('2026-08-12', '-', ''), 1, 4)") == "2026"
    # 提取 → 空值兜底
    assert _ev("coalesce(regex_extract(note, '(\\\\d+)'), '无编号')", {"note": None}) == "无编号"
    # 提取 → contains
    assert _ev("contains(regex_extract('order-AB12', '([A-Z]+\\\\d+)'), 'AB')") is True
    # 替换 → upper
    assert _ev("upper(regex_replace('a-b-c', '-', '_'))") == "A_B_C"


def test_regex_keyword_args_supported():
    # 求值器关键字参数与既有函数一致
    assert _ev("regex_extract('138-1234-5678', '(\\\\d{3})-(\\\\d{4})-(\\\\d{4})', group=3)") == "5678"
    assert _ev("regex_extract('abc123', '(\\\\d+)', group=0)") == "123"
