'''共享工具：连接/文件提供协议、参数与表达式求值、SQL/文本模板渲染、单元格转换。
从 nodes.py 拆分（A6 结构优化），供 sources/transforms/joins/outputs 复用。'''
from __future__ import annotations

import ast
import operator as _op
import re
from datetime import date, datetime
from typing import Any, Protocol

from ..dsl import ComputeExpr, DataFrame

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

_SAFE_BUILTINS: dict[str, Any] = {
    "int": int, "float": float, "str": str, "bool": bool, "len": len,
    "abs": abs, "round": round, "min": min, "max": max, "sum": sum,
    "lower": lambda s: s.lower() if isinstance(s, str) else s,
    "upper": lambda s: s.upper() if isinstance(s, str) else s,
    "strip": lambda s: s.strip() if isinstance(s, str) else s,
    "now": lambda: __import__("datetime").datetime.now().isoformat(),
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


def safe_eval(expr: str, context: dict[str, Any]) -> Any:
    """受限表达式求值：只允许算术/比较/布尔/取值，禁止属性访问与方法调用。

    {{name}} 与 SQL/HTTP 参数模板同语法：先渲染为裸标识符再解析，
    因此 {{字段}} 与手写字段名等价，不会破坏任何既有合法表达式。
    """
    rendered = _EXPR_TEMPLATE_RE.sub(r"\1", expr)
    tree = ast.parse(rendered, mode="eval")
    return _eval_node(tree.body, context)


def _apply_expressions(
    exprs: list[ComputeExpr], df: DataFrame, overlay: dict[str, Any] | None = None
) -> DataFrame:
    """逐条表达式顺序求值，后一条可引用前一条产出的字段（compute / script 共用）。"""
    if not exprs:
        return df
    overlay = overlay or {}
    out: list[dict] = []
    for rec in df.records:
        r = dict(rec)
        for e in exprs:
            r[e.as_] = safe_eval(e.expr, {**r, **overlay})
        out.append(r)
    return DataFrame.from_records(out)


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
        raise NameError(f"未知变量: {node.id}")
    if isinstance(node, ast.BinOp):
        return _OPS[type(node.op)](_eval_node(node.left, ctx), _eval_node(node.right, ctx))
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
        args = [_eval_node(a, ctx) for a in node.args]
        return fn(*args)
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


