'''输出类节点执行器：branch / output / union / script。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

from typing import Any

from ..dsl import (
    BranchConfig, ColumnSchema, DataFrame, OutputConfig, ScriptConfig, UnionConfig,
)
from .common import resolve_value, safe_eval

def execute_branch(cfg: BranchConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> tuple[DataFrame, DataFrame]:
    """返回 (true_frame, false_frame)。overlay 为请求参数上下文。"""
    overlay = overlay or {}
    t_recs: list[dict] = []
    f_recs: list[dict] = []
    for rec in df.records:
        ctx = dict(rec)
        ctx.update(overlay)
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


# ---------- union / constant / script ----------

def _align_schema(frames: list[DataFrame]) -> list[ColumnSchema]:
    """多个数据帧按字段名对齐出统一 schema（缺字段补 null）。"""
    names: list[str] = []
    seen: set[str] = set()
    for df in frames:
        for c in df.schema:
            if c.name not in seen:
                seen.add(c.name)
                names.append(c.name)
    return [ColumnSchema(name=n, type="string") for n in names]


def execute_union(cfg: UnionConfig, frames: list[DataFrame]) -> DataFrame:
    """集合运算：union / intersect / except（多输入）。"""
    frames = [f for f in frames if f.row_count > 0 or not f.schema]
    if not frames:
        return DataFrame.empty()
    if cfg.operation == "union":
        merged = frames[0]
        for df in frames[1:]:
            merged = merged.concat(df)
        # 统一 schema：每条记录补齐缺失字段为 null（避免下游 KeyError）
        names = [c.name for c in merged.schema]
        if names:
            merged.records = [
                {n: r.get(n) for n in names} for r in merged.records
            ]
        return merged
    # intersect / except：以第一个输入为准
    base = frames[0]
    others = frames[1:]
    if not others:
        return base
    other_keys: list[list[tuple]] = []
    for df in others:
        keys = [tuple(sorted((k, repr(v)) for k, v in r.items())) for r in df.records]
        other_keys.append(set(keys))
    if cfg.operation == "intersect":
        out = [
            r for r in base.records
            if all(tuple(sorted((k, repr(v)) for k, v in r.items())) in s for s in other_keys)
        ]
    else:  # except
        out = [
            r for r in base.records
            if not any(tuple(sorted((k, repr(v)) for k, v in r.items())) in s for s in other_keys)
        ]
    return DataFrame.from_records(out)


def execute_script(cfg: ScriptConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    """脚本节点：逐条表达式顺序求值，后一条可引用前一条产出的字段。"""
    if not cfg.expressions:
        return df
    overlay = overlay or {}
    out: list[dict] = []
    for rec in df.records:
        r = dict(rec)
        for e in cfg.expressions:
            r[e.as_] = safe_eval(e.expr, {**r, **overlay})
        out.append(r)
    return DataFrame.from_records(out)
