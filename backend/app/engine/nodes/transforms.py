'''transform 节点执行器：map / filter / aggregate / dedup / compute / sort / limit / sample / pivot / unpivot / flatten / fill / conditional。
从 nodes.py 拆分（A6 结构优化）。'''
from __future__ import annotations

import json
import math
import operator as _op
import random
from array import array
from collections import Counter
from functools import cmp_to_key
from itertools import repeat
from statistics import median as _median
from typing import Any

from ..dsl import (
    Aggregation, ConditionalRule, DataFrame, FillSpec, FilterRule, MapField, SortField, TransformConfig,
)
from ..lineage import CellError, GroupRows, Lineage, project
from .common import _apply_expressions, resolve_value, safe_eval, traced_eval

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
        return _transform_dedup(cfg.dedup_on, df, cfg.dedup_strategy, cfg.dedup_order_by)
    if op == "compute":
        return _apply_expressions(cfg.expressions, df, overlay)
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
    if op == "sample":
        return _transform_sample(cfg.n, cfg.pct, cfg.seed, df)
    if op == "pivot":
        return _transform_pivot(cfg.group_by, cfg.pivot_field, cfg.value_field, cfg.agg, df)
    if op == "unpivot":
        return _transform_unpivot(cfg.id_fields, cfg.value_fields, cfg.key_name, cfg.value_name, df)
    if op == "flatten":
        return _transform_flatten(cfg.flatten_separator, cfg.flatten_arrays, df)
    if op == "fill":
        return _transform_fill(cfg.fill_fields, df)
    if op == "conditional":
        return _transform_conditional(cfg.conditional_rules, cfg.conditional_alias, df, overlay)
    if op == "split_rows":
        return _transform_split_rows(cfg.split_rows_field, cfg.split_rows_separator, cfg.split_rows_output, df)
    if op == "rolling":
        return _transform_rolling(cfg.rolling_func, cfg.rolling_field, cfg.rolling_window, cfg.rolling_min_periods, df)
    if op == "reindex":
        return _transform_reindex(cfg.reindex_group_by, cfg.reindex_order_by, cfg.reindex_start, cfg.reindex_alias, df)
    raise ValueError(f"未知 transform 操作: {op}")


def _sort_comparator(sort_by: list[SortField]):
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

    return _cmp


def _transform_sort(sort_by: list[SortField], df: DataFrame) -> DataFrame:
    if not sort_by:
        return df
    _cmp = _sort_comparator(sort_by)
    if df._lineage is not None:
        order = sorted(range(df.row_count), key=cmp_to_key(lambda a, b: _cmp(df.records[a], df.records[b])))
        return df.take(order)
    records = sorted(df.records, key=cmp_to_key(_cmp))
    return DataFrame.from_records(records)


def _transform_limit(limit: int, offset: int, df: DataFrame) -> DataFrame:
    if limit <= 0:
        limit = len(df.records)
    return df.take(range(df.row_count)[offset : offset + limit])


def _transform_sample(
    n: int | None, pct: float | None, seed: int | None, df: DataFrame
) -> DataFrame:
    """随机抽样（Run57-C）：n 行数优先（精确取 n 行），pct 比例兜底（0-100，按行数 ceil）。

    上限保护：请求行数超过全量时按全量返回，不报错；空输入返回空。
    seed 固定可复现（random.Random(seed)），seed=None 每次随机（系统熵）。
    """
    total = len(df.records)
    if total == 0:
        return df
    if n is not None:
        k = int(n)
    else:
        k = math.ceil(total * (pct or 0) / 100)
    if k >= total:
        return df
    if k <= 0:
        return DataFrame.from_records([])
    rng = random.Random(seed) if seed is not None else random.Random()
    if df._lineage is not None:
        return df.take(rng.sample(range(total), k))
    return DataFrame.from_records(rng.sample(df.records, k))


def _transform_map(fields: list[MapField], df: DataFrame) -> DataFrame:
    if not fields:
        return df
    records = []
    source = df._lineage
    for i, rec in enumerate(df.records):
        out: dict[str, Any] = {}
        for f in fields:
            v = rec.get(f.field)
            if f.cast:
                try:
                    v = _cast(v, f.cast)
                except (TypeError, ValueError, OverflowError):
                    if source is None:
                        raise
                    kind = {"int": "整数", "float": "数值"}.get(f.cast, f.cast)
                    raise CellError(
                        f"「{f.field}」无法转换为{kind}", source, i, (f.field,), field=f.field,
                    ) from None
            out[f.as_ or f.field] = v
        records.append(out)
    columns = {f.as_ or f.field: (f.field,) for f in fields}
    return DataFrame.from_records(records, lineage=project(source, columns=columns, keep=False))


