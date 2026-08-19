"""Run38-C：表达式内置函数库单测（common.py _SAFE_BUILTINS 扩展）。

覆盖（验收标准第 4 条）：22 个新函数逐一声明——正常值 + 边界 + 空值（None 输入、
空字符串、非法日期、list 返回值配合 len 使用）；末尾回归既有 14 函数与 safe_eval
安全模型（白名单拒绝、模板渲染、** 展开拒绝）。
"""
from __future__ import annotations

import time

import pytest

from app.engine.nodes import safe_eval


def _ev(expr: str, ctx: dict | None = None):
    return safe_eval(expr, ctx or {})


# ---------- 字符串 ----------

def test_contains():
    assert _ev("contains('已发货', '已')") is True
    assert _ev("contains('待发货', '已')") is False
    assert _ev("contains('abc', '')") is True          # 空子串恒包含
    assert _ev("contains('a,b', ',')") is True
    assert _ev("contains(status, '已')", {"status": None}) is False  # None 输入
    assert _ev("contains(123, '1')") is False          # 非字符串输入
    assert _ev("contains('abc', 1)") is False          # 非字符串子串


def test_startswith():
    assert _ev("startswith('2026-08-12', '2026')") is True
    assert _ev("startswith('2026-08-12', '08')") is False
    assert _ev("startswith('abc', '')") is True
    assert _ev("startswith(name, 'x')", {"name": None}) is False
    assert _ev("startswith('abc', 1)") is False


def test_endswith():
    assert _ev("endswith('order.csv', '.csv')") is True
    assert _ev("endswith('order.csv', 'xlsx')") is False
    assert _ev("endswith('abc', '')") is True
    assert _ev("endswith(note, '!')", {"note": None}) is False


def test_replace():
    assert _ev("replace('a-b-c', '-', '_')") == "a_b_c"
    assert _ev("replace('a-b-c', '-', '')") == "abc"    # 删除子串
    assert _ev("replace('abc', 'x', 'y')") == "abc"     # 未命中原样
    assert _ev("replace(v, 'x', 'y')", {"v": None}) is None  # 非字符串原样
    assert _ev("replace('a1', 1, 'x')") == "ax"         # old/new 自动转字符串


def test_split_returns_list():
    assert _ev("split('a,b,c')") == ["a", "b", "c"]
    assert _ev("split('a|b', '|')") == ["a", "b"]
    assert _ev("split('abc')") == ["abc"]               # 无分隔符整串
    assert _ev("split('a,,c')") == ["a", "", "c"]       # 空段保留
    assert _ev("len(split('a,b,c'))") == 3              # 配合 len 使用
    assert _ev("split('a,b,c')[0]") == "a"              # 配合下标使用
    assert _ev("split(v)", {"v": None}) == []
    assert _ev("split(123)") == []


def test_join():
    assert _ev("join(['a', 'b', 'c'])") == "abc"
    assert _ev("join(['a', 'b'], '-')") == "a-b"
    assert _ev("join([1, 2, 3], ',')") == "1,2,3"       # 元素自动转字符串
    assert _ev("join(['a', None, 'c'], '/')") == "a//c"  # None 视为空串
    assert _ev("join(v)", {"v": None}) == ""
    assert _ev("join('notalist')") == ""                # 非序列返回空串


def test_substr_1based():
    assert _ev("substr('2026-08-12', 1, 4)") == "2026"  # 1 基对齐 SQL
    assert _ev("substr('2026-08-12', 6, 2)") == "08"
    assert _ev("substr('hello', 2)") == "ello"          # 省略 length 取到末尾
    assert _ev("substr('hello', 0, 3)") == "hel"        # start<1 收敛到 1
    assert _ev("substr('hello', 3, 0)") == ""           # length<=0 空串
    assert _ev("substr(v, 1)", {"v": None}) == ""
    assert _ev("substr('hello', 'x')") == ""            # start 非法


def test_trim():
    assert _ev("trim('  hi  ')") == "hi"
    assert _ev("trim('\\t x \\n')") == "x"
    assert _ev("trim(v)", {"v": None}) is None          # 非字符串原样
    assert _ev("trim(42)") == 42


def test_pad_left():
    assert _ev("pad_left('42', 5)") == "00042"          # 默认补 0
    assert _ev("pad_left('42', 5, '*')") == "***42"
    assert _ev("pad_left('abc', 2)") == "abc"           # 超长不截断
    assert _ev("pad_left(v, 3)", {"v": None}) == "000"  # None 视为空串
    assert _ev("pad_left(42, 5)") == "00042"            # 数字自动转字符串


