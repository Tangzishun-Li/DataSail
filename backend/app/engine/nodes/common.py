'''共享工具：连接/文件提供协议、参数与表达式求值、SQL/文本模板渲染、单元格转换。
从 nodes.py 拆分（A6 结构优化），供 sources/transforms/joins/outputs 复用。'''
from __future__ import annotations

import ast
import calendar
import math
import operator as _op
import re
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from ..dsl import ComputeExpr, DataFrame
from ..lineage import CellError, ExpressionRows, Lineage

PARAM_RE = re.compile(r"""(['"]?)\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}\1""")


class ConnectionProvider(Protocol):
    """根据 datasource_id 返回 SQLAlchemy Engine（由上层注入，便于测试）。"""

    def __call__(self, datasource_id: int) -> Any: ...


class FileProvider(Protocol):
    """根据 file_id 返回上传文件的字节内容（由上层注入，便于测试）。"""

    def __call__(self, file_id: int) -> bytes: ...


# ---------- 参数解析 ----------

def resolve_value(expr: str, params: dict[str, Any]) -> Any:
    """把 'input.status' / 'input.min_amount' / 字面量 解析为实际值。"""
    expr = expr.strip()
    if expr.startswith("input."):
        key = expr[len("input."):]
        if key not in params:
            raise KeyError(f"缺少请求参数: {key}")
        return params[key]
    if expr in params:
        return params[expr]
    return expr


