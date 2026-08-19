"""Run61-E 表达式引擎扩展——数学×字符串×日期内置函数补全。

覆盖（对照验收清单）：
- 数学：abs / round / pow / min(多值) / max(多值)
- 字符串：upper / lower / strip / replace / contains / startswith / endswith / split / join
- 日期：now / year / month / day / hour / minute / weekday
- 类型判断：is_none / is_empty / is_numeric
- None 宽容：所有函数对 None 输入返回 None 或 False，不抛异常
- ≥20 例
"""
from __future__ import annotations

from datetime import date, datetime

from app.engine.nodes.common import (
    _contains,
    _day,
    _endswith,
    _hour,
    _is_empty,
    _is_none,
    _is_numeric,
    _join,
    _minute,
    _month,
    _pow,
    _replace,
    _split,
    _startswith,
    _weekday,
    _year,
    safe_eval,
)


# ---------- 数学 ----------

def test_abs_negative():
    assert safe_eval("abs(-5)", {}) == 5


def test_abs_positive():
    assert safe_eval("abs(3)", {}) == 3


def test_round_default():
    assert safe_eval("round(3.14)", {}) == 3


def test_round_digits():
    assert safe_eval("round(3.14159, 2)", {}) == 3.14


def test_pow_basic():
    assert safe_eval("pow(2, 3)", {}) == 8.0


def test_pow_float():
    assert safe_eval("pow(9, 0.5)", {}) == 3.0


def test_pow_none_returns_none():
    assert _pow(None, 2) is None


def test_min_multiple():
    assert safe_eval("min(3, 1, 2)", {}) == 1


def test_max_multiple():
    assert safe_eval("max(3, 1, 2)", {}) == 3


# ---------- 字符串 ----------

def test_upper():
    assert safe_eval("upper(\"Hello\")", {}) == "HELLO"


def test_lower():
    assert safe_eval("lower(\"Hello\")", {}) == "hello"


def test_strip():
    assert safe_eval("strip(\"  hi  \")", {}) == "hi"


def test_replace():
    assert _replace("Hello", "l", "r") == "Herro"


def test_contains_true():
    assert _contains("Hello", "ell") is True


def test_contains_false():
    assert _contains("Hello", "xyz") is False


def test_startswith_true():
    assert _startswith("Hello", "He") is True


def test_endswith_true():
    assert _endswith("Hello", "lo") is True


def test_split_default():
    assert _split("a,b,c") == ["a", "b", "c"]


def test_join():
    assert _join(["a", "b"], ",") == "a,b"


# ---------- 日期 ----------

def test_year_from_string():
    assert _year("2026-08-19") == 2026


def test_month_from_string():
    assert _month("2026-08-19") == 8


def test_day_from_string():
    assert _day("2026-08-19") == 19


def test_hour_from_datetime():
    dt = datetime(2026, 8, 19, 14, 30)
    assert _hour(dt) == 14


def test_minute_from_datetime():
    dt = datetime(2026, 8, 19, 14, 30)
    assert _minute(dt) == 30


def test_weekday():
    # 2026-08-19 是星期三 → weekday=2
    assert _weekday("2026-08-19") == 2


def test_hour_from_date_only_returns_none():
    """date 对象没有 hour，应返回 None。"""
    assert _hour(date(2026, 8, 19)) is None


def test_now_returns_string():
    result = safe_eval("now()", {})
    assert isinstance(result, str)
    assert "T" in result  # ISO 格式含 T


def test_year_none_returns_none():
    assert _year(None) is None


def test_month_invalid_string_returns_none():
    assert _month("not-a-date") is None


# ---------- 类型判断 ----------

def test_is_none_true():
    assert _is_none(None) is True


def test_is_none_false():
    assert _is_none(1) is False


def test_is_empty_string():
    assert _is_empty("") is True


def test_is_empty_none():
    assert _is_empty(None) is True


def test_is_empty_nonempty():
    assert _is_empty("a") is False


def test_is_numeric_string():
    assert _is_numeric("123") is True


def test_is_numeric_float_string():
    assert _is_numeric("3.14") is True


def test_is_numeric_alpha():
    assert _is_numeric("abc") is False


def test_is_numeric_none():
    assert _is_numeric(None) is False


def test_is_numeric_bool():
    assert _is_numeric(True) is False


def test_is_numeric_int():
    assert _is_numeric(42) is True


# ---------- None 宽容 ----------

def test_upper_none():
    assert safe_eval("upper(None)", {}) is None


def test_lower_none():
    assert safe_eval("lower(None)", {}) is None


def test_strip_none():
    assert safe_eval("strip(None)", {}) is None


def test_replace_none():
    assert _replace(None, "a", "b") is None


def test_contains_none():
    assert _contains(None, "a") is False


def test_split_none():
    assert _split(None) == []


def test_join_none():
    assert _join(None) == ""


def test_year_none():
    assert _year(None) is None


def test_weekday_none():
    assert _weekday(None) is None
