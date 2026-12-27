"""运行监控统计：按天运行量/成功率/平均耗时、Top 流程、来源分布、限流次数。

一期「运行监控」的聚合层：flow_runs 表已逐条记录每次 open/debug/schedule/webhook/rerun/share
运行，本模块按时间窗口（近 1/7/14/30/90 天，F6 白名单）聚合出监控页所需指标。
日期口径为 Asia/Shanghai 自然日（与定时任务一致），created_at 落库为 UTC。
Run58-E：sources 扩展为每来源 {runs, ok, failed, rate_limited} 状态细分（向后兼容保留 runs）。
Run59-E：新增 /duration-distribution 运行耗时分布直方图（6 档耗时区间，duration_ms 直方图）。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Flow, FlowRun, User
from ..services.run_queries import SHANGHAI, midnight_utc, node_metadata, run_window, visible_runs
from .deps import get_current_user

router = APIRouter(prefix="/api/stats", tags=["stats"])

# 来源展示顺序（固定，便于前端渲染）
SOURCE_ORDER = ["open", "debug", "schedule", "webhook", "rerun", "share"]

# F6：统计窗口白名单（近 N 天，含今天）；其余值 422
ALLOWED_DAYS = (1, 7, 14, 30, 90)


def _day_bucket(dt: datetime) -> date:
    """created_at（UTC，SQLite 返回 naive）→ Asia/Shanghai 自然日。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SHANGHAI).date()


def _window(db: Session, user: User, days: int, start_date: str | None = None, end_date: str | None = None):
    return run_window(visible_runs(db, user), days, start_date, end_date, allowed_days=ALLOWED_DAYS)


def _day_groups(db: Session, query, window_start: date, days: int, *, by_flow: bool = False):
    """按日与状态分组，只传计数和总毫秒。总览同时按来源和流程分组。"""
    if db.get_bind().dialect.name == "postgresql":
        day = func.date(func.timezone("Asia/Shanghai", func.timezone("UTC", FlowRun.created_at)))
    elif any(
        datetime.combine(window_start + timedelta(days=i), time.min, SHANGHAI).utcoffset() != timedelta(hours=8)
        for i in range(days + 1)
    ):
        # SQLite 没有时区数据库，涉及夏令时的历史区间逐日取真实 UTC 边界。
        day = case(*(
            (FlowRun.created_at < midnight_utc(window_start + timedelta(days=i + 1)),
             (window_start + timedelta(days=i)).isoformat())
            for i in range(days)
        ))
    else:
        # SQLite 日期函数会将微秒舍入到毫秒，先截到整秒，避免午夜前的记录进位到次日。
        day = func.date(func.substr(FlowRun.created_at, 1, 19), "+8 hours")
    dimensions = [FlowRun.status]
    extra = []
    if by_flow:
        dimensions.extend([FlowRun.flow_id, FlowRun.source])
        extra.append(func.max(Flow.name).label("flow_name"))
    rows = (
        query.with_entities(
            day.label("run_day"), *dimensions, *extra,
            func.count(FlowRun.id).label("runs"),
            func.sum(FlowRun.duration_ms).label("duration_sum"),
        )
        .group_by("run_day", *dimensions)
        .yield_per(256)
    )
    for row in rows:
        day_value = date.fromisoformat(row.run_day) if isinstance(row.run_day, str) else row.run_day
        yield day_value, row


@dataclass(slots=True)
class _Totals:
    runs: int = 0
    success: int = 0
    failed: int = 0
    cancelled: int = 0
    rate_limited: int = 0
    duration_sum: int = 0
    duration_count: int = 0

    def add(self, row) -> None:
        self.runs += row.runs
        if row.status == "running":
            return
        if row.status == "ok":
            self.success += row.runs
        elif row.status == "rate_limited":
            self.rate_limited += row.runs
        else:
            self.failed += row.runs
            if row.status == "cancelled":
                self.cancelled += row.runs
        self.duration_sum += row.duration_sum or 0
        self.duration_count += row.runs

    @property
    def avg_ms(self) -> int:
        # 只在合计后舍入一次，避免对每日均值再取平均。旧记录的空耗时仍按零处理。
        return round(self.duration_sum / self.duration_count) if self.duration_count else 0

    @property
    def success_rate(self) -> float:
        return round(self.success / self.runs, 4) if self.runs else 0


