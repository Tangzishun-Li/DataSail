"""监控统计和运行历史共用的可见范围、节点信息。"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import JSON, case, func, select, type_coerce
from sqlalchemy.orm import Query, Session

from ..models import Flow, FlowRun, User

SHANGHAI = ZoneInfo("Asia/Shanghai")


def midnight_utc(day: date) -> datetime:
    """上海当天零时对应的 UTC 无时区时间，与运行表的 created_at 一致。"""
    local = datetime(day.year, day.month, day.day, tzinfo=SHANGHAI)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def run_window(
    query: Query,
    days: int | None,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    allowed_days: tuple[int, ...] | None = None,
) -> tuple[date, date, Query]:
    """自定义起止日优先于预设窗口。含首尾自然日，SQL 采用 UTC 半开区间。"""
    if start_date is not None or end_date is not None:
        if start_date is None or end_date is None:
            raise HTTPException(status_code=422, detail="start_date 和 end_date 必须同时提供")
        try:
            start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
            # fromisoformat 同时接受紧凑日期和 ISO 周日期。接口只接受 YYYY-MM-DD。
            if start.isoformat() != start_date or end.isoformat() != end_date:
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=422, detail="起止日期须为有效的 YYYY-MM-DD 日期") from None
        if end < start:
            raise HTTPException(status_code=422, detail="结束日期不能早于开始日期")
        if (end - start).days >= 90:
            raise HTTPException(status_code=422, detail="日期范围含首尾最多 90 天")
    else:
        if allowed_days is not None and days not in allowed_days:
            raise HTTPException(
                status_code=422,
                detail=f"days 仅支持 {'/'.join(map(str, allowed_days))}（收到 {days}）",
            )
        if days is None or not 1 <= days <= 90:
            raise HTTPException(status_code=422, detail="days 须为 1 到 90 之间的整数")
        end = datetime.now(SHANGHAI).date()
        start = end - timedelta(days=days - 1)
    try:
        lower = midnight_utc(start)
        upper = midnight_utc(end + timedelta(days=1))
    except OverflowError:
        raise HTTPException(status_code=422, detail="日期超出可用时间范围") from None
    # 不对索引列套用日期函数，以便按原始时间范围检索。
    return start, end, query.filter(FlowRun.created_at >= lower, FlowRun.created_at < upper)


def visible_runs(db: Session, user: User) -> Query:
    """保留原有运行可见性。管理员还可见未关联流程的历史记录。"""
    query = db.query(FlowRun).select_from(FlowRun).outerjoin(Flow, Flow.id == FlowRun.flow_id)
    if not user.is_admin:
        query = query.filter(Flow.owner_id == user.id)
    return query


def node_metadata(db: Session, runs: Query) -> dict[int, dict[str, tuple[str, str]]]:
    """只读当前筛选范围内的流程，每份 DSL 解析一次，仅保留节点名称与类型。"""
    ids = (
        runs.with_entities(FlowRun.flow_id)
        .order_by(None)
        .filter(FlowRun.flow_id.isnot(None))
        .distinct()
    )
    flows = db.query(Flow.id, Flow.dsl).filter(Flow.id.in_(ids.statement))
    metadata = {}
    for flow_id, dsl in flows.yield_per(32):
        nodes = dsl.get("nodes") if isinstance(dsl, dict) else None
        if not isinstance(nodes, list):
            continue
        metadata[flow_id] = {
            str(n["id"]): (str(n.get("label") or n["id"]), str(n.get("type") or ""))
            for n in nodes if isinstance(n, dict) and n.get("id")
        }
    return metadata


def node_failure_flags(
    db: Session, runs: Query, *, errors_only: bool = False,
) -> Iterator[tuple[int, int | None, dict[str, int]]]:
    """按原查询顺序返回 (运行编号, 流程编号, {节点编号: 是否失败})。

    每次运行只返回一行。试运行的 records、字段和错误定位可能很大，留在库内。
    旧摘要缺少 status 仍算出现过，非对象和 __records_dropped__ 等标记跳过。
    """
    outputs = FlowRun.node_outputs
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        # 一条旧的残缺摘要不应让整段历史无法查看。
        safe_outputs = case((func.json_valid(outputs) == 1, outputs), else_="{}")
        nodes = func.json_each(safe_outputs).table_valued("key", "type", "value")
        # 数组下标是整数，顶层标量的 key 是 NULL，仅对象成员的 key 是文本。
        valid = (func.typeof(nodes.c.key) == "text") & (nodes.c.type == "object")
        node = case((nodes.c.type == "object", nodes.c.value), else_="{}")
        failed = func.json_extract(node, "$.status") == "error"
        aggregate = func.json_group_object
    elif dialect == "postgresql":
        obj = case((func.json_typeof(outputs) == "object", outputs), else_=func.json_build_object())
        nodes = func.json_each(obj).table_valued("key", "value")
        valid = func.json_typeof(nodes.c.value) == "object"
        failed = func.json_extract_path_text(nodes.c.value, "status") == "error"
        aggregate = func.json_object_agg
    else:
        # 其他方言沿用逐批读取，保留旧记录的处理口径。
        for run_id, flow_id, data in runs.with_entities(FlowRun.id, FlowRun.flow_id, outputs).yield_per(8):
            if isinstance(data, dict):
                flags = {
                    key: int(entry.get("status") == "error")
                    for key, entry in data.items()
                    if not key.startswith("__") and isinstance(entry, dict)
                    and (not errors_only or entry.get("status") == "error")
                }
                if flags:
                    yield run_id, flow_id, flags
        return

    value = 1 if errors_only else case((failed, 1), else_=0)
    compact = (
        select(aggregate(nodes.c.key, value))
        .select_from(nodes)
        .where(valid, func.substr(nodes.c.key, 1, 2) != "__")
        .correlate(FlowRun)
    )
    if errors_only:
        compact = compact.where(failed)
    flags_column = type_coerce(compact.scalar_subquery(), JSON)
    for run_id, flow_id, flags in runs.with_entities(FlowRun.id, FlowRun.flow_id, flags_column).yield_per(64):
        if flags:
            yield run_id, flow_id, flags