def test_pad_right():
    assert _ev("pad_right('42', 5)") == "42   "         # 默认补空格
    assert _ev("pad_right('42', 5, '0')") == "42000"
    assert _ev("pad_right('abc', 2)") == "abc"
    assert _ev("pad_right(v, 3)", {"v": None}) == "   "


# ---------- 空值 ----------

def test_coalesce():
    assert _ev("coalesce(note, '无')", {"note": None}) == "无"
    assert _ev("coalesce(note, '无')", {"note": "有"}) == "有"
    assert _ev("coalesce(a, b, '兜底')", {"a": None, "b": None}) == "兜底"
    assert _ev("coalesce(a, b)", {"a": None, "b": None}) is None
    assert _ev("coalesce(a, b)", {"a": None, "b": 0}) == 0   # 0 不算空
    assert _ev("coalesce(a, b)", {"a": None, "b": ""}) == ""  # 空串不算空


def test_ifnull():
    assert _ev("ifnull(v, 0)", {"v": None}) == 0
    assert _ev("ifnull(v, 0)", {"v": 5}) == 5
    assert _ev("ifnull(v, '默认')", {"v": ""}) == ""     # 仅 None 触发兜底


# ---------- 日期 ----------

def test_format_date_iso_string():
    assert _ev("format_date('2026-08-12')") == "2026-08-12"
    assert _ev("format_date('2026-08-12', '%Y/%m/%d')") == "2026/08/12"
    assert _ev("format_date('2026-08-12 10:30:00', '%Y-%m-%d')") == "2026-08-12"
    assert _ev("format_date('2026-08-12T10:30:00', '%Y')") == "2026"
    assert _ev("format_date('2026-08-12', '%Y年%m月%d日')") == "2026年08月12日"


def test_format_date_datetime_and_timestamp():
    # datetime 对象（经字段引用）与数值时间戳均可解析
    from datetime import datetime

    assert _ev("format_date(v, '%Y-%m-%d')", {"v": datetime(2026, 3, 5, 9, 0)}) == "2026-03-05"
    ts = time.mktime((2026, 1, 2, 3, 4, 5, 0, 0, -1))
    assert _ev(f"format_date({ts})") == "2026-01-02"          # 秒级时间戳
    assert _ev(f"format_date({ts * 1000})") == "2026-01-02"   # 毫秒级自动换算


def test_format_date_invalid_returns_raw():
    assert _ev("format_date('不是日期')") == "不是日期"
    assert _ev("format_date('2026-13-99')") == "2026-13-99"   # 非法月日
    assert _ev("format_date('')") == ""
    assert _ev("format_date(v)", {"v": None}) is None         # None 原样返回
    assert _ev("format_date(True)") is True                   # 布尔非日期原样返回
    assert _ev("format_date([1, 2])") == [1, 2]               # 非日期容器原样返回


def test_date_add():
    assert _ev("date_add('2026-01-31', days=1)") == "2026-02-01"
    assert _ev("date_add('2026-03-01', days=-1)") == "2026-02-28"
    assert _ev("date_add('2026-01-01', days=10, months=1)") == "2026-02-11"
    assert _ev("date_add('2026-01-31', months=1)") == "2026-02-28"  # 月末收敛
    assert _ev("date_add('2026-01-31', months=2)") == "2026-03-31"
    assert _ev("date_add('2024-02-29', years=1)") == "2025-02-28"   # 闰日收敛
    assert _ev("date_add('2024-02-29', years=4)") == "2028-02-29"
    assert _ev("date_add('2026-01-01')") == "2026-01-01"     # 全默认原样
    assert _ev("date_add('2026-01-01', months=-1)") == "2025-12-01"


def test_date_add_invalid():
    assert _ev("date_add('not-a-date', days=1)") == "not-a-date"
    assert _ev("date_add(v)", {"v": None}) is None
    assert _ev("date_add('2026-01-01', days='x')") == "2026-01-01"  # 参数非法


# ---------- 数学 ----------

def test_floor_ceil():
    assert _ev("floor(3.7)") == 3
    assert _ev("floor(-1.2)") == -2
    assert _ev("ceil(3.2)") == 4
    assert _ev("ceil(-1.2)") == -1
    assert _ev("floor('abc')") == "abc"                # 非法原样返回
    assert _ev("ceil(v)", {"v": None}) is None


