'''join 节点执行器：内存 hash join + 重名字段规避。
从 nodes.py 拆分（A6 结构优化）。

Run60-C：新增 right / full / cross 三种连接类型。
  列命名约定（对称翻转）：
    - inner / left / full：左表为主表，右表为次表——右表字段与左表重名时
      加 "r_" 前缀（或 right_prefix），join key 列处理：
        * inner / left：右侧 key 列不输出（与左侧 key 同值，避免冗余）；
        * full：两侧 key 列都保留（任一 key 都可能为 None，不再冗余）。
    - right：右表为主表，左表为次表——左表字段与右表重名时同样加前缀，
      左侧 key 列不输出（与右侧 key 同值），右侧 key 列保留。
    - cross：无 key 语义，左表字段原样 + 右表字段重名规避；需 max_rows
      上限保护（默认 10000，超出截断并打 truncated/warning 标记）。
'''
from __future__ import annotations

from array import array
from typing import Any

from ..dsl import DataFrame, JoinConfig
from ..lineage import CellError, Lineage


def _pairs(left: DataFrame, right: DataFrame) -> array | None:
    # 每行两个下标，按主表、次表顺序保存。未匹配的一侧用 -1，不落到某一行。
    return array("i") if left._lineage is not None or right._lineage is not None else None


def _joined(
    records: list[dict], pairs: array | None, primary: DataFrame, secondary: DataFrame,
    primary_fields: set[str], secondary_fields: list[str], prefix: str,
) -> DataFrame:
    if pairs is None:
        return DataFrame.from_records(records)
    main, other = primary._lineage, secondary._lineage
    names: dict[str, str | None] = {}
    for name in secondary_fields:
        if name:
            output = _rename_right(name, primary_fields, prefix)
            # 两个次表列可能经前缀处理落入同一列。遇到歧义不推断来源。
            names[output] = name if output not in names else None

    def parents(row: int, field: str):
        if field in primary_fields:
            yield main, pairs[row * 2], field
        elif name := names.get(field):
            yield other, pairs[row * 2 + 1], name

    return DataFrame.from_records(records, lineage=Lineage(parents))


def _join_key(frame: DataFrame, row: int, field: str) -> Any:
    value = frame.records[row].get(field)
    if isinstance(value, (dict, list, set)) and frame._lineage is not None:
        raise CellError(
            f"连接字段「{field}」需要单个值", frame._lineage, row, (field,), field=field,
        )
    return value


def execute_join(cfg: JoinConfig, left: DataFrame, right: DataFrame) -> DataFrame:
    """按 key 合并两个数据帧（内存 hash join）。

    inner: 只保留左右都命中的行；left: 保留左侧全部行，右侧缺失用 None。
    right: 翻转 left 语义——保留右侧全部行，左侧缺失用 None；
    full:  左右未命中均补 None，两侧 key 列都保留；
    cross: 笛卡尔积（左行 × 右行），max_rows 上限截断。

    次表字段与主表重名且未指定 right_prefix 时自动加 "r_" 前缀；
    重命名后仍与主表冲突（主表已存在 r_xxx / 前缀列）时追加 _2/_3 序号保唯一，
    绝不覆盖主表列。
    """
    jt = cfg.join_type
    if jt == "cross":
        return _cross_join(cfg, left, right)
    if jt == "right":
        return _right_join(cfg, left, right)
    if jt == "full":
        return _full_join(cfg, left, right)

    # ---------- inner / left（原逻辑，保持向后兼容） ----------
    pairs = _pairs(left, right)
    right_map: dict[Any, list[int]] = {}
    for j in range(right.row_count):
        key = _join_key(right, j, cfg.right_key)
        right_map.setdefault(key, []).append(j)

    left_fields = {c.name for c in left.schema}
    prefix = cfg.right_prefix or ""
    # 右侧输出字段：剔除 join key 列（与左侧 key 同值，避免冗余）
    right_field_names = [c.name for c in right.schema if c.name != cfg.right_key]

    out: list[dict] = []
    for i, lrec in enumerate(left.records):
        lkey = _join_key(left, i, cfg.left_key)
        matches = right_map.get(lkey) or []
        if not matches and cfg.join_type == "left":
            merged = dict(lrec)
            for f in right_field_names:
                merged[_rename_right(f, left_fields, prefix)] = None
            out.append(merged)
            if pairs is not None:
                pairs.extend((i, -1))
        elif matches:
            for j in matches:
                rrec = right.records[j]
                out.append(
                    _merge_join_rec(
                        lrec,
                        {k: v for k, v in rrec.items() if k != cfg.right_key},
                        left_fields,
                        prefix,
                    )
                )
                if pairs is not None:
                    pairs.extend((i, j))
    return _joined(out, pairs, left, right, left_fields, right_field_names, prefix)