def render_sql_template(sql: str, param_map: dict[str, str], params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """把 {{name}} 替换为 :name 绑定占位符，返回 (sql, 绑定值字典)。"""
    binds: dict[str, Any] = {}
    used: set[str] = set()

    def _repl(m: re.Match) -> str:
        name = m.group(2)
        used.add(name)
        return f":{name}"

    rendered = PARAM_RE.sub(_repl, sql)
    for name in used:
        if name in param_map:
            binds[name] = resolve_value(param_map[name], params)
        elif name in params:
            binds[name] = params[name]
        else:
            raise KeyError(f"SQL 参数 {name} 未提供（配置里没有，请求体里也没有）")
    return rendered, binds


def _sql_literal(value: Any) -> str:
    """值 → SQL 字面量（仅用于回显，不参与执行）。

    - 字符串：单引号包裹、内嵌单引号双写转义（'O''Brien'）；
    - None → NULL；bool → TRUE/FALSE；数值 → 原样；date/datetime → 引号包裹 ISO。
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (datetime, date)):
        return f"'{value.isoformat()}'"
    return "'" + str(value).replace("'", "''") + "'"


def render_sql_final(sql: str, param_map: dict[str, str], params: dict[str, Any]) -> str:
    """把 {{name}} 替换为字面量值，得到「参数渲染后的最终 SQL」（Run32-B 回显用）。

    与 render_sql_template（绑定占位符 :name + 参数值分离）不同，这里把参数值
    直接内联进 SQL，供运行详情展示「这条 SQL 到底执行了什么」。仅用于展示与
    排查，绝不回填执行路径——执行永远走绑定参数（SQL 注入免疫）。

    注意：替换后 SQL 含参数真实值（可能含敏感查询条件），属敏感数据，
    仅 owner/管理员可见（见 routers/runs.py get_run 的归属校验）。
    """
    def _repl(m: re.Match) -> str:
        name = m.group(2)
        if name in param_map:
            v = resolve_value(param_map[name], params)
        elif name in params:
            v = params[name]
        else:
            raise KeyError(f"SQL 参数 {name} 未提供（配置里没有，请求体里也没有）")
        return _sql_literal(v)

    return PARAM_RE.sub(_repl, sql)


# ---------- 安全表达式求值 ----------

# Run38-C：表达式内置函数库（全部纯函数、无副作用，供 _SAFE_BUILTINS 白名单注册）。
# 命名/行为约定：非法输入一律「宽容优先」——能返回合理值就返回，否则原样返回（不抛错），
# 让数据清洗表达式在脏数据上也能跑完；substr 为 1 基（对齐 SQL SUBSTRING）。


def _contains(s: Any, sub: Any) -> bool:
    """s 是否包含子串 sub（sub 须为字符串；None/非字符串输入返回 False）。"""
    return isinstance(s, str) and isinstance(sub, str) and sub in s


def _startswith(s: Any, prefix: Any) -> bool:
    return isinstance(s, str) and isinstance(prefix, str) and s.startswith(prefix)


def _endswith(s: Any, suffix: Any) -> bool:
    return isinstance(s, str) and isinstance(suffix, str) and s.endswith(suffix)


def _replace(s: Any, old: Any, new: Any) -> Any:
    """替换全部子串；非字符串输入原样返回。"""
    if not isinstance(s, str):
        return s
    return s.replace("" if old is None else str(old), "" if new is None else str(new))


def _regex_extract(s: Any, pattern: Any, group: int = 1) -> Any:
    """正则提取：re.search 匹配后返回第 group 组；无匹配返回 None。

    group 默认 1（第一个捕获组），group=0 返回整个匹配；None/非字符串输入
    返回 None；pattern 无效或 group 越界时不抛异常返回 None（宽容优先）。
    """
    if not isinstance(s, str) or not isinstance(pattern, str) or not pattern:
        return None
    try:
        g = int(group)
    except (TypeError, ValueError):
        return None
    try:
        m = re.search(pattern, s)
    except re.error:
        return None
    if m is None:
        return None
    try:
        return m.group(g)
    except (IndexError, ValueError):
        return None


def _regex_replace(s: Any, pattern: Any, repl: Any) -> Any:
    """正则替换：re.sub 替换所有匹配部分；无匹配原样返回。

    repl 支持 \\1 等反向引用（Python re.sub 语义）；None/非字符串输入
    原样返回；pattern 无效时不抛异常原样返回（宽容优先）。
    """
    if not isinstance(s, str) or not isinstance(pattern, str) or not pattern:
        return s
    r = "" if repl is None else str(repl)
    try:
        return re.sub(pattern, r, s)
    except re.error:
        return s


def _split(s: Any, sep: str = ",") -> list:
    """按分隔符拆为列表（可配合 len/下标使用）；None/非字符串返回空列表。"""
    if not isinstance(s, str):
        return []
    return s.split(sep)


def _join(seq: Any, sep: str = "") -> str:
    """列表/元组拼接为字符串（元素转字符串，None 视为空串）；非序列返回空串。"""
    if not isinstance(seq, (list, tuple)):
        return ""
    return sep.join("" if x is None else str(x) for x in seq)


def _substr(s: Any, start: int, length: int | None = None) -> str:
    """1 基截取（对齐 SQL SUBSTRING）：start=1 取第一个字符；start<1 收敛到 1；
    length 省略取到末尾，length<=0 返回空串。"""
    if not isinstance(s, str):
        return ""
    try:
        start_i = max(int(start), 1)
    except (TypeError, ValueError):
        return ""
    if length is None:
        return s[start_i - 1:]
    try:
        n = int(length)
    except (TypeError, ValueError):
        return s[start_i - 1:]
    if n <= 0:
        return ""
    return s[start_i - 1 : start_i - 1 + n]


def _trim(s: Any) -> Any:
    """strip 别名：去首尾空白；非字符串原样返回。"""
    return s.strip() if isinstance(s, str) else s


def _pad_left(s: Any, width: int, fill: str = "0") -> str:
    """左侧补字符到指定宽度（默认补 0，编号补零场景）；None 视为空串，超长不截断。"""
    if s is None:
        s = ""
    if not isinstance(s, str):
        s = str(s)
    try:
        w = int(width)
    except (TypeError, ValueError):
        return s
    if not (isinstance(fill, str) and len(fill) == 1):
        fill = "0"
    if len(s) >= w:
        return s
    return fill * (w - len(s)) + s


def _pad_right(s: Any, width: int, fill: str = " ") -> str:
    """右侧补字符到指定宽度（默认补空格）；None 视为空串，超长不截断。"""
    if s is None:
        s = ""
    if not isinstance(s, str):
        s = str(s)
    try:
        w = int(width)
    except (TypeError, ValueError):
        return s
    if not (isinstance(fill, str) and len(fill) == 1):
        fill = " "
    if len(s) >= w:
        return s
    return s + fill * (w - len(s))


def _coalesce(*args: Any) -> Any:
    """返回第一个非 None 参数；全为 None 返回 None。"""
    for a in args:
        if a is not None:
            return a
    return None


def _ifnull(v: Any, default: Any) -> Any:
    """coalesce 别名：v 为 None 时返回 default。"""
    return default if v is None else v


def _parse_date(v: Any) -> date | datetime | None:
    """把 ISO 字符串 / datetime / date / 数值时间戳归一为日期对象；失败返回 None。

    数值时间戳：秒级（<1e12）直接转，毫秒级（>=1e12）自动除以 1000。
    """
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return v
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            ts = float(v)
            if abs(ts) >= 1e12:
                ts /= 1000.0
            return datetime.fromtimestamp(ts)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        for parser in (
            lambda t: datetime.fromisoformat(t.replace("Z", "+00:00")),
            lambda t: date.fromisoformat(t),
        ):
            try:
                return parser(s)
            except ValueError:
                continue
    return None


def _format_date(v: Any, fmt: str = "%Y-%m-%d") -> Any:
    """按 fmt 格式化日期；接受 ISO 字符串/datetime/date/数值时间戳，非法输入原样返回。"""
    d = _parse_date(v)
    if d is None:
        return v
    try:
        return d.strftime(fmt)
    except (ValueError, TypeError):
        return v


def _date_add(v: Any, days: int = 0, months: int = 0, years: int = 0) -> Any:
    """日期加减，返回 ISO 日期字符串；非法输入原样返回。

    月份按日历月进位（1 月 31 日 +1 月 → 2 月末自动收敛，如 2026-02-28）。
    """
    d = _parse_date(v)
    if d is None:
        return v
    base = d.date() if isinstance(d, datetime) else d
    try:
        days_i, months_i, years_i = int(days), int(months), int(years)
    except (TypeError, ValueError):
        return v
    total_months = months_i + years_i * 12
    if total_months:
        m0 = base.year * 12 + (base.month - 1) + total_months
        y, m = divmod(m0, 12)
        m += 1
        day = min(base.day, calendar.monthrange(y, m)[1])
        base = base.replace(year=y, month=m, day=day)
    return (base + timedelta(days=days_i)).isoformat()


def _floor(x: Any) -> Any:
    try:
        return math.floor(x)
    except (TypeError, ValueError):
        return x


def _ceil(x: Any) -> Any:
    try:
        return math.ceil(x)
    except (TypeError, ValueError):
        return x


def _round_digits(x: Any, n: int = 0) -> Any:
    """round 显式别名：保留 n 位小数（含 round 原生银行家舍入语义）；无法取整原样返回。"""
    try:
        return round(x, int(n))
    except (TypeError, ValueError):
        return x


def _to_int(v: Any, default: int = 0) -> int:
    """安全转整数：支持数字与数字字符串（'3.7'→3，' 8 '→8）；失败返回 default。"""
    if v is None:
        return default
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v)
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(v).strip()))
        except (TypeError, ValueError):
            return default


def _to_float(v: Any, default: float = 0.0) -> float:
    """安全转浮点：支持数字与数字字符串；失败返回 default。"""
    if v is None:
        return default
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


def _to_str(v: Any) -> str:
    """转字符串；None → 空串。"""
    return "" if v is None else str(v)


def _not_empty(v: Any) -> bool:
    """非 None 且非空串（0/False/空列表不算空）。"""
    return v is not None and v != ""


def _is_empty(v: Any) -> bool:
    """None 或空串。"""
    return v is None or v == ""


def _is_none(v: Any) -> bool:
    """是否为 None。"""
    return v is None


def _is_numeric(v: Any) -> bool:
    """是否为数值或可解析为数值的字符串；None/bool/非数值返回 False。"""
    if v is None or isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return False
        try:
            float(s)
            return True
        except ValueError:
            return False
    return False


def _pow(base: Any, exp: Any) -> Any:
    """幂运算：base**exp；非法输入返回 None（宽容优先）。"""
    try:
        return pow(float(base), float(exp))
    except (TypeError, ValueError, OverflowError):
        return None


def _date_extract(v: Any, part: str) -> Any:
    """从日期/字符串提取年/月/日/时/分/星期几；非法输入返回 None。"""
    d = _parse_date(v)
    if d is None:
        return None
    part = part.lower()
    if part == "year":
        return d.year if isinstance(d, (date, datetime)) else None
    if part == "month":
        return d.month if isinstance(d, (date, datetime)) else None
    if part == "day":
        return d.day if isinstance(d, (date, datetime)) else None
    if isinstance(d, datetime):
        if part == "hour":
            return d.hour
        if part == "minute":
            return d.minute
    elif part in ("hour", "minute"):
        return None
    if part == "weekday":
        # 0=周一 ... 6=周日（对齐 Python datetime.weekday）
        return d.weekday() if isinstance(d, (date, datetime)) else None
    return None


def _year(v: Any) -> Any:
    return _date_extract(v, "year")

def _month(v: Any) -> Any:
    return _date_extract(v, "month")

def _day(v: Any) -> Any:
    return _date_extract(v, "day")

def _hour(v: Any) -> Any:
    return _date_extract(v, "hour")

def _minute(v: Any) -> Any:
    return _date_extract(v, "minute")

def _weekday(v: Any) -> Any:
    return _date_extract(v, "weekday")


def _date_diff(date1: Any, date2: Any, unit: str = "days") -> Any:
    """计算两个日期的差值。unit: days/months/years。
    days: (date2 - date1).days
    months: (year2-year1)*12 + (month2-month1)
    years: year2 - year1
    """
    d1 = _parse_date(date1)
    d2 = _parse_date(date2)
    if d1 is None or d2 is None:
        return None
    base1 = d1.date() if isinstance(d1, datetime) else d1
    base2 = d2.date() if isinstance(d2, datetime) else d2
    unit = str(unit).lower()
    if unit == "days":
        return (base2 - base1).days
    if unit == "months":
        return (base2.year - base1.year) * 12 + (base2.month - base1.month)
    if unit == "years":
        return base2.year - base1.year
    return None


def _date_trunc(dt: Any, unit: str = "day") -> Any:
    """截断日期到指定精度。unit: day/week/month/quarter/year。
    day: 不变
    week: 本周一
    month: 本月1日
    quarter: 本季度首月1日
    year: 本年1月1日
    """
    d = _parse_date(dt)
    if d is None:
        return None
    base = d.date() if isinstance(d, datetime) else d
    unit = str(unit).lower()
    if unit == "day":
        return base.isoformat()
    if unit == "week":
        # Monday = 0, Sunday = 6
        monday = base - timedelta(days=base.weekday())
        return monday.isoformat()
    if unit == "month":
        return base.replace(day=1).isoformat()
    if unit == "quarter":
        q_month = ((base.month - 1) // 3) * 3 + 1
        return base.replace(month=q_month, day=1).isoformat()
    if unit == "year":
        return base.replace(month=1, day=1).isoformat()
    return None


def _date_part(dt: Any, field: str) -> Any:
    """增强版日期提取。field: year/month/day/hour/minute/weekday/quarter/week/day_of_year
    相比 _date_extract，额外支持 quarter/week/day_of_year。
    """
    d = _parse_date(dt)
    if d is None:
        return None
    base = d.date() if isinstance(d, datetime) else d
    field = str(field).lower()
    if field == "year":
        return base.year
    if field == "month":
        return base.month
    if field == "day":
        return base.day
    if field == "hour":
        return d.hour if isinstance(d, datetime) else None
    if field == "minute":
        return d.minute if isinstance(d, datetime) else None
    if field == "weekday":
        return base.weekday()  # 0=Monday ... 6=Sunday
    if field == "quarter":
        return (base.month - 1) // 3 + 1
    if field == "week":
        # ISO week number
        return base.isocalendar()[1]
    if field == "day_of_year":
        return base.timetuple().tm_yday
    return None


def _map_value(val, *args):
    """值映射/switch：map_value(val, k1, v1, k2, v2, ..., default)。"""
    if len(args) < 1 or len(args) % 2 == 0:
        raise ValueError("map_value requires at least 1 arg and odd count (key-val pairs + default)")
    for i in range(0, len(args) - 1, 2):
        if val == args[i]:
            return args[i + 1]
    return args[-1]  # default


_SAFE_BUILTINS: dict[str, Any] = {
    "int": int, "float": float, "str": str, "bool": bool, "len": len,
    "abs": abs, "round": round, "pow": _pow, "min": min, "max": max, "sum": sum,
    "lower": lambda s: s.lower() if isinstance(s, str) else s,
    "upper": lambda s: s.upper() if isinstance(s, str) else s,
    "strip": lambda s: s.strip() if isinstance(s, str) else s,
    "now": lambda: __import__("datetime").datetime.now().isoformat(),
    "year": _year, "month": _month, "day": _day,
    "hour": _hour, "minute": _minute, "weekday": _weekday,
    # Run38-C：数据清洗常用函数（键序即前端 EXPR_FUNCTIONS 提示顺序，勿乱调）
    "contains": _contains, "startswith": _startswith, "endswith": _endswith,
    "replace": _replace, "split": _split, "join": _join, "substr": _substr,
    # Run59-B：正则提取/替换（re.search 第 group 组 / re.sub 全替换）
    "regex_extract": _regex_extract, "regex_replace": _regex_replace,
    "trim": _trim, "pad_left": _pad_left, "pad_right": _pad_right,
    "coalesce": _coalesce, "ifnull": _ifnull,
    "format_date": _format_date, "date_add": _date_add,
    "floor": _floor, "ceil": _ceil, "round_digits": _round_digits,
    "to_int": _to_int, "to_float": _to_float, "to_str": _to_str,
    "is_none": _is_none, "is_numeric": _is_numeric,
    "not_empty": _not_empty, "is_empty": _is_empty,
    # Run62-D：日期运算核心函数
    "date_diff": _date_diff, "date_trunc": _date_trunc, "date_part": _date_part,
    # Run64-E：表达式高频缺口补全
    "concat": lambda *args: "".join("" if a is None else str(a) for a in args),
    "reverse": lambda s: s[::-1] if isinstance(s, str) else s,
    "clamp": lambda val, lo, hi: max(lo, min(hi, val)) if val is not None else None,
    "title": lambda s: s.title() if isinstance(s, str) else s,
    "map_value": _map_value,
}

_OPS: dict[type[ast.operator] | type[ast.cmpop] | type[ast.boolop] | type[ast.unaryop], Any] = {
    ast.Add: _op.add, ast.Sub: _op.sub, ast.Mult: _op.mul, ast.Div: _op.truediv,
    ast.FloorDiv: _op.floordiv, ast.Mod: _op.mod, ast.Pow: _op.pow,
    ast.Eq: _op.eq, ast.NotEq: _op.ne, ast.Lt: _op.lt, ast.LtE: _op.le,
    ast.Gt: _op.gt, ast.GtE: _op.ge, ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: _op.is_, ast.IsNot: _op.is_not,
    ast.And: lambda a, b: a and b, ast.Or: lambda a, b: a or b,
    ast.USub: _op.neg, ast.UAdd: _op.pos, ast.Not: _op.not_,
}


_EXPR_TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def _expression_tree(expr: str) -> ast.AST:
    rendered = _EXPR_TEMPLATE_RE.sub(r"\1", expr)
    return ast.parse(rendered, mode="eval").body


def safe_eval(expr: str, context: dict[str, Any]) -> Any:
    """受限表达式求值：只允许算术/比较/布尔/取值，禁止属性访问与方法调用。

    {{name}} 与 SQL/HTTP 参数模板同语法：先渲染为裸标识符再解析，
    因此 {{字段}} 与手写字段名等价，不会破坏任何既有合法表达式。
    """
    return _eval_node(_expression_tree(expr), context)


class _Reads(dict):
    """记录本次求值实际读取的名字，跳过没有进入的条件表达式分支。"""

    def __init__(self, record: dict, overlay: dict) -> None:
        super().__init__(record)
        self.update(overlay)
        self.reads: list[str] = []

    def __getitem__(self, key: str) -> Any:
        self.reads.append(key)
        return super().__getitem__(key)


def traced_eval(
    expr: str, record: dict, overlay: dict, source: Lineage, row: int,
    trees: dict[str, ast.AST], target: str | None = None,
) -> tuple[Any, tuple[str, ...]]:
    """复用既有求值器。请求参数优先级更高，同名列不能当作参数的来源。"""
    ctx = _Reads(record, overlay)
    try:
        # 调试大表时每条表达式只在首次实际用到时解析一次，解析树不跨节点共享。
        if expr not in trees:
            trees[expr] = _expression_tree(expr)
        value = _eval_node(trees[expr], ctx)
    except (ArithmeticError, TypeError, ValueError, LookupError, NameError, SyntaxError) as exc:
        fields = tuple(dict.fromkeys(k for k in ctx.reads if k not in overlay))
        action = f"计算「{target}」" if target else "筛选"
        if isinstance(exc, ZeroDivisionError):
            message = f"{action}时除数为零"
        elif isinstance(exc, NameError):
            message, fields = f"{action}时找不到字段或参数「{exc.name}」", ()
        elif isinstance(exc, SyntaxError):
            message, fields = f"{action}表达式语法有误", ()
        elif isinstance(exc, LookupError):
            message = f"{action}时找不到指定的键或下标"
        else:
            message = f"{action}失败，请检查字段类型、数值范围和函数参数"
        field = target or (fields[0] if len(fields) == 1 else None)
        if not field and isinstance(exc, NameError):
            field = exc.name
        raise CellError(
            message, source, row, fields, field=field, show_row=not isinstance(exc, SyntaxError),
        ) from None
    return value, tuple(dict.fromkeys(k for k in ctx.reads if k not in overlay))


def _apply_expressions(
    exprs: list[ComputeExpr], df: DataFrame, overlay: dict[str, Any] | None = None
) -> DataFrame:
    """逐条表达式顺序求值，后一条可引用前一条产出的字段（compute / script 共用）。"""
    if not exprs:
        return df
    overlay = overlay or {}
    source = df._lineage
    layers: list[ExpressionRows] = []
    trees: dict[str, ast.AST] = {}
    if source is not None:
        for e in exprs:
            source = ExpressionRows(source, e.as_)
            layers.append(source)
    out: list[dict] = []
    for i, rec in enumerate(df.records):
        r = dict(rec)
        for j, e in enumerate(exprs):
            if layers:
                layer = layers[j]
                r[e.as_], names = traced_eval(e.expr, r, overlay, layer.source, i, trees, e.as_)
                layer.add(i, names)
            else:
                r[e.as_] = safe_eval(e.expr, {**r, **overlay})
        out.append(r)
    return DataFrame.from_records(out, lineage=source)


def _eval_node(node: ast.AST, ctx: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, ctx)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ctx:
            return ctx[node.id]
        if node.id in _SAFE_BUILTINS:
            return _SAFE_BUILTINS[node.id]
        raise NameError(f"未知变量: {node.id}", name=node.id)
    if isinstance(node, ast.BinOp):
        op = _OPS[type(node.op)]
        if not isinstance(ctx, _Reads):
            return op(_eval_node(node.left, ctx), _eval_node(node.right, ctx))
        start = len(ctx.reads)
        left = _eval_node(node.left, ctx)
        middle = len(ctx.reads)
        right = _eval_node(node.right, ctx)
        try:
            return op(left, right)
        except (ArithmeticError, TypeError, ValueError) as exc:
            # 仅指向失败子表达式。除零只与实际读取的分母字段相关。
            zero = isinstance(exc, ZeroDivisionError) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
            del ctx.reads[:middle if zero else start]
            raise
    if isinstance(node, ast.UnaryOp):
        return _OPS[type(node.op)](_eval_node(node.operand, ctx))
    if isinstance(node, ast.BoolOp):
        vals = [_eval_node(v, ctx) for v in node.values]
        return _OPS[type(node.op)](vals[0], vals[1]) if len(vals) == 2 else vals[0]
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, ctx)
        for op_, comp in zip(node.ops, node.comparators):
            right = _eval_node(comp, ctx)
            if not _OPS[type(op_)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Subscript):
        base = _eval_node(node.value, ctx)
        idx = _eval_node(node.slice, ctx)
        return base[idx]
    if isinstance(node, ast.List):
        return [_eval_node(e, ctx) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(e, ctx) for e in node.elts)
    if isinstance(node, ast.Dict):
        return {_eval_node(k, ctx): _eval_node(v, ctx) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.Call):
        fn = _eval_node(node.func, ctx)
        if fn not in _SAFE_BUILTINS.values():
            raise ValueError(f"禁止调用: {ast.dump(node.func)}")
        start = len(ctx.reads) if isinstance(ctx, _Reads) else 0
        args = [_eval_node(a, ctx) for a in node.args]
        # Run38-C：支持关键字参数（split(s, sep=',') 等），但拒绝 ** 字典展开
        kwargs: dict[str, Any] = {}
        for kw in node.keywords:
            if kw.arg is None:
                raise ValueError("禁止 ** 字典展开调用")
            kwargs[kw.arg] = _eval_node(kw.value, ctx)
        try:
            return fn(*args, **kwargs)
        except (ArithmeticError, TypeError, ValueError, LookupError):
            if isinstance(ctx, _Reads):
                del ctx.reads[:start]
            raise
    if isinstance(node, ast.IfExp):
        return _eval_node(node.body, ctx) if _eval_node(node.test, ctx) else _eval_node(node.orelse, ctx)
    raise ValueError(f"不支持的表达式语法: {type(node).__name__}")


# ---------- 执行器 ----------

def _coerce_param(value: Any, ptype: str, name: str) -> Any:
    if value is None or ptype == "string" or ptype == "json":
        return value
    try:
        if ptype == "integer":
            return int(value)
        if ptype == "float":
            return float(value)
        if ptype == "boolean":
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {name} 需要 {ptype} 类型，收到: {value!r}") from exc
    return value


TEXT_PARAM_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def render_text_template(template: str, param_map: dict[str, str], params: dict[str, Any]) -> str:
    """把 {{name}} 直接替换为解析后的参数值（用于 URL / 请求头 / body 模板）。

    注意：与 SQL 模板不同，这里不吞掉参数两侧的引号——JSON body 里的
    "\"query\": \"{{kw}}\"" 会原样保留引号，只替换 {{kw}} 本体。
    """

    def _repl(m: re.Match) -> str:
        name = m.group(1)
        if name in param_map:
            return str(resolve_value(param_map[name], params))
        if name in params:
            return str(params[name])
        raise KeyError(f"缺少请求参数: {name}")

    return TEXT_PARAM_RE.sub(_repl, template)


def _get_path(obj: Any, path: str) -> Any:
    """按点分路径取值：data.items → obj["data"]["items"]。数字段按列表下标。"""
    cur = obj
    for part in path.split("."):
        part = part.strip()
        if not part:
            continue
        if isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            if part not in cur:
                raise ValueError(
                    f"data_path 路径 {path!r} 中找不到键 {part!r}（可选键: {sorted(cur)[:8]}）"
                )
            cur = cur[part]
        else:
            raise ValueError(f"data_path 路径 {path!r} 无法解析（到 {part!r} 处中断）")
    return cur


def _coerce_cell(value: str) -> Any:
    s = value.strip()
    if s == "":
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def _coerce_xlsx_cell(value: Any) -> Any:
    """xlsx 单元格 → 标量。openpyxl 已带类型（数字/字符串/日期/布尔），
    只做两件事：date/datetime → ISO 字符串；空字符串 → None。"""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip() if value.strip() else None
    return value