@router.get("/overview")
def stats_overview(
    days: int = Query(default=7, description="预设 1/7/14/30/90 天，含今天。成对指定起止日期时忽略。"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = None,
    end_date: str | None = None,
):
    """监控页总览。自定义起止日为上海日期 YYYY-MM-DD，含首尾最多 90 天。"""
    window_start, window_end, query = _window(db, user, days, start_date, end_date)
    days = (window_end - window_start).days + 1
    total = _Totals()
    daily = defaultdict(_Totals)
    flows = defaultdict(_Totals)
    flow_names = {}
    sources = defaultdict(_Totals)
    for day, row in _day_groups(db, query, window_start, days, by_flow=True):
        total.add(row)
        sources[row.source or "open"].add(row)
        # 保留原口径，进行中的运行只计入总量和来源，暂不进入日图、流程排名和耗时。
        if row.status == "running":
            continue
        daily[day].add(row)
        if row.flow_id is not None:
            flows[row.flow_id].add(row)
            flow_names[row.flow_id] = row.flow_name or f"#{row.flow_id}"

    daily_list = []
    for i in range(days):
        day = window_start + timedelta(days=i)
        bucket = daily[day]
        daily_list.append({
            "date": day.isoformat(),
            "runs": bucket.runs,
            "success": bucket.success,
            "failed": bucket.failed,
            "cancelled": bucket.cancelled,
            "rate_limited": bucket.rate_limited,
            "avg_duration_ms": bucket.avg_ms,
        })
    top = sorted(flows.items(), key=lambda pair: (pair[1].runs, pair[1].failed), reverse=True)[:10]
    return {
        "days": days,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "summary": {
            "runs": total.runs,
            "success": total.success,
            "failed": total.failed,
            # 保留旧版 failed 的口径，另给出可直接对应筛选项的状态数。
            "cancelled": total.cancelled,
            "running": total.runs - total.duration_count,
            "rate_limited": total.rate_limited,
            "success_rate": total.success_rate,
            "avg_duration_ms": total.avg_ms,
        },
        "daily": daily_list,
        "top_flows": [
            {
                "flow_id": fid,
                "flow_name": flow_names[fid],
                "runs": bucket.runs,
                "failures": bucket.failed,
                "success": bucket.success,
                "cancelled": bucket.cancelled,
                "rate_limited": bucket.rate_limited,
                "success_rate": bucket.success_rate,
                "avg_duration_ms": bucket.avg_ms,
            }
            for fid, bucket in top
        ],
        "sources": [
            {
                "source": source,
                "runs": sources[source].runs,
                "ok": sources[source].success,
                "failed": sources[source].failed,
                "cancelled": sources[source].cancelled,
                "running": sources[source].runs - sources[source].duration_count,
                "rate_limited": sources[source].rate_limited,
            }
            for source in SOURCE_ORDER
        ],
    }


@router.get("/errors")
def stats_errors(
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    limit: int = Query(default=10, ge=1, le=50, description="返回的错误分组条数上限"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = None,
    end_date: str | None = None,
):
    """监控页「失败原因 Top」：按 error 文本分组统计失败运行。

    Run29-B：对 status='error' 的运行按 error 文本精确分组（error 为空/Null 的
    运行不参与聚合），按 count 降序返回 Top（并列按最近时间倒序）。days 白名单、
    归属隔离（普通用户只统计自己流程）与 /overview 一致；分组键为完整 error 文本，
    响应中的 error 截断为 ≤120 字符展示摘要（前端点击时取前 40 字符作关键词，
    是完整文本的前缀，ILIKE 必命中）。
    """
    _, _, query = _window(db, user, days, start_date, end_date)
    failures = query.filter(FlowRun.status == "error", FlowRun.error.isnot(None), FlowRun.error != "")
    count = func.count(FlowRun.id)
    latest = func.max(FlowRun.created_at)
    # 先按完整错误文本取 Top，再仅为入榜错误收集相关流程。两层都沿用同一可见范围。
    top = (
        failures.with_entities(
            FlowRun.error.label("message"), count.label("hits"), latest.label("latest_at"),
        )
        .group_by(FlowRun.error)
        .order_by(count.desc(), latest.desc(), FlowRun.error)
        .limit(limit)
        .subquery()
    )
    rows = (
        failures.join(top, top.c.message == FlowRun.error)
        .with_entities(top.c.message, top.c.hits, top.c.latest_at, FlowRun.flow_id, func.max(Flow.name))
        .group_by(top.c.message, top.c.hits, top.c.latest_at, FlowRun.flow_id)
        .order_by(top.c.hits.desc(), top.c.latest_at.desc(), top.c.message, latest.desc())
        .yield_per(128)
    )
    groups = {}
    for message, hits, latest_at, flow_id, flow_name in rows:
        if message not in groups:
            groups[message] = {
                "error": message[:120],
                "count": hits,
                "latest_at": latest_at.isoformat() if latest_at else None,
                "flow_ids": [],
                "flow_names": [],
            }
        group = groups[message]
        if flow_id is not None:
            group["flow_ids"].append(flow_id)
        name = flow_name or (f"#{flow_id}" if flow_id else "")
        if name and name not in group["flow_names"] and len(group["flow_names"]) < 3:
            group["flow_names"].append(name)
    return list(groups.values())


@router.get("/trend")
def stats_trend(
    days: int = Query(default=7, ge=1, le=90, description="趋势窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = None,
    end_date: str | None = None,
):
    """监控页「运行趋势」迷你柱状图数据：按天 [{date, runs, success, failed, avg_ms}]。

    与总览日图一致，仅统计已结束的运行。限流计入运行量，单独展示。
    """
    window_start, window_end, query = _window(db, user, days, start_date, end_date)
    days = (window_end - window_start).days + 1
    daily = defaultdict(_Totals)
    for day, row in _day_groups(db, query, window_start, days):
        # 前端用 runs - success - failed 表示限流，运行中不能被算作失败或限流。
        if row.status != "running":
            daily[day].add(row)
    result = []
    for i in range(days):
        day = window_start + timedelta(days=i)
        bucket = daily[day]
        result.append({
            "date": day.isoformat(),
            "runs": bucket.runs,
            "success": bucket.success,
            "failed": bucket.failed,
            "cancelled": bucket.cancelled,
            "avg_ms": bucket.avg_ms,
        })
    return result


@router.get("/node-failures")
def stats_node_failures(
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = None,
    end_date: str | None = None,
):
    """监控页「节点失败分布」Top：跨运行聚合失败节点（node_outputs，M4 摘要）。

    Run57-B：node_outputs 已随每条运行落库（node_id → {status, error, ...}，
    失败节点必有条目）但此前只被单次运行详情消费；本端点扫描窗口内
    status='error' 运行的 node_outputs，按节点 label（取流程当前 DSL；
    节点已删除/改名则退回 node_id）聚合：
      failures        该 label 失败的运行数（单次运行去重计 1，同 label 跨流程合并）
      runs_containing 该 label 出现在失败运行 node_outputs 中的运行数（含成功节点）
      failure_rate    failures / runs_containing（0~1，失败运行中「背锅」比例）
      flow_count      该 label 失败涉及的流程数（同 label 跨流程合并计数）
    按 failures 降序返回 Top 10（并列按 failure_rate 降序）。口径与 /trend 一致：
    ALLOWED_DAYS 白名单、上海自然日窗口、归属隔离。node_outputs 缺失/NULL 的
    运行跳过（老记录容错）；条目缺 status 视为未失败；__records_dropped__ 等
    顶层标记键不参与统计。

    Run58-D：每条聚合新增 sample_run_ids = 该 label 失败的最多 3 条运行 id
    （created_at 倒序取最近，参 Run28/31 的「最 近 N」口径）——前端「查看失败
    运行」钻取用，与 list_runs node_label 过滤（runs.py）共享同一 label 解析
    路径（流程当前 DSL；节点已删除/改名则退回 node_id）。
    """
    _, _, query = _window(db, user, days, start_date, end_date)
    failures_query = query.filter(FlowRun.status == "error", FlowRun.node_outputs.isnot(None))
    dsl_cache = node_metadata(db, failures_query)
    rows = (
        failures_query.with_entities(FlowRun.id, FlowRun.flow_id, FlowRun.node_outputs)
        .order_by(FlowRun.created_at.desc(), FlowRun.id.desc())
        .yield_per(8)
    )

    # 聚合键 = (label, type)；同 label 跨流程合并。先全量收集再出榜，保证
    # 「成功出现在先、失败在后」的运行也能计入 runs_containing（顺序无关）。
    appearances: dict[tuple[str, str], int] = defaultdict(int)  # 节点出现在失败运行中的运行数
    failures: dict[tuple[str, str], int] = defaultdict(int)     # 节点失败的运行数
    flow_ids: dict[tuple[str, str], set] = defaultdict(set)     # 节点失败涉及的流程
    # Run58-D：该 label 失败的最近运行 id（rows 已按 created_at 倒序 → 首见即最近，
    # 前 3 个去重运行即「最近 3 个失败运行」；单次运行经 seen_run 去重只计一次）
    sample_run_ids: dict[tuple[str, str], list[int]] = defaultdict(list)
    for run in rows:
        no = run.node_outputs
        if not isinstance(no, dict) or not no:
            continue
        fid = run.flow_id
        meta = dsl_cache.get(fid, {})
        seen_run: set[tuple[str, str]] = set()
        for nid, entry in no.items():
            if nid.startswith("__") or not isinstance(entry, dict):
                continue  # 顶层标记键（__records_dropped__）/ 非 dict 条目跳过
            key = meta.get(nid, (nid, ""))
            if key in seen_run:
                continue  # 单次运行去重（同 label 多节点只计 1 运行）
            seen_run.add(key)
            appearances[key] += 1
            if entry.get("status") == "error":
                failures[key] += 1
                flow_ids[key].add(fid)
                # Run58-D：rows 倒序 → 每条失败的运行按最近先后收集，截断最近 3 个
                if len(sample_run_ids[key]) < 3:
                    sample_run_ids[key].append(run.id)

    # 只出失败过的节点；failures 降序，并列按 failure_rate 降序；截断 Top 10
    return sorted(
        (
            {
                "label": key[0],
                "type": key[1],
                "failures": failures[key],
                "runs_containing": appearances[key],
                "failure_rate": round(failures[key] / appearances[key], 4) if appearances[key] else 0,
                "flow_count": len(flow_ids[key]),
                # Run58-D：该 label 失败的最多 3 条运行 id（时间倒序）——前端
                # 钻取「查看失败运行」预置 node_label 过滤，与 sample 口径一致
                "sample_run_ids": sample_run_ids[key],
            }
            for key in failures
        ),
        key=lambda x: (x["failures"], x["failure_rate"]),
        reverse=True,
    )[:10]


# Run59-E：运行耗时分布直方图 —— 6 档耗时区间（固定顺序，前端按序渲染）
DURATION_BUCKETS = [
    {"range": "0-1s", "min_ms": 0, "max_ms": 1000},
    {"range": "1-5s", "min_ms": 1000, "max_ms": 5000},
    {"range": "5-30s", "min_ms": 5000, "max_ms": 30000},
    {"range": "30s-5m", "min_ms": 30000, "max_ms": 300000},
    {"range": "5m-30m", "min_ms": 300000, "max_ms": 1800000},
    {"range": "30m+", "min_ms": 1800000, "max_ms": None},  # ≥30 分钟
]


@router.get("/duration-distribution")
def stats_duration_distribution(
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = None,
    end_date: str | None = None,
):
    """监控页「运行耗时分布」直方图数据：{buckets: [{range, count, pct}, ...]}。

    Run59-E：与 /trend 同窗口（ALLOWED_DAYS 白名单）、同归属隔离。duration_ms 从
    flow_runs.duration_ms 取值，NULL/0 跳过（试运行可能无完整计时）；running 态
    （无终态耗时）不参与。分桶为左闭右开 [min_ms, max_ms)，最后一档 30m+ 无上限。
    空窗口/全跳过时返回六档 count=0 pct=0（补零连续，前端可直接渲染空态）。
    """
    window_start, window_end, query = _window(db, user, days, start_date, end_date)
    days = (window_end - window_start).days + 1
    bucket = case(
        *((FlowRun.duration_ms < b["max_ms"], i) for i, b in enumerate(DURATION_BUCKETS) if b["max_ms"] is not None),
        else_=len(DURATION_BUCKETS) - 1,
    ).label("bucket_id")
    rows = (
        query.with_entities(bucket, func.count(FlowRun.id))
        .filter(FlowRun.duration_ms > 0, FlowRun.status != "running")
        .group_by("bucket_id")
    )
    counts = [0] * len(DURATION_BUCKETS)
    for index, count in rows:
        counts[index] = count

    total = sum(counts)
    buckets = [
        {
            "range": b["range"],
            "count": counts[i],
            "pct": round(counts[i] / total, 4) if total else 0.0,
        }
        for i, b in enumerate(DURATION_BUCKETS)
    ]
    return {"days": days, "window_start": window_start.isoformat(), "window_end": window_end.isoformat(), "total": total, "buckets": buckets}

