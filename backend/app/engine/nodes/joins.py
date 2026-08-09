'''join 节点执行器：内存 hash join + 重名字段规避。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

from typing import Any

from ..dsl import DataFrame, JoinConfig

def execute_join(cfg: JoinConfig, left: DataFrame, right: DataFrame) -> DataFrame:
    """按 key 合并两个数据帧（内存 hash join）。

    inner: 只保留左右都命中的行；left: 保留左侧全部行，右侧缺失用 None。
    右侧的 join key 列不输出（与左侧 key 同值，避免冗余）；
    其余右侧字段与左侧重名且未指定 right_prefix 时自动加 "r_" 前缀；
    重命名后仍与左表冲突（左表已存在 r_xxx / 前缀列）时追加 _2/_3 序号保唯一，绝不覆盖左表列。
    """
    right_map: dict[Any, list[dict]] = {}
    for rec in right.records:
        key = rec.get(cfg.right_key)
        right_map.setdefault(key, []).append(rec)

    left_fields = {c.name for c in left.schema}
    prefix = cfg.right_prefix or ""
    # 右侧输出字段：剔除 join key 列（与左侧 key 同值，避免冗余）
    right_field_names = [c.name for c in right.schema if c.name != cfg.right_key]

    out: list[dict] = []
    for lrec in left.records:
        lkey = lrec.get(cfg.left_key)
        matches = right_map.get(lkey) or []
        if not matches and cfg.join_type == "left":
            merged = dict(lrec)
            for f in right_field_names:
                merged[_rename_right(f, left_fields, prefix)] = None
            out.append(merged)
        elif matches:
            for rrec in matches:
                out.append(
                    _merge_join_rec(
                        lrec,
                        {k: v for k, v in rrec.items() if k != cfg.right_key},
                        left_fields,
                        prefix,
                    )
                )
    return DataFrame.from_records(out)


def _rename_right(k: str, left_fields: set[str], prefix: str) -> str:
    """右侧字段输出命名规则（F5 文档化断言）：

    - 未指定 right_prefix 且与左表重名 → 加 "r_" 前缀；
    - 指定 right_prefix → 统一加该前缀（重名与否都加）；
    - 重命名后仍与左表冲突 → 追加 _2/_3 序号保唯一（不覆盖左表列）。
    """
    if prefix:
        base = f"{prefix}{k}"
    elif k in left_fields:
        base = f"r_{k}"
    else:
        return k
    if base not in left_fields:
        return base
    i = 2
    while f"{base}_{i}" in left_fields:
        i += 1
    return f"{base}_{i}"


def _merge_join_rec(left: dict, right: dict, left_fields: set[str], prefix: str) -> dict:
    merged = dict(left)
    for k, v in right.items():
        if k == "":  # 跳过空列名（异常数据）
            continue
        merged[_rename_right(k, left_fields, prefix)] = v
    return merged


