"""chart 节点执行器（B2 图表可视化）：按 X 轴分组 + 系列字段聚合。

聚合发生在引擎侧，输出 {schema, records, chart}：chart 结构可直接交给前端
ECharts 渲染（pie 图只用第一个系列）。
"""
from __future__ import annotations

from typing import Any

from ..dsl import ChartConfig, ColumnSchema, DataFrame


def _as_number(v: Any) -> float | int | None:
    """尽力转数值；转不了返回 None（不参与数值聚合）。"""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        try:
            return int(s)
        except ValueError:
            try:
                return float(s)
            except ValueError:
                return None
    return None


def _aggregate_values(func: str, values: list[Any]) -> Any:
    """对一组值做聚合。count 统计非空个数；sum/avg/min/max 只对数值有效。"""
    if func == "count":
        return len([v for v in values if v is not None])
    nums = [_as_number(v) for v in values]
    nums = [n for n in nums if n is not None]
    if not nums:
        return None
    if func == "sum":
        return sum(nums)
    if func == "avg":
        return round(sum(nums) / len(nums), 6)
    if func == "min":
        return min(nums)
    if func == "max":
        return max(nums)
    if func == "median":
        return _median(nums)
    raise ValueError(f"未知聚合方式: {func}")


def _median(nums: list[float | int]) -> float | int:
    """排序取中位：奇数取中间，偶数取两中间值均值（保留 6 位）。"""
    s = sorted(nums)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return round((s[mid - 1] + s[mid]) / 2, 6)


def _chart_group_key(v: Any) -> Any:
    """分组 key：保证可哈希（list/dict 转 JSON 字符串）。"""
    if isinstance(v, (list, dict)):
        import json

        return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)
    return v


def execute_chart(cfg: ChartConfig, df: DataFrame) -> dict[str, Any]:
    """图表节点：按 x_field 分组，对每个系列字段做聚合。

    返回 {schema, records, chart:{type, x, x_values, series[]}}：
      - schema / records：聚合后的数据帧（chart 节点自身的输出帧）
      - chart：可直接交给前端渲染的配置 JSON
    （pie 图只用第一个系列；聚合发生在引擎侧，前端不做任何计算。）
    """
    if not cfg.x_field:
        raise ValueError("图表节点未配置 X 轴（分组）字段")
    if not cfg.series:
        raise ValueError("图表节点未配置系列字段（至少一个数值字段）")

    agg = cfg.aggregate or "sum"
    buckets: dict[Any, dict[str, Any]] = {}
    order: list[Any] = []
    for rec in df.records:
        key = _chart_group_key(rec.get(cfg.x_field))
        if key not in buckets:
            buckets[key] = {"_x": rec.get(cfg.x_field), "values": {}}
            order.append(key)
        b = buckets[key]
        # 初始化本组所有系列字段（同一字段只建一次）
        for s in cfg.series:
            if s.field not in b["values"]:
                b["values"][s.field] = []
        # 逐字段收集本行值（同一字段被多个系列引用时只收集一次，避免重复计数）
        for field in list(b["values"].keys()):
            v = rec.get(field)
            if v is not None:
                b["values"][field].append(v)

    records: list[dict[str, Any]] = []
    for key in order:
        b = buckets[key]
        row: dict[str, Any] = {cfg.x_field: b["_x"]}
        for s in cfg.series:
            row[s.as_ or s.field] = _aggregate_values(agg, b["values"][s.field])
        records.append(row)

    series_out: list[dict[str, Any]] = []
    for s in cfg.series:
        col = s.as_ or s.field
        series_out.append(
            {
                "field": col,
                "label": s.label or col,
                "values": [_aggregate_values(agg, buckets[k]["values"][s.field]) for k in order],
            }
        )

    schema = [ColumnSchema(name=cfg.x_field, type="string")]
    for s in cfg.series:
        schema.append(ColumnSchema(name=s.as_ or s.field, type="float"))
    return {
        "schema": [c.model_dump() for c in schema],
        "records": records,
        "chart": {
            "type": cfg.chart_type,
            "x": cfg.x_field,
            "x_values": [buckets[k]["_x"] for k in order],
            "series": series_out,
        },
    }