def _right_join(cfg: JoinConfig, left: DataFrame, right: DataFrame) -> DataFrame:
    """右连接：以右表为主，翻转 left 语义。

    迭代右表（主表），左表未命中补 None；右侧 key 列保留（主表 key 不冗余丢弃），
    左侧 key 列不输出（与右侧 key 同值）。左表（次表）字段与右表重名时加前缀。
    """
    pairs = _pairs(left, right)
    left_map: dict[Any, list[int]] = {}
    for j in range(left.row_count):
        key = _join_key(left, j, cfg.left_key)
        left_map.setdefault(key, []).append(j)

    right_fields = {c.name for c in right.schema}
    prefix = cfg.right_prefix or ""
    # 左表输出字段：剔除左 join key 列（右表为主，次表 key 丢弃）
    left_field_names = [c.name for c in left.schema if c.name != cfg.left_key]

    out: list[dict] = []
    for i, rrec in enumerate(right.records):
        rkey = _join_key(right, i, cfg.right_key)
        matches = left_map.get(rkey) or []
        if not matches:
            merged = dict(rrec)
            for f in left_field_names:
                merged[_rename_right(f, right_fields, prefix)] = None
            out.append(merged)
            if pairs is not None:
                pairs.extend((i, -1))
        else:
            for j in matches:
                lrec = left.records[j]
                merged = dict(rrec)
                for k, v in lrec.items():
                    if k == cfg.left_key or k == "":
                        continue
                    merged[_rename_right(k, right_fields, prefix)] = v
                out.append(merged)
                if pairs is not None:
                    pairs.extend((i, j))
    return _joined(out, pairs, right, left, right_fields, left_field_names, prefix)


def _full_join(cfg: JoinConfig, left: DataFrame, right: DataFrame) -> DataFrame:
    """全连接：左右未命中均补 None，两侧 key 列都保留。

    左侧行全部输出（与 left 相同），右侧未命中的行补到尾部（左侧字段全 None）。
    任一 key 都可能为 None，因此两侧 key 列都不再冗余丢弃。
    """
    pairs = _pairs(left, right)
    right_map: dict[Any, list[int]] = {}
    for j in range(right.row_count):
        key = _join_key(right, j, cfg.right_key)
        right_map.setdefault(key, []).append(j)

    left_fields = {c.name for c in left.schema}
    prefix = cfg.right_prefix or ""
    # 右表输出字段：保留 join key 列（full 时两侧 key 可能一方为 None）
    right_field_names = [c.name for c in right.schema]

    out: list[dict] = []
    matched_right_keys: set[Any] = set()
    for i, lrec in enumerate(left.records):
        lkey = _join_key(left, i, cfg.left_key)
        matches = right_map.get(lkey) or []
        if not matches:
            merged = dict(lrec)
            for f in right_field_names:
                merged[_rename_right(f, left_fields, prefix)] = None
            out.append(merged)
            if pairs is not None:
                pairs.extend((i, -1))
        else:
            for j in matches:
                rrec = right.records[j]
                matched_right_keys.add(lkey)
                out.append(_merge_join_rec(lrec, dict(rrec), left_fields, prefix))
                if pairs is not None:
                    pairs.extend((i, j))

    # 右表未命中行：左侧字段全 None，右表字段按重名规避规则输出
    for j, rrec in enumerate(right.records):
        rkey = rrec.get(cfg.right_key)
        if rkey in matched_right_keys:
            continue
        merged = {c.name: None for c in left.schema}
        for k, v in rrec.items():
            if k == "":
                continue
            merged[_rename_right(k, left_fields, prefix)] = v
        out.append(merged)
        if pairs is not None:
            pairs.extend((-1, j))
    return _joined(out, pairs, left, right, left_fields, right_field_names, prefix)


def _cross_join(cfg: JoinConfig, left: DataFrame, right: DataFrame) -> DataFrame:
    """笛卡尔积：左行 × 右行，无 key 语义。

    max_rows 行数上限保护（0 = 不限，默认 10000）：达到上限即停止并
    打 truncated/warning 标记（与 SQL 源 max_rows 截断语义一致）。
    """
    left_fields = {c.name for c in left.schema}
    prefix = cfg.right_prefix or ""
    right_field_names = [c.name for c in right.schema]

    max_rows = cfg.max_rows
    limit = max_rows if max_rows and max_rows > 0 else None

    out: list[dict] = []
    truncated = False
    pairs = _pairs(left, right)
    for i, lrec in enumerate(left.records):
        for j, rrec in enumerate(right.records):
            if limit is not None and len(out) >= limit:
                truncated = True
                break
            merged = dict(lrec)
            for k, v in rrec.items():
                if k == "":
                    continue
                merged[_rename_right(k, left_fields, prefix)] = v
            out.append(merged)
            if pairs is not None:
                pairs.extend((i, j))
        if truncated:
            break

    df = _joined(out, pairs, left, right, left_fields, right_field_names, prefix)
    if truncated:
        df.truncated = True
        df.warning = f"笛卡尔积结果超过 {max_rows} 行已截断"
    return df


def _rename_right(k: str, primary_fields: set[str], prefix: str) -> str:
    """次表字段输出命名规则（F5 文档化断言）：

    - 未指定 right_prefix 且与主表重名 → 加 "r_" 前缀；
    - 指定 right_prefix → 统一加该前缀（重名与否都加）；
    - 重命名后仍与主表冲突 → 追加 _2/_3 序号保唯一（不覆盖主表列）。
    """
    if prefix:
        base = f"{prefix}{k}"
    elif k in primary_fields:
        base = f"r_{k}"
    else:
        return k
    if base not in primary_fields:
        return base
    i = 2
    while f"{base}_{i}" in primary_fields:
        i += 1
    return f"{base}_{i}"


def _merge_join_rec(left: dict, right: dict, left_fields: set[str], prefix: str) -> dict:
    merged = dict(left)
    for k, v in right.items():
        if k == "":  # 跳过空列名（异常数据）
            continue
        merged[_rename_right(k, left_fields, prefix)] = v
    return merged