def _transform_filter(rules: list[FilterRule], df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    if not rules:
        return df
    overlay = overlay or {}
    source = df._lineage
    trees = {}

    def matching_rows():
        for i, rec in enumerate(df.records):
            for r in rules:
                if source is not None and r.expr is not None:
                    matched, _ = traced_eval(r.expr, rec, overlay, source, i, trees)
                else:
                    try:
                        matched = _match_rule(r, rec, overlay)
                    except (TypeError, ValueError):
                        if source is None:
                            raise
                        raise CellError(
                            "筛选失败，请检查字段类型和筛选条件", source, i,
                            (r.field,) if r.field else (), field=r.field,
                        ) from None
                if not matched:
                    break
            else:
                yield i

    return df.take(matching_rows())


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
    groups: dict[tuple, int] = {}
    buckets: list[dict] = []
    source = df._lineage
    trace = None
    if source is not None:
        columns: dict[str, str | None] = {}
        for a in aggs:
            name = a.as_ or f"{a.func}_{a.field}"
            # count 统计整组行数，不读取配置中的字段值。
            columns[name] = None if name in columns or a.func == "count" else a.field
        trace = GroupRows(source, group_by, columns)
        for a in aggs:
            name = a.as_ or f"{a.func}_{a.field}"
            if columns[name] is not None and a.func in ("min", "max", "first", "last"):
                trace.selected[name] = array("I")
    for i, rec in enumerate(df.records):
        key = tuple(rec.get(g) for g in group_by)
        try:
            group = groups.setdefault(key, len(buckets))
        except TypeError:
            if source is None:
                raise
            raise CellError("分组字段需要单个值", source, i, group_by) from None
        new = group == len(buckets)
        if new:
            buckets.append({g: rec.get(g) for g in group_by})
        bucket = buckets[group]
        if trace is not None:
            trace.add(group, i)
        for a in aggs:
            name = a.as_ or f"{a.func}_{a.field}"
            previous = bucket.get(name) if trace is not None else None
            try:
                if new:
                    bucket[name] = _init_agg(a, rec)
                else:
                    _accum_agg(bucket, a, rec)
            except (ArithmeticError, TypeError, ValueError):
                if trace is None:
                    raise
                raise _aggregate_error(df, trace, group, a, i) from None
            if trace is not None and name in trace.selected:
                if new:
                    trace.selected[name].append(i)
                if a.func in ("first", "last"):
                    # 随排序键一起移动，确保有 order_by 时指向真实选中行。
                    bucket[name][-1].append(i)
                elif bucket[name] is not previous:
                    trace.selected[name][group] = i
            elif trace is not None and a.func not in ("count", "sum") and rec.get(a.field) is None:
                trace.ignore(name, i)
    records = [_finalize(bucket, aggs, df, trace, i) for i, bucket in enumerate(buckets)]
    return DataFrame.from_records(records, lineage=trace)


def _aggregate_error(
    df: DataFrame, trace: GroupRows, group: int, agg: Aggregation, row: int | None = None,
) -> CellError:
    field = agg.field
    message = f"聚合「{field}」失败，请检查字段类型和数值范围"
    name = agg.as_ or f"{agg.func}_{field}"
    if row is not None and agg.func in ("min", "max") and name in trace.selected:
        # 极值比较失败涉及本条和当前候选。长组截取前几行会遗漏实际参与比较的值。
        selected = trace.selected[name]
        if group < len(selected):
            pair = (row, selected[group])
            compared = Lineage(lambda _, f: ((trace.source, i, f) for i in pair))
            return CellError(message, compared, row, (field,), field=field)
    if agg.func in ("sum", "avg", "median", "percentile", "product"):
        # 求和等运算可能在读到下一条合法输入时才失败，优先找组内非数字。
        for i in trace.members(group):
            value = df.records[i].get(field)
            if value is not None and not isinstance(value, (int, float)):
                return CellError(message, trace.source, i, (field,), field=field)
    if row is not None and agg.func not in ("sum", "min", "max", "product"):
        return CellError(message, trace.source, row, (field,), field=field)
    # 无法归因到某一条输入时给出相关组成员，不把组序号误作输入行号。
    members = Lineage(lambda g, f: ((trace.source, i, f) for i in trace.members(g)))
    return CellError(message, members, group, (field,), field=field, show_row=False)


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
    # Run60-A：median / percentile 收集全部非空值（空组回退 None）
    if a.func in ("median", "percentile"):
        return [v] if v is not None else []
    # Run60-A：string_agg 按输入序拼接（跳过 None）
    if a.func == "string_agg":
        return [v] if v is not None else []
    # Run61-B：array_agg 收集分组内非 None 值为 list（保留原始类型）
    if a.func == "array_agg":
        return [v] if v is not None else []
    # Run62-B：variance/stddev 用 Welford 在线算法（数值稳定，单次遍历，不存全值）
    if a.func in ("variance", "stddev"):
        if v is not None:
            return {"count": 1, "mean": float(v), "m2": 0.0}
        return {"count": 0, "mean": 0.0, "m2": 0.0}
    # Run64-B：mode 用 Counter 统计频次（finalize 取最高频值）
    if a.func == "mode":
        return Counter({v: 1}) if v is not None else Counter()
    # Run64-B：skew/kurtosis 用累积 sum/sum_sq/sum_cb/sum4/count（finalize 用 Fisher-Pearson / Fisher）
    if a.func in ("skew", "kurtosis"):
        if v is not None:
            fv = float(v)
            return {"count": 1, "sum": fv, "sum_sq": fv * fv, "sum_cb": fv ** 3, "sum4": fv ** 4}
        return {"count": 0, "sum": 0.0, "sum_sq": 0.0, "sum_cb": 0.0, "sum4": 0.0}
    # Run60-A：first/last 按组内 order_by 排序后取首/尾；无 order_by 时 = 输入顺序。
    # 延迟排序：accum 阶段只追加 (排序键, 值)，finalize 统一排序保证跨记录稳定。
    if a.func in ("first", "last"):
        if a.order_by:
            # 排序键元组：None 恒排最后（与 _transform_sort 一致），非 None 原值比较
            keys = tuple((rec.get(s.field) is None, rec.get(s.field)) for s in a.order_by)
        else:
            keys = ()
        return [[keys, v]]
    # Run63-B：product 连乘（None 跳过，全 None 返回 None；与 min/max 同策略）
    if a.func == "product":
        return v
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
    elif a.func in ("median", "percentile"):
        if v is not None:
            cur.append(v)
    elif a.func == "string_agg":
        if v is not None:
            cur.append(v)
    elif a.func == "array_agg":
        if v is not None:
            cur.append(v)
    elif a.func in ("variance", "stddev"):
        if v is not None:
            cur["count"] += 1
            delta = v - cur["mean"]
            cur["mean"] += delta / cur["count"]
            delta2 = v - cur["mean"]
            cur["m2"] += delta * delta2
    elif a.func == "mode":
        if v is not None:
            cur[v] += 1
    elif a.func in ("skew", "kurtosis"):
        if v is not None:
            fv = float(v)
            cur["count"] += 1
            cur["sum"] += fv
            cur["sum_sq"] += fv * fv
            cur["sum_cb"] += fv ** 3
            cur["sum4"] += fv ** 4
    elif a.func in ("first", "last"):
        if a.order_by:
            keys = tuple((rec.get(s.field) is None, rec.get(s.field)) for s in a.order_by)
        else:
            keys = ()
        cur.append([keys, v])
    elif a.func == "product":
        if v is not None:
            row[key] = v if cur is None else cur * v


def _finalize(
    row: dict, aggs: list[Aggregation], df: DataFrame | None = None,
    trace: GroupRows | None = None, group: int = 0,
) -> dict:
    out = dict(row)
    for a in aggs:
        try:
            _finalize_field(out, a)
        except (ArithmeticError, TypeError, ValueError):
            if trace is None or df is None:
                raise
            raise _aggregate_error(df, trace, group, a) from None
        if trace is not None and a.func in ("first", "last"):
            key = a.as_ or f"{a.func}_{a.field}"
            if key in trace.selected:
                trace.selected[key][group] = row[key][0 if a.func == "first" else -1][2]
    return out


def _finalize_field(out: dict, a: Aggregation) -> None:
    key = a.as_ or f"{a.func}_{a.field}"
    if a.func == "avg":
        vals = out[key]
        out[key] = round(sum(vals) / len(vals), 6) if vals else None
    elif a.func == "sum":
        # P1-3：浮点累加也会产生噪声（28992.749999999996），统一保留 6 位
        out[key] = round(out[key], 6)
    elif a.func == "count_distinct":
        out[key] = len(out[key])
    elif a.func == "median":
        out[key] = _quantile(sorted(out[key]), 0.5) if out[key] else None
    elif a.func == "percentile":
        vals = sorted(out[key])
        out[key] = _quantile(vals, a.percentile_p / 100.0) if vals else None
    elif a.func == "string_agg":
        out[key] = a.separator.join(str(x) for x in out[key]) if out[key] else None
    elif a.func == "array_agg":
        # Run61-B：保留原始类型（int 还是 int，不拼字符串）；全空组返回空列表
        out[key] = out[key] if out[key] else []
    elif a.func == "product":
        # Run63-B：连乘结果保留 6 位小数；全 None 组返回 None
        out[key] = round(out[key], 6) if out[key] is not None else None
    elif a.func in ("variance", "stddev"):
        # Run62-B：Welford 最终化（ddof=1 样本方差，与 Excel STDEV.S / pandas 一致）
        st = out[key]
        if st["count"] < 2:
            out[key] = None
        else:
            out[key] = math.sqrt(st["m2"] / (st["count"] - 1)) if a.func == "stddev" else st["m2"] / (st["count"] - 1)
    elif a.func == "mode":
        # Run64-B：频次最高值；并列时取较小值（与 pandas mode 一致）
        ctr = out[key]
        if not ctr:
            out[key] = None
        else:
            max_freq = max(ctr.values())
            # 保留并列最高频的值，取最小
            candidates = [v for v, f in ctr.items() if f == max_freq]
            out[key] = min(candidates)
    elif a.func in ("skew", "kurtosis"):
        # Run64-B：Fisher-Pearson 偏度 / Fisher 超额峰度（与 scipy.stats.skew/kurtosis(bias=False) 对齐）
        # scipy 公式使用 biased central moments (m2/n, m3/n, m4/n)
        st = out[key]
        n = st["count"]
        if n < 3:
            out[key] = None
        else:
            mean = st["sum"] / n
            m2 = st["sum_sq"] - n * mean * mean  # sum of squared deviations
            m3 = st["sum_cb"] - 3 * mean * st["sum_sq"] + 2 * n * mean ** 3  # sum of cubed deviations
            m4 = st["sum4"] - 4 * mean * st["sum_cb"] + 6 * mean * mean * st["sum_sq"] - 3 * n * mean ** 4
            # biased central moments
            mu2 = m2 / n
            mu3 = m3 / n
            mu4 = m4 / n
            if mu2 <= 0:
                out[key] = None
            else:
                if a.func == "skew":
                    # G1 = sqrt(n*(n-1)) / (n-2) * mu3 / mu2^1.5
                    out[key] = round(
                        math.sqrt(n * (n - 1)) / (n - 2) * mu3 / mu2 ** 1.5,
                        6,
                    )
                else:
                    # G2 = ((n²-1)*mu4/mu2² - 3(n-1)²) / ((n-2)(n-3))
                    out[key] = round(
                        ((n * n - 1) * mu4 / (mu2 * mu2) - 3 * (n - 1) ** 2) / ((n - 2) * (n - 3)),
                        6,
                    )
    elif a.func in ("first", "last"):
        pairs = out[key]
        if not pairs:
            out[key] = None
            return
        if a.order_by:
            # 稳定排序：按配置的排序键（asc 升序；desc 反转键实现降序）
            import functools

            def _cmp(x: tuple, y: tuple) -> int:
                for i, s in enumerate(a.order_by):
                    xk, yk = x[0][i], y[0][i]
                    # (is_none, value) 键：None 恒排最后（升降序一致，与 _transform_sort 相同）
                    if xk == yk:
                        continue
                    if xk[0] != yk[0]:
                        return -1 if not xk[0] else 1
                    try:
                        less = xk[1] < yk[1]
                    except TypeError:
                        less = str(xk[1]) < str(yk[1])
                    if s.order == "desc":
                        less = not less
                    return -1 if less else 1
                return 0

            pairs.sort(key=functools.cmp_to_key(_cmp))
        out[key] = pairs[0][1] if a.func == "first" else pairs[-1][1]


def _quantile(vals: list, p: float) -> Any:
    """线性插值分位（numpy 式 'linear' 方法）。vals 已升序。

    p=0 → 最小值，p=1 → 最大值；中间值按位置插值：
    idx = p * (n - 1)，取 floor 与 ceil 两邻近值线性加权。
    """
    n = len(vals)
    if n == 0:
        return None
    if n == 1:
        return vals[0]
    pos = p * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    weight = pos - lo
    if weight == 0:
        return vals[lo]
    a, b = vals[lo], vals[hi]
    try:
        return round(a + (b - a) * weight, 6)
    except TypeError:
        # 非数值（字符串/混合类型）回退：取邻近位置值
        return vals[lo] if weight < 0.5 else vals[hi]


# ---------- Run59-A：pivot（行转列）/ unpivot（列转行） ----------


def _transform_pivot(
    group_by: list[str],
    pivot_field: str,
    value_field: str,
    agg: str,
    df: DataFrame,
) -> DataFrame:
    """行转列：长表 → 宽表。

    按 group_by 分组；pivot_field 的非空唯一值（首次出现序）生成动态列名；
    value_field 按 agg（sum/avg/count/min/max）聚合填充单元格。
    缺失组合（该分组下没有对应 pivot 值的记录）：
      - sum / count → 0（不存在即零条/零和，与 aggregate 节点口径一致）
      - avg / min / max → None（无数据即空）
    pivot_field 为 None 的记录不产出列也不计入任何列（分组本身保留）。
    """
    pivot_cols: list[str] = []
    seen: set[Any] = set()
    for rec in df.records:
        v = rec.get(pivot_field)
        if v is not None and v not in seen:
            seen.add(v)
            pivot_cols.append(str(v))

    buckets: dict[tuple, dict] = {}
    order: list[tuple] = []
    source = df._lineage
    trace = GroupRows(source, group_by, {}) if source is not None else None
    groups: dict[tuple, int] = {}
    columns = {c: j for j, c in enumerate(pivot_cols)} if trace is not None else {}
    positions = array("i")
    # 极值保留真正入选的行。并列时沿用聚合器选中的首行。
    selected: dict[tuple[int, str], int] | None = (
        {} if trace is not None and agg in ("min", "max") else None
    )
    for i, rec in enumerate(df.records):
        key = tuple(rec.get(g) for g in group_by)
        if key not in buckets:
            buckets[key] = {g: rec.get(g) for g in group_by}
            for c in pivot_cols:
                buckets[key][c] = _pivot_cell_init(agg)
            if trace is not None:
                groups[key] = len(order)
            order.append(key)
        pv = rec.get(pivot_field)
        name = str(pv) if pv is not None else None
        value = rec.get(value_field)
        if trace is not None:
            trace.add(groups[key], i)
            # 1、1.0 等原值去重后可能只有一个列名。与实际聚合一致，未生成列不追踪。
            positions.append(columns.get(name, -1) if name is not None and value is not None else -1)
        if name is not None and name in buckets[key]:
            previous = buckets[key][name]
            try:
                current = _pivot_cell_accum(agg, previous, value)
            except (ArithmeticError, TypeError, ValueError):
                if source is None:
                    raise
                if selected is not None and (prior := selected.get((groups[key], name))) is not None:
                    # 比较失败可能是前一个入选值的类型不匹配，不能只指向新读到的值。
                    pair = Lineage(lambda row, field, other=prior: ((source, row, field), (source, other, field)))
                    raise CellError(
                        "行转列时无法比较两个值，请检查字段类型", pair, i, (value_field,), field=value_field,
                    ) from None
                raise CellError(
                    "行转列时无法聚合，请检查数值列类型", source, i, (value_field,), field=value_field,
                ) from None
            buckets[key][name] = current
            if selected is not None and current is not previous:
                selected[groups[key], name] = i

    def parents(row: int, name: str):
        if trace is not None:
            if name in columns:
                if selected is not None:
                    winner = selected.get((row, name))
                    if winner is not None:
                        yield source, winner, value_field
                    return
                for i in trace.members(row):
                    if positions[i] == columns[name]:
                        yield source, i, value_field
            else:
                yield from trace.parents(row, name)

    records = []
    for group, k in enumerate(order):
        try:
            records.append(_pivot_cell_final(buckets[k], pivot_cols, agg))
        except (ArithmeticError, TypeError, ValueError):
            if source is None or trace is None:
                raise
            for i in trace.members(group):
                if positions[i] >= 0 and not isinstance(df.records[i].get(value_field), (int, float)):
                    raise CellError(
                        "行转列时无法聚合，请检查数值列类型", source, i, (value_field,), field=value_field,
                    ) from None
            raise
    return DataFrame.from_records(records, lineage=Lineage(parents) if source is not None else None)


def _pivot_cell_init(agg: str) -> Any:
    if agg == "sum":
        return 0
    if agg == "avg":
        return []
    if agg == "count":
        return 0
    return None  # min/max 起始哨兵（无记录保持 None）


def _pivot_cell_accum(agg: str, cur: Any, v: Any) -> Any:
    if v is None:
        return cur
    if agg == "sum":
        return cur + v
    if agg == "avg":
        cur.append(v)
        return cur
    if agg == "count":
        return cur + 1
    if agg == "min":
        return v if cur is None or v < cur else cur
    if agg == "max":
        return v if cur is None or v > cur else cur
    return cur


def _pivot_cell_final(row: dict, pivot_cols: list[str], agg: str) -> dict:
    out = dict(row)
    for c in pivot_cols:
        cur = out[c]
        if agg == "avg":
            # P1-3：浮点累加同样会产生噪声，统一保留 6 位（与 aggregate 同口径）
            out[c] = round(sum(cur) / len(cur), 6) if cur else None
        elif agg == "sum":
            out[c] = round(cur, 6)
    return out


def _transform_unpivot(
    id_fields: list[str],
    value_fields: list[str],
    key_name: str,
    value_name: str,
    df: DataFrame,
) -> DataFrame:
    """列转行：宽表 → 长表。

    每条记录按 value_fields 展开：id_fields 原样透传，每个展开字段产出
    一行 {**id 值, key_name: 字段名, value_name: 单元格值}。
    空输入 → 空帧；value_fields 为空在 DSL 校验层拦截（此处防御性直接返回）。
    """
    if not value_fields:
        return df
    out: list[dict] = []
    for rec in df.records:
        base = {f: rec.get(f) for f in id_fields}
        for f in value_fields:
            row = dict(base)
            row[key_name] = f
            row[value_name] = rec.get(f)
            out.append(row)
    source = df._lineage

    def parents(row: int, field: str):
        index, column = divmod(row, len(value_fields))
        if field == value_name:
            yield source, index, value_fields[column]
        elif field != key_name and field in id_fields:
            yield source, index, field

    return DataFrame.from_records(out, lineage=Lineage(parents) if source is not None else None)


def _transform_dedup(
    dedup_on: list[str],
    df: DataFrame,
    strategy: str = "first",
    order_by: list[SortField] | None = None,
) -> DataFrame:
    """去重（Run60-D 保留策略增强）。

    first（默认）：保留每组首行，输出保持输入顺序 —— 原行为不变。
    last：保留每组尾行。order_by 非空时先按 order_by 排序（与 sort 节点
    同口径：None 恒排最后、类型冲突按字符串比较），排序后取每组最后一行；
    order_by 为空时按输入顺序取每组最后一次出现。
    输出顺序：两组皆按「各组首见序」输出（first 为输入首见序；last 为
    排序后首见序），与 pandas drop_duplicates(keep=first/last) 语义一致。
    """
    if not dedup_on:
        dedup_on = [c.name for c in df.schema]
    if strategy == "last" and order_by:
        df = _transform_sort(order_by, df)
    # dict 保留各组首见序；只存选中的输入下标。
    picked: dict[tuple, int] = {}
    for i, rec in enumerate(df.records):
        key = tuple(rec.get(f) for f in dedup_on)
        if strategy == "last" or key not in picked:
            picked[key] = i
    return df.take(picked.values())


# ---------- Run60-B：fill 空值填充 ----------


def _transform_fill(fill_fields: list[FillSpec], df: DataFrame) -> DataFrame:
    """整列级空值填充（Run60-B）。

    与 coalesce/ifnull 的表达式级单值不同，fill 是整列级操作：
    对 fill_fields 中声明的每一列按 strategy 填充空值（None）。

    strategy:
      - value  用户指定常量（spec.value，任意 JSON 标量，None 视为「不填」）
      - ffill  前值填充（pad）：沿用最近一个非空值；开头连续空保持 None
      - bfill  后值填充（backfill）：沿用之后最近一个非空值；结尾连续空保持 None
      - mean   列均值（仅数值列参与计算，非数值全忽略；全空列保持 None）
      - median 列中位数（仅数值列；全空列保持 None；偶数个取中间两数均值）

    未出现在 fill_fields 中的列原样保留。行序与输入一致（原地改写，无排序）。
    空输入返回空帧。
    """
    if not fill_fields or not df.records:
        return df
    records = [dict(r) for r in df.records]
    source = df._lineage
    for spec in fill_fields:
        field = spec.field
        if field not in records[0]:
            continue
        strategy = spec.strategy
        if source is not None and any(r.get(field) is None for r in records):
            source = _fill_lineage(source, records, spec)
        if strategy == "value":
            if spec.value is None:
                continue  # 填充常量 None 无意义，跳过
            for rec in records:
                if rec.get(field) is None:
                    rec[field] = spec.value
        elif strategy == "ffill":
            _fill_ffill(records, field)
        elif strategy == "bfill":
            _fill_bfill(records, field)
        elif strategy == "mean":
            _fill_stat(records, field, mode="mean")
        elif strategy == "median":
            _fill_stat(records, field, mode="median")
    return DataFrame.from_records(records, lineage=source)


def _fill_lineage(source: Lineage, records: list[dict], spec: FillSpec) -> Lineage:
    field = spec.field
    mode = spec.strategy
    indices = array("i", range(len(records)))
    donors = array("I")
    if mode in ("mean", "median"):
        donors.extend(
            i for i, rec in enumerate(records)
            if isinstance(v := rec.get(field), (int, float)) and not isinstance(v, bool)
        )
        if not donors:
            return source
    last = -1
    order = range(len(records))
    for i in (reversed(order) if mode == "bfill" else order):
        if records[i].get(field) is not None:
            last = i
        elif mode in ("ffill", "bfill") and last >= 0:
            indices[i] = last
        elif donors or (mode == "value" and spec.value is not None):
            indices[i] = -1

    def parents(row: int, name: str):
        if name != field:
            yield source, row, name
        elif indices[row] >= 0:
            yield source, indices[row], field
        else:
            for i in donors:
                yield source, i, field

    return Lineage(parents)


def _transform_conditional(
    rules: list[ConditionalRule],
    alias: str,
    df: DataFrame,
    overlay: dict[str, Any] | None = None,
) -> DataFrame:
    """条件赋值（Run61-C）：按顺序匹配 when 条件，首个命中写 then 值。

    对每行依次求值 rules 中的 when 表达式（与 branch/compute 同安全沙箱），
    首个返回 truthy 的规则决定该行的 then 值；无匹配时取 else_ 值。
    输出列名 = alias（默认 "condition"），原帧列全部保留。
    空输入或无规则时直接返回原帧。
    """
    if not rules or not df.records:
        return df
    ctx = dict(overlay or {})
    # else 兜底值：取最后一个非 None 的 else_ 作为默认值
    else_value = None
    for rule in reversed(rules):
        if rule.else_ is not None:
            else_value = rule.else_
            break
    records = [dict(r) for r in df.records]
    for rec in records:
        row_ctx = {**ctx, **rec}
        value = else_value  # else 兜底
        for rule in rules:
            try:
                matched = bool(safe_eval(rule.when, row_ctx))
            except Exception:
                matched = False
            if matched:
                value = rule.then
                break
        rec[alias] = value
    return DataFrame.from_records(records, lineage=project(df._lineage, columns={alias: ()}))


def _fill_ffill(records: list[dict], field: str) -> None:
    """前值填充：None 处沿用最近一个非空值；开头连续空保持 None。"""
    last = None
    for rec in records:
        v = rec.get(field)
        if v is None:
            rec[field] = last
        else:
            last = v


def _fill_bfill(records: list[dict], field: str) -> None:
    """后值填充：None 处沿用之后最近一个非空值；结尾连续空保持 None。"""
    next_val = None
    for rec in reversed(records):
        v = rec.get(field)
        if v is None:
            rec[field] = next_val
        else:
            next_val = v


def _fill_stat(records: list[dict], field: str, mode: str) -> None:
    """均值/中位数填充：仅数值列参与，全空列保持 None。

    数值判定：int / float（bool 是 int 子类，单独排除，避免把 True/False
    当 1/0 参与统计）。混合列（数值 + 字符串）同样只统计数值部分。
    """
    vals = [
        v for r in records
        if (v := r.get(field)) is not None
        and isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    if not vals:
        return  # 全空 / 全非数值：无法统计，保持 None
    if mode == "mean":
        stat = round(sum(vals) / len(vals), 6)
    else:
        stat = round(_median(vals), 6)
    for rec in records:
        if rec.get(field) is None:
            rec[field] = stat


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


def _transform_flatten(separator: str, arrays: str, df: DataFrame) -> DataFrame:
    """Run59-C：展开嵌套 JSON/数组为扁平行。

    separator 点号分隔嵌套键（"." 默认，自定义如 "__" 防键名冲突）。
    arrays 数组处理策略：
      - expand: 数组每个元素一行（笛卡尔展开，无数组字段复制到每行）；
                多数组同时存在时按最长数组展开，短数组缺位补 None；
                嵌套数组（数组元素本身是 dict）继续递归展开其内部键；
                空数组展开为一行（该键值为 None）——保证每行一致性。
      - json:   数组整体保留为 JSON 字符串（如 "[1, 2]"）。
      - index:  列名带下标（tags[0]/tags[1]），单行输出。

    Schema 从展平后的首条记录推断（所有键取并集，DataFrame.from_records）。
    """
    if not separator.strip():
        separator = "."
    out: list[dict[str, Any]] = []
    rows = array("I") if df._lineage is not None else None
    # 嵌套路径可能与本来就含分隔符的列重名，仅保留明确透传的顶层字段。
    direct = {
        c.name for c in df.schema if rows is not None and c.name and separator not in c.name and "[" not in c.name
    }
    for i, rec in enumerate(df.records):
        before = len(out)
        if arrays == "json":
            out.append(_flatten_rec_json(rec, separator))
        elif arrays == "index":
            out.append(_flatten_rec_index(rec, separator))
        else:
            out.extend(_flatten_rec_expand(rec, separator))
        if rows is not None:
            rows.extend(repeat(i, len(out) - before))
            if isinstance(rec.get(""), (list, dict)):
                direct.clear()
            direct.difference_update(k for k, v in rec.items() if isinstance(v, (list, dict)))
    return DataFrame.from_records(
        out, lineage=project(df._lineage, rows, {name: (name,) for name in direct}, keep=False),
    )


def _flatten_rec_json(rec: dict, sep: str) -> dict[str, Any]:
    """展开为单行；数组保留为 JSON 字符串（json 模式）。"""
    flat: dict[str, Any] = {}

    def walk(value: Any, prefix: str) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                key = f"{prefix}{sep}{k}" if prefix else k
                walk(v, key)
        elif isinstance(value, list):
            flat[prefix] = json.dumps(value, ensure_ascii=False)
        else:
            flat[prefix] = value

    walk(rec, "")
    return flat


def _flatten_rec_index(rec: dict, sep: str) -> dict[str, Any]:
    """展开为单行；数组列名带下标（index 模式），如 tags[0]/tags[1]。"""
    flat: dict[str, Any] = {}

    def walk(value: Any, prefix: str) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                key = f"{prefix}{sep}{k}" if prefix else k
                walk(v, key)
        elif isinstance(value, list):
            for i, v in enumerate(value):
                walk(v, f"{prefix}[{i}]")
        else:
            flat[prefix] = value

    walk(rec, "")
    return flat


def _flatten_rec_expand(rec: dict, sep: str) -> list[dict[str, Any]]:
    """展开为多行（expand 模式）：数组元素逐行，无数组字段复制到每行。"""
    # 找到最大的数组长度（用于对齐多数组笛卡尔展开）
    max_len = 1
    for v in rec.values():
        if isinstance(v, list) and len(v) > max_len:
            max_len = len(v)

    rows: list[dict[str, Any]] = []
    for i in range(max_len):
        flat: dict[str, Any] = {}

        def walk(value: Any, prefix: str, idx: int) -> None:
            if isinstance(value, dict):
                for k, v in value.items():
                    key = f"{prefix}{sep}{k}" if prefix else k
                    walk(v, key, idx)
            elif isinstance(value, list):
                if idx < len(value):
                    elem = value[idx]
                    # 数组元素本身是 dict → 继续递归展开（嵌套数组）
                    if isinstance(elem, dict):
                        for k, v in elem.items():
                            key = f"{prefix}{sep}{k}" if prefix else k
                            walk(v, key, idx)
                    elif isinstance(elem, list):
                        # 二维数组：保留为 JSON 字符串（无法二维展开）
                        flat[prefix] = json.dumps(elem, ensure_ascii=False)
                    else:
                        flat[prefix] = elem
                else:
                    # 短数组缺位补 None（对齐最长数组）
                    flat[prefix] = None
            else:
                flat[prefix] = value

        walk(rec, "", i)
        rows.append(flat)
    return rows


# ---------- Run64-A：split_rows 分列展开 / 一列拆多行 ----------


def _transform_split_rows(field: str, separator: str, output: str, df: DataFrame) -> DataFrame:
    """分列展开（Run64-A）：将包含分隔符的字段展开为多行。

    对每条记录取 field 值，按 separator 分割得到列表；
    每个元素复制该行为新行，output 列赋值为该元素。

    - None / 空字符串值 → 跳过该行（不产出任何行）
    - 非字符串值先 str() 再 split（int/float/bool 自动转字符串）
    - 空分隔符兜底为 ","（防御性）
    - 原帧所有字段保留，追加 output 列
    """
    if not separator:
        separator = ","
    out: list[dict] = []
    rows = array("I") if df._lineage is not None else None
    for i, rec in enumerate(df.records):
        v = rec.get(field)
        if v is None:
            continue
        parts = str(v).split(separator)
        if not parts:
            continue
        for part in parts:
            row = dict(rec)
            row[output] = part
            out.append(row)
        if rows is not None:
            rows.extend(repeat(i, len(parts)))
    return DataFrame.from_records(out, lineage=project(df._lineage, rows, {output: (field,)}))
# ---------- Run63-A: rolling 滑动窗口聚合 ----------


def _transform_rolling(
    func: str,
    field: str,
    window: int,
    min_periods: int,
    df: DataFrame,
) -> DataFrame:
    """滑动窗口聚合（Run63-A）。

    按输入顺序逐行计算，窗口向前（含当前行，最多取前 window-1 行）。
    窗口内跳过 None 值；当非空值数 < min_periods 时输出 None。

    func:
      - moving_avg:   窗口内非空值之和 / 非空值个数
      - moving_sum:   窗口内非空值之和
      - moving_count: 窗口内非空值个数
    不支持 partition_by（transform 级只有全帧窗口）。
    输出列名 = f"{func}_{field}"，原帧列全部保留。
    """
    if not df.records:
        return df

    out_name = f"{func}_{field}"
    records = [dict(r) for r in df.records]
    window = max(1, window)
    min_periods = max(1, min_periods)
    source = df._lineage
    numeric = bytearray(len(records)) if source is not None else None

    for i in range(len(records)):
        # 窗口起点：向前最多 window-1 行
        start = max(0, i - window + 1)
        vals = []
        if numeric is not None:
            current = records[i].get(field)
            numeric[i] = isinstance(current, (int, float)) and not isinstance(current, bool)
        for j in range(start, i + 1):
            v = records[j].get(field)
            if v is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(v)

        if len(vals) < min_periods:
            records[i][out_name] = None
        elif func == "moving_avg":
            records[i][out_name] = round(sum(vals) / len(vals), 6)
        elif func == "moving_sum":
            records[i][out_name] = round(sum(vals), 6)
        elif func == "moving_count":
            records[i][out_name] = len(vals)

    def parents(row: int, name: str):
        if name != out_name:
            yield source, row, name
        elif numeric is not None:
            for i in range(max(0, row - window + 1), row + 1):
                if numeric[i]:
                    yield source, i, field

    return DataFrame.from_records(records, lineage=Lineage(parents) if source is not None else None)


def _transform_reindex(
    group_by: list[str],
    order_by: list[SortField],
    start: int,
    alias: str,
    df: DataFrame,
) -> DataFrame:
    """Run63-E 分组重编号：为每行生成分组内连续编号。

    按 group_by 分组，每组从 start 开始递增；组内按 order_by 排序后编号
    （None 恒排最后，与 _transform_sort 同约定）。order_by 为空时按输入顺序编号。
    group_by 为空时全表一个分组。
    """
    if not df.records:
        return df

    # 全表一个分组：直接按 order_by 排序后编号
    if not group_by:
        if order_by:
            df = _transform_sort(order_by, df)
        result = [{**rec, alias: start + i} for i, rec in enumerate(df.records)]
        return DataFrame.from_records(result, lineage=project(df._lineage, columns={alias: ()}))

    # 按 group_by 分组
    from itertools import groupby as _groupby

    def _group_key(index: int) -> tuple:
        rec = df.records[index]
        return tuple((rec.get(f) is None, rec.get(f)) for f in group_by)

    compare = _sort_comparator(order_by)
    positions = sorted(range(df.row_count), key=_group_key)
    rows = array("I") if df._lineage is not None else None
    result = []
    for _key, group_iter in _groupby(positions, key=_group_key):
        group = list(group_iter)
        if order_by:
            group.sort(key=cmp_to_key(lambda a, b: compare(df.records[a], df.records[b])))
        if rows is not None:
            rows.extend(group)
        for i, index in enumerate(group):
            result.append({**df.records[index], alias: start + i})
    return DataFrame.from_records(result, lineage=project(df._lineage, rows, {alias: ()}))



