'''transform 节点执行器：map / filter / aggregate / dedup / compute / sort / limit。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

import operator as _op
from functools import cmp_to_key
from typing import Any

from ..dsl import (
    Aggregation, ComputeExpr, DataFrame, FilterRule, MapField, SortField,
)
from .common import resolve_value, safe_eval

def execute_transform(cfg: TransformConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    """overlay：请求参数上下文（如开始节点输出的参数），合并进表达式求值环境。"""
    op = cfg.operation
    if op == "map":
        return _transform_map(cfg.fields, df)
    if op == "filter":
        return _transform_filter(cfg.rules, df, overlay)
    if op == "aggregate":
        return _transform_aggregate(cfg.group_by, cfg.aggregations, df)
    if op == "dedup":
        return _transform_dedup(cfg.dedup_on, df)
    if op == "compute":
        return _transform_compute(cfg.expressions, df, overlay)
    if op == "sort":
        return _transform_sort(cfg.sort_by, df)
    if op == "limit":
        # limit 支持数字或表达式（如 input.top_n，由请求参数解析）
        limit = cfg.limit
        if isinstance(limit, str):
            limit = resolve_value(limit, overlay or {})
        try:
            limit = int(limit or 0)
        except (TypeError, ValueError):
            raise ValueError(f"limit 无法解析为数字: {cfg.limit!r}")
        return _transform_limit(limit, cfg.offset, df)
    raise ValueError(f"未知 transform 操作: {op}")


def _transform_sort(sort_by: list[SortField], df: DataFrame) -> DataFrame:
    if not sort_by:
        return df

    def _cmp(a: dict, b: dict) -> int:
        for s in sort_by:
            va, vb = a.get(s.field), b.get(s.field)
            if va is None and vb is None:
                continue
            if va is None:
                return 1  # None 恒排最后（升降序一致）
            if vb is None:
                return -1
            try:
                if va == vb:
                    continue
                less = va < vb
            except TypeError:
                less = str(va) < str(vb)
            if s.order == "desc":
                less = not less
            return -1 if less else 1
        return 0

    records = sorted(df.records, key=cmp_to_key(_cmp))
    return DataFrame.from_records(records)


def _transform_limit(limit: int, offset: int, df: DataFrame) -> DataFrame:
    if limit <= 0:
        limit = len(df.records)
    records = df.records[offset : offset + limit]
    return DataFrame.from_records(records)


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


def _transform_filter(rules: list[FilterRule], df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    if not rules:
        return df
    overlay = overlay or {}
    out: list[dict] = []
    for rec in df.records:
        ok = True
        for r in rules:
            if not _match_rule(r, rec, overlay):
                ok = False
                break
        if ok:
            out.append(rec)
    return DataFrame.from_records(out)


def _match_rule(r: FilterRule, rec: dict, overlay: dict[str, Any] | None = None) -> bool:
    if r.expr is not None:
        return bool(safe_eval(r.expr, {**rec, **(overlay or {})}))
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


def _transform_compute(exprs: list[ComputeExpr], df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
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


