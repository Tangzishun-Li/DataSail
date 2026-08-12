'''输出类节点执行器：branch / output / union / script。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

import re
from typing import Any

from ..dsl import (
    BranchConfig, DataFrame, OutputConfig, ScriptConfig, UnionConfig,
)
from .common import _apply_expressions, resolve_value, safe_eval

# ---------- Run40-E 输出层脱敏 ----------
# 数据源级 mask_fields 在输出节点统一打码：计算链保持原始值（join 键 / transform
# 计算不受影响），只有最终 output 结果被脱敏——分享 / 开放端口 / CSV 导出全部
# 消费 output 结果，天然透传脱敏值。

PHONE_RE = re.compile(r"^\d{11}$")  # 手机号：11 位数字
IDCARD_RE = re.compile(r"^\d{17}[\dXx]$")  # 身份证：18 位（17 数字 + 数字/X）
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")  # 邮箱：local@domain.tld


def mask_value(v: Any) -> Any:
    """单值脱敏：按模式打码，未匹配模式整值打码 ****。

    - 手机号（11 位数字）→ 138****1234（保留前 3 后 4）
    - 身份证（18 位）→ 110***********123X（保留前 3 后 4，中间 11 星）
    - 邮箱 → a***@domain.com（本地部分保留首字符）
    - 未匹配任何模式 → ****（整值打码）
    - None → None（空值无可泄漏，保持原样）
    """
    if v is None:
        return v
    s = str(v)
    if PHONE_RE.match(s):
        return f"{s[:3]}****{s[-4:]}"
    if IDCARD_RE.match(s):
        return f"{s[:3]}***********{s[-4:]}"
    if EMAIL_RE.match(s):
        local, _, domain = s.partition("@")
        return f"{local[:1]}***@{domain}"
    return "****"


def apply_mask(records: list[dict], mask_columns: set[str]) -> list[dict]:
    """对记录列表中命中的列逐值打码；未命中列原样（打码副本，不改原始帧）。"""
    if not mask_columns:
        return records
    return [
        {k: (mask_value(v) if k in mask_columns else v) for k, v in rec.items()}
        for rec in records
    ]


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


def execute_output(cfg: OutputConfig, df: DataFrame, mask_columns: set[str] | None = None) -> Any:
    """输出节点：字段裁剪/重命名，返回最终 JSON 可序列化对象。

    Run40-E：mask_columns 非空时对命中列做输出层脱敏（数据源 mask_fields 在
    engine 层解析为具体列名后传入）。字段裁剪场景按「源字段名」判定是否脱敏
    （重命名 as_ 不绕过脱敏）；返回 dict 附 _masked_columns（前端列头 🔒 依据）。
    """
    mask_cols = mask_columns or set()
    if not cfg.fields:
        records = apply_mask([dict(r) for r in df.records], mask_cols)
        masked_keys: set[str] = set(mask_cols)
    else:
        records = []
        masked_keys = set()
        for rec in df.records:
            out_rec = {}
            for f in cfg.fields:
                key = f.as_ or f.field
                v = rec.get(f.field)
                if f.field in mask_cols:
                    v = mask_value(v)
                    masked_keys.add(key)
                out_rec[key] = v
            records.append(out_rec)
        masked_keys = sorted(masked_keys)
    out: dict[str, Any] = {"records": records, "count": len(records)}
    if masked_keys:
        out["_masked_columns"] = sorted(masked_keys)
    # W1：上游 SQL 结果被截断时把标记透传——开放端口响应/试运行面板可见
    if df.truncated:
        out["_truncated"] = True
        out["warning"] = df.warning or f"结果超过 {len(records)} 行已截断"
    return out


# ---------- union / constant / script ----------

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
    """脚本节点：逐条表达式顺序求值（与 transform.compute 同一实现）。"""
    return _apply_expressions(cfg.expressions, df, overlay)
