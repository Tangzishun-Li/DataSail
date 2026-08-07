"""节点执行器：sql_source / transform / branch / output。

每个执行器输入 DataFrame（多入边已由引擎合并），输出 DataFrame。
SQL 模板参数 {{name}} 一律转成绑定参数，杜绝拼接注入。
"""
from __future__ import annotations

import ast
import operator as _op
import re
from collections import Counter
from typing import Any, Callable, Protocol

from sqlalchemy import create_engine, text

from .dsl import (
    Aggregation, BranchConfig, ColumnSchema, ComputeExpr, DataFrame, FilterRule,
    MapField, OutputConfig, SqlSourceConfig, TransformConfig,
)
from .sqlguard import validate_readonly_sql

PARAM_RE = re.compile(r"""(['"]?)\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}\1""")


class ConnectionProvider(Protocol):
    """根据 datasource_id 返回 SQLAlchemy Engine（由上层注入，便于测试）。"""

    def __call__(self, datasource_id: int) -> Any: ...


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


def safe_eval(expr: str, context: dict[str, Any]) -> Any:
    """受限表达式求值：只允许算术/比较/布尔/取值，禁止属性访问与方法调用。"""
    tree = ast.parse(expr, mode="eval")
    return _eval_node(tree.body, context)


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
        return _OPS[type(node.op)](*vals) if len(vals) == 2 else (_OPS[type(node.op)](vals[0], vals[1]) if len(vals) == 2 else vals[0])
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

def execute_sql_source(cfg: SqlSourceConfig, params: dict[str, Any], provider: ConnectionProvider) -> DataFrame:
    validate_readonly_sql(cfg.sql)
    sql, binds = render_sql_template(cfg.sql, cfg.params, params)
    engine = provider(cfg.datasource_id)
    with engine.connect() as conn:
        result = conn.execute(text(sql), binds)
        rows = result.mappings().all()
    records = [dict(r) for r in rows]
    return DataFrame.from_records(records)


def execute_transform(cfg: TransformConfig, df: DataFrame) -> DataFrame:
    op = cfg.operation
    if op == "map":
        return _transform_map(cfg.fields, df)
    if op == "filter":
        return _transform_filter(cfg.rules, df)
    if op == "aggregate":
        return _transform_aggregate(cfg.group_by, cfg.aggregations, df)
    if op == "dedup":
        return _transform_dedup(cfg.dedup_on, df)
    if op == "compute":
        return _transform_compute(cfg.expressions, df)
    raise ValueError(f"未知 transform 操作: {op}")


def _transform_map(fields: list[MapField], df: DataFrame) -> DataFrame:
    if not fields:
        return df
    records = []
    for rec in df.records:
        out: dict[str, Any] = {}
        for f in fields:
            v = rec.get(f.field)
            if f.cast:
                v = _cast(v, f.cast)
            out[f.as_ or f.field] = v
        records.append(out)
    return DataFrame.from_records(records)


def _transform_filter(rules: list[FilterRule], df: DataFrame) -> DataFrame:
    if not rules:
        return df
    out: list[dict] = []
    for rec in df.records:
        ok = True
        for r in rules:
            if not _match_rule(r, rec):
                ok = False
                break
        if ok:
            out.append(rec)
    return DataFrame.from_records(out)


def _match_rule(r: FilterRule, rec: dict) -> bool:
    if r.expr is not None:
        return bool(safe_eval(r.expr, rec))
    v = rec.get(r.field)
    op = r.op
    if op == "eq":
        return v == r.value
    if op == "ne":
        return v != r.value
    if op == "gt":
        return _cmp(v, r.value, _op.gt)
    if op == "gte":
        return _cmp(v, r.value, _op.ge)
    if op == "lt":
        return _cmp(v, r.value, _op.lt)
    if op == "lte":
        return _cmp(v, r.value, _op.le)
    if op == "contains":
        return r.value in v if isinstance(v, (str, list, tuple, dict)) else False
    if op == "in":
        return v in (r.value or [])
    if op == "not_in":
        return v not in (r.value or [])
    if op == "is_null":
        return v is None
    if op == "not_null":
        return v is not None
    raise ValueError(f"未知过滤操作: {op}")


def _cmp(a: Any, b: Any, fn) -> bool:
    try:
        return fn(a, b)
    except TypeError:
        return False