def test_round_digits():
    assert _ev("round_digits(3.14159, 2)") == 3.14
    assert _ev("round_digits(3.14159, 0)") == 3
    assert _ev("round_digits(3.14159)") == 3           # n 缺省=0
    assert _ev("round_digits(2.5)") == 2               # round 原生银行家舍入
    assert _ev("round_digits('abc', 2)") == "abc"      # 非法原样返回
    assert _ev("round_digits(v, 2)", {"v": None}) is None


# ---------- 转换 ----------

def test_to_int():
    assert _ev("to_int('42')") == 42
    assert _ev("to_int('3.7')") == 3                   # 数字字符串截断取整
    assert _ev("to_int(' 8 ')") == 8
    assert _ev("to_int('abc')") == 0                   # 失败返回默认 0
    assert _ev("to_int('abc', 9)") == 9                # 自定义默认值
    assert _ev("to_int(v)", {"v": None}) == 0
    assert _ev("to_int('')") == 0
    assert _ev("to_int(3.9)") == 3
    assert _ev("to_int(True)") == 1


def test_to_float():
    assert _ev("to_float('3.14')") == 3.14
    assert _ev("to_float('3')") == 3.0
    assert _ev("to_float('abc')") == 0.0
    assert _ev("to_float('abc', 1.5)") == 1.5
    assert _ev("to_float(v)", {"v": None}) == 0.0
    assert _ev("to_float(2)") == 2.0


def test_to_str():
    assert _ev("to_str(42)") == "42"
    assert _ev("to_str(3.14)") == "3.14"
    assert _ev("to_str(True)") == "True"
    assert _ev("to_str(v)", {"v": None}) == ""         # None → 空串


# ---------- 逻辑 ----------

def test_not_empty_is_empty():
    assert _ev("not_empty(v)", {"v": "x"}) is True
    assert _ev("not_empty(v)", {"v": ""}) is False
    assert _ev("not_empty(v)", {"v": None}) is False
    assert _ev("not_empty(v)", {"v": 0}) is True       # 0 不算空
    assert _ev("is_empty(v)", {"v": ""}) is True
    assert _ev("is_empty(v)", {"v": None}) is True
    assert _ev("is_empty(v)", {"v": "x"}) is False


# ---------- 求值器：关键字参数 / 组合 / 安全 ----------

def test_keyword_args_supported():
    # Run38-C：求值器支持关键字参数（split/substr/format_date/date_add 等按名传参）
    assert _ev("substr('hello world', start=7, length=5)") == "world"
    assert _ev("split('a;b', sep=';')") == ["a", "b"]
    assert _ev("format_date('2026-08-12', fmt='%Y/%m/%d')") == "2026/08/12"
    assert _ev("date_add('2026-01-01', days=10, months=1)") == "2026-02-11"
    assert _ev("to_int('x', default=7)") == 7
    assert _ev("pad_left('4', width=3, fill='0')") == "004"
    assert _ev("join(['a', 'b'], sep='-')") == "a-b"
    assert _ev("round_digits(3.14159, n=3)") == 3.142
    assert _ev("ifnull(v, default='兜底')", {"v": None}) == "兜底"


def test_composition():
    # 新函数可自由组合：截取 → 转换 → 比较 / 空值链式兜底
    assert _ev("to_int(substr('2026-08-12', 6, 2))") == 8
    assert _ev("coalesce(ifnull(v, 'a'), 'b')", {"v": None}) == "a"
    assert _ev("not_empty(status) and contains(status, '已')", {"status": "已发货"}) is True
    assert _ev("to_int(split('1,2,3', ',')[0]) + 1") == 2


def test_existing_14_functions_unchanged():
    # 回归：既有函数签名与行为不变（老流程）
    assert _ev("int('42')") == 42
    assert _ev("float('3.5')") == 3.5
    assert _ev("str(42)") == "42"
    assert _ev("bool(0)") is False
    assert _ev("len('abc')") == 3
    assert _ev("abs(-5)") == 5
    assert _ev("round(3.14159, 2)") == 3.14
    assert _ev("min(3, 1, 2)") == 1
    assert _ev("max(3, 1, 2)") == 3
    assert _ev("sum([1, 2, 3])") == 6
    assert _ev("lower('AbC')") == "abc"
    assert _ev("upper('AbC')") == "ABC"
    assert _ev("strip('  x  ')") == "x"
    assert _ev("lower(v)", {"v": 42}) == 42            # 非字符串原样
    assert _ev("strip(v)", {"v": None}) is None
    assert _ev("now()")[:4].isdigit()                  # ISO 时间串


def test_safe_eval_regression():
    assert _ev("{{a}} + {{b}}", {"a": 1, "b": 2}) == 3
    assert _ev("upper({{name}})", {"name": "xy"}) == "XY"
    assert _ev("'已' in status", {"status": "已发货"}) is True
    assert _ev("1 + 2 * 3") == 7
    assert _ev("[1, 2, 3][1]") == 2
    assert _ev("{{a}} if {{a}} > 5 else 0", {"a": 7}) == 7


def test_security_still_enforced():
    # 白名单外一律拒绝；新增 ** 展开同样拒绝
    for bad in [
        "__import__('os')", "open('/etc/passwd')", "a.__class__", "globals()",
        "print('x')", "eval('1')", "exec('1')", "coalesce(**{'a': 1})",
    ]:
        with pytest.raises(Exception):
            _ev(bad, {"a": 1})


# ---------- Run62-D：日期运算核心函数 ----------

# --- date_diff ---

def test_date_diff_days():
    assert _ev("date_diff('2026-01-01', '2026-01-10')") == 9
    assert _ev("date_diff('2026-01-10', '2026-01-01')") == -9
    assert _ev("date_diff('2026-01-01', '2026-01-01')") == 0


def test_date_diff_months():
    assert _ev("date_diff('2026-01-15', '2026-04-15', unit='months')") == 3
    assert _ev("date_diff('2026-04-15', '2026-01-15', unit='months')") == -3
    assert _ev("date_diff('2025-12-01', '2026-03-01', unit='months')") == 3


def test_date_diff_years():
    assert _ev("date_diff('2020-06-15', '2025-06-15', unit='years')") == 5
    assert _ev("date_diff('2025-06-15', '2020-06-15', unit='years')") == -5


def test_date_diff_cross_year():
    assert _ev("date_diff('2025-12-28', '2026-01-03')") == 6
    assert _ev("date_diff('2024-03-01', '2025-06-01', unit='months')") == 15


# --- date_trunc ---

def test_date_trunc_day():
    assert _ev("date_trunc('2026-08-15')") == "2026-08-15"
    assert _ev("date_trunc('2026-08-15', unit='day')") == "2026-08-15"


def test_date_trunc_week():
    # 2026-08-15 is Saturday → trunc to Monday = 2026-08-10
    assert _ev("date_trunc('2026-08-15', unit='week')") == "2026-08-10"
    # Monday stays Monday
    assert _ev("date_trunc('2026-08-10', unit='week')") == "2026-08-10"


def test_date_trunc_month():
    assert _ev("date_trunc('2026-08-15', unit='month')") == "2026-08-01"
    assert _ev("date_trunc('2026-01-31', unit='month')") == "2026-01-01"


def test_date_trunc_quarter():
    # Aug → Q3 starts July 1
    assert _ev("date_trunc('2026-08-15', unit='quarter')") == "2026-07-01"
    # Jan → Q1 starts Jan 1
    assert _ev("date_trunc('2026-01-15', unit='quarter')") == "2026-01-01"
    # Apr → Q2 starts Apr 1
    assert _ev("date_trunc('2026-04-30', unit='quarter')") == "2026-04-01"
    # Oct → Q4 starts Oct 1
    assert _ev("date_trunc('2026-10-25', unit='quarter')") == "2026-10-01"


def test_date_trunc_year():
    assert _ev("date_trunc('2026-08-15', unit='year')") == "2026-01-01"


# --- date_part ---

def test_date_part_quarter():
    assert _ev("date_part('2026-08-15', field='quarter')") == 3
    assert _ev("date_part('2026-01-01', field='quarter')") == 1
    assert _ev("date_part('2026-04-30', field='quarter')") == 2
    assert _ev("date_part('2026-12-31', field='quarter')") == 4


def test_date_part_week():
    # 2026-08-15 is a Saturday in ISO week 33
    assert _ev("date_part('2026-08-15', field='week')") == 33


def test_date_part_day_of_year():
    assert _ev("date_part('2026-01-01', field='day_of_year')") == 1
    assert _ev("date_part('2026-08-15', field='day_of_year')") == 227


# --- 异常/边界 ---

def test_date_diff_invalid_types():
    assert _ev("date_diff('not-a-date', '2026-01-01')") is None
    assert _ev("date_diff('2026-01-01', 'not-a-date')") is None
    assert _ev("date_diff(v, '2026-01-01')", {"v": None}) is None
    assert _ev("date_diff(True, '2026-01-01')") is None


def test_date_trunc_invalid_unit():
    assert _ev("date_trunc('2026-08-15', unit='invalid')") is None
    assert _ev("date_trunc(v)", {"v": None}) is None
    assert _ev("date_trunc('not-a-date', unit='day')") is None