def _transform_aggregate(group_by: list[str], aggs: list[Aggregation], df: DataFrame) -> DataFrame:
    buckets: dict[tuple, dict] = {}
    order: list[tuple] = []
    for rec in df.records:
        key = tuple(rec.get(g) for g in group_by)
        if key not in buckets:
            buckets[key] = {g: rec.get(g) for g in group_by}
            for a in aggs:
                buckets[key][a.as_ or f"{a.func}_{a.field}"] = _init_agg(a, rec)
            order.append(key)
        else:
            for a in aggs:
                _accum_agg(buckets[key], a, rec)
    records = [_finalize(buckets[k], aggs) for k in order]
    return DataFrame.from_records(records)


def _init_agg(a: Aggregation, rec: dict) -> Any:
    v = rec.get(a.field)
    if a.func == "sum":
        return v if v is not None else 0
    if a.func == "avg":
        return [v] if v is not None else []
    if a.func == "count":
        return 1
    if a.func == "count_distinct":
        return {v} if v is not None else set()
    return v  # min/max 初始值


def _accum_agg(row: dict, a: Aggregation, rec: dict) -> None:
    key = a.as_ or f"{a.func}_{a.field}"
    v = rec.get(a.field)
    cur = row[key]
    if a.func == "sum":
        row[key] = cur + (v or 0)
    elif a.func == "avg":
        if v is not None:
            cur.append(v)
    elif a.func == "count":
        row[key] = cur + 1
    elif a.func == "count_distinct":
        if v is not None:
            cur.add(v)
    elif a.func == "min":
        if v is not None and (cur is None or v < cur):
            row[key] = v
    elif a.func == "max":
        if v is not None and (cur is None or v > cur):
            row[key] = v


def _finalize(row: dict, aggs: list[Aggregation]) -> dict:
    out = dict(row)
    for a in aggs:
        key = a.as_ or f"{a.func}_{a.field}"
        if a.func == "avg":
            vals = out[key]
            out[key] = round(sum(vals) / len(vals), 6) if vals else None
        elif a.func == "count_distinct":
            out[key] = len(out[key])
    return out


def _transform_dedup(dedup_on: list[str], df: DataFrame) -> DataFrame:
    if not dedup_on:
        dedup_on = [c.name for c in df.schema]
    seen: set[tuple] = set()
    out: list[dict] = []
    for rec in df.records:
        key = tuple(rec.get(f) for f in dedup_on)
        if key not in seen:
            seen.add(key)
            out.append(rec)
    return DataFrame.from_records(out)


def _transform_compute(exprs: list[ComputeExpr], df: DataFrame) -> DataFrame:
    if not exprs:
        return df
    out: list[dict] = []
    for rec in df.records:
        r = dict(rec)
        for e in exprs:
            r[e.as_] = safe_eval(e.expr, r)
        out.append(r)
    return DataFrame.from_records(out)


def _cast(v: Any, cast: str) -> Any:
    if cast == "int":
        return int(v) if v is not None else None
    if cast == "float":
        return float(v) if v is not None else None
    if cast == "str":
        return str(v) if v is not None else None
    if cast == "bool":
        return bool(v) if v is not None else None
    return v


def execute_branch(cfg: BranchConfig, df: DataFrame) -> tuple[DataFrame, DataFrame]:
    """返回 (true_frame, false_frame)。"""
    t_recs: list[dict] = []
    f_recs: list[dict] = []
    for rec in df.records:
        ctx = dict(rec)
        for var, src in cfg.variables.items():
            ctx[var] = resolve_value(src, ctx)
        try:
            matched = bool(safe_eval(cfg.condition, ctx))
        except Exception:
            matched = False
        (t_recs if matched else f_recs).append(rec)
    return DataFrame.from_records(t_recs), DataFrame.from_records(f_recs)


def execute_output(cfg: OutputConfig, df: DataFrame) -> Any:
    """输出节点：字段裁剪/重命名，返回最终 JSON 可序列化对象。"""
    if not cfg.fields:
        records = [dict(r) for r in df.records]
    else:
        records = []
        for rec in df.records:
            records.append({f.as_ or f.field: rec.get(f.field) for f in cfg.fields})
    return {"records": records, "count": len(records)}
