"""运行监控统计：按天运行量/成功率/平均耗时、Top 流程、来源分布、限流次数。

一期「运行监控」的聚合层：flow_runs 表已逐条记录每次 open/debug/schedule/webhook/rerun/share
运行，本模块按时间窗口（近 1/7/14/30/90 天，F6 白名单）聚合出监控页所需指标。
日期口径为 Asia/Shanghai 自然日（与定时任务一致），created_at 落库为 UTC。
Run58-E：sources 扩展为每来源 {runs, ok, failed, rate_limited} 状态细分（向后兼容保留 runs）。
Run59-E：新增 /duration-distribution 运行耗时分布直方图（6 档耗时区间，duration_ms 直方图）。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Flow, FlowRun, User
from .deps import get_current_user

router = APIRouter(prefix="/api/stats", tags=["stats"])

SHANGHAI = ZoneInfo("Asia/Shanghai")

# 来源展示顺序（固定，便于前端渲染）
SOURCE_ORDER = ["open", "debug", "schedule", "webhook", "rerun", "share"]

# F6：统计窗口白名单（近 N 天，含今天）；其余值 422
ALLOWED_DAYS = (1, 7, 14, 30, 90)


def _day_bucket(dt: datetime) -> date:
    """created_at（UTC，SQLite 返回 naive）→ Asia/Shanghai 自然日。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SHANGHAI).date()


@router.get("/overview")
def stats_overview(
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """监控页总览：summary + 按天序列 + Top 流程 + 来源分布。

    F6：days 白名单 {1,7,14,30,90}（越界由 Query 校验 422，白名单外在此 422）。
    归属隔离：普通用户只统计自己流程的运行；管理员全量。
    """
    if days not in ALLOWED_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 {'/'.join(map(str, ALLOWED_DAYS))}（收到 {days}）",
        )
    now_utc = datetime.now(timezone.utc)
    today_sh = _day_bucket(now_utc)
    window_start = today_sh - timedelta(days=days - 1)
    # SQLite 列存 naive UTC；取 UTC 口径的宽松下限，避免 tz 比较
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)

    q = (
        db.query(FlowRun, Flow.name)
        .outerjoin(Flow, Flow.id == FlowRun.flow_id)
        .filter(FlowRun.created_at >= start_naive)
    )
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    rows = q.all()

    # 按上海自然日分桶（同时收集 summary / top flows / sources 所需中间态）
    daily: dict[date, dict] = {}
    flow_agg: dict[int, dict] = defaultdict(lambda: {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0, "durations": []})
    # Run58-E：来源×状态二次统计——每来源聚合 {runs, ok, failed, rate_limited}，
    # 供监控页「来源分布」迷你卡渲染状态混色（ok 绿/失败红/限流黄）。
    # running 态计入 runs（与 total 口径一致：不结束不参与成败/限流桶）。
    source_agg: dict[str, dict] = defaultdict(lambda: {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0})
    total = {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0, "durations": []}

    for run, flow_name in rows:
        d = _day_bucket(run.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        src = run.source or "open"
        src_agg = source_agg[src]
        if run.status == "running":
            # L2：运行中——计入 total.runs（监控页空态与「今日运行」依赖 total，
            # 否则运行中的首条记录会让页面误判为「还没有运行记录」而隐藏全部表格），
            # 但不进成功/失败/限流桶、不进平均耗时与按天图表（未终态不参与统计，
            # 完成后再由 record_run 落终态聚合）
            total["runs"] += 1
            src_agg["runs"] += 1
            continue
        b = daily.setdefault(d, {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0, "durations": []})
        b["runs"] += 1
        total["runs"] += 1
        src_agg["runs"] += 1
        dur = run.duration_ms or 0
        if run.status == "ok":
            b["ok"] += 1
            total["ok"] += 1
            src_agg["ok"] += 1
        elif run.status == "rate_limited":
            b["rate_limited"] += 1
            total["rate_limited"] += 1
            src_agg["rate_limited"] += 1
        else:
            b["failures"] += 1
            total["failures"] += 1
            src_agg["failures"] += 1
        b["durations"].append(dur)
        total["durations"].append(dur)

        if run.flow_id is not None:
            fa = flow_agg[run.flow_id]
            fa["runs"] += 1
            fa["durations"].append(dur)
            if run.status == "ok":
                fa["ok"] += 1
            elif run.status == "rate_limited":
                fa["rate_limited"] += 1
            else:
                fa["failures"] += 1
            fa["flow_name"] = flow_name or f"#{run.flow_id}"

    # 按天序列：补齐无数据日期，保证连续
    daily_list = []
    for i in range(days):
        d = window_start + timedelta(days=i)
        b = daily.get(d, {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0, "durations": []})
        daily_list.append(
            {
                "date": d.isoformat(),
                "runs": b["runs"],
                "success": b["ok"],
                "failed": b["failures"],
                "rate_limited": b["rate_limited"],
                "avg_duration_ms": round(mean(b["durations"])) if b["durations"] else 0,
            }
        )

    runs_total = total["runs"]
    top_flows = sorted(
        (
            {
                "flow_id": fid,
                "flow_name": fa["flow_name"],
                "runs": fa["runs"],
                "failures": fa["failures"],
                "success_rate": round(fa["ok"] / fa["runs"], 4) if fa["runs"] else 0,
                "avg_duration_ms": round(mean(fa["durations"])) if fa["durations"] else 0,
            }
            for fid, fa in flow_agg.items()
        ),
        key=lambda x: (x["runs"], x["failures"]),
        reverse=True,
    )[:10]

    return {
        "days": days,
        "window_start": window_start.isoformat(),
        "window_end": today_sh.isoformat(),
        "summary": {
            "runs": runs_total,
            "success": total["ok"],
            "failed": total["failures"],
            "rate_limited": total["rate_limited"],
            "success_rate": round(total["ok"] / runs_total, 4) if runs_total else 0,
            "avg_duration_ms": round(mean(total["durations"])) if total["durations"] else 0,
        },
        "daily": daily_list,
        "top_flows": top_flows,
        "sources": [
            {
                "source": s,
                "runs": source_agg[s]["runs"],
                "ok": source_agg[s]["ok"],
                "failed": source_agg[s]["failures"],
                "rate_limited": source_agg[s]["rate_limited"],
            }
            for s in SOURCE_ORDER
        ],
    }


@router.get("/errors")
def stats_errors(
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    limit: int = Query(default=10, ge=1, le=50, description="返回的错误分组条数上限"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """监控页「失败原因 Top」：按 error 文本分组统计失败运行。

    Run29-B：对 status='error' 的运行按 error 文本精确分组（error 为空/Null 的
    运行不参与聚合），按 count 降序返回 Top（并列按最近时间倒序）。days 白名单、
    归属隔离（普通用户只统计自己流程）与 /overview 一致；分组键为完整 error 文本，
    响应中的 error 截断为 ≤120 字符展示摘要（前端点击时取前 40 字符作关键词，
    是完整文本的前缀，ILIKE 必命中）。
    """
    if days not in ALLOWED_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 {'/'.join(map(str, ALLOWED_DAYS))}（收到 {days}）",
        )
    now_utc = datetime.now(timezone.utc)
    today_sh = _day_bucket(now_utc)
    window_start = today_sh - timedelta(days=days - 1)
    # SQLite 列存 naive UTC；取 UTC 口径的宽松下限，避免 tz 比较
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)

    q = (
        db.query(FlowRun, Flow.name)
        .outerjoin(Flow, Flow.id == FlowRun.flow_id)
        .filter(FlowRun.created_at >= start_naive)
        .filter(FlowRun.status == "error")
        # 空/Null error 无聚合意义（如运行中断未留文案），跳过
        .filter(FlowRun.error.isnot(None), FlowRun.error != "")
    )
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    rows = q.order_by(FlowRun.created_at.desc()).all()

    # 分组键为完整 error 文本；首见即最近（created_at 降序），latest_at 直接取首见时间
    groups: dict[str, dict] = {}
    for run, flow_name in rows:
        d = _day_bucket(run.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        g = groups.get(run.error)
        if g is None:
            g = {
                "error": run.error[:120],  # 截断展示摘要（分组键仍为完整文本）
                "count": 0,
                "latest_at": run.created_at.isoformat() if run.created_at else None,
                "flow_ids": [],
                "flow_names": [],
            }
            groups[run.error] = g
        g["count"] += 1
        if run.flow_id is not None and run.flow_id not in g["flow_ids"]:
            g["flow_ids"].append(run.flow_id)
        name = flow_name or (f"#{run.flow_id}" if run.flow_id else "")
        if name and name not in g["flow_names"] and len(g["flow_names"]) < 3:
            g["flow_names"].append(name)

    # count 降序，并列按最近时间倒序（ISO 串字典序即时间序）
    return sorted(groups.values(), key=lambda g: (g["count"], g["latest_at"] or ""), reverse=True)[:limit]


@router.get("/trend")
def stats_trend(
    days: int = Query(default=7, ge=1, le=90, description="趋势窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """监控页「运行趋势」迷你柱状图数据：按天 [{date, runs, success, failed, avg_ms}]。

    J4：与 /overview 同窗口（ALLOWED_DAYS 白名单）、同归属隔离、同状态口径
    （rate_limited 计入 runs 但不计 success/failed，保证 success_rate = success/runs
    与总览一致）；量小直接按行聚合，复用 _day_bucket 做上海自然日分桶。
    """
    if days not in ALLOWED_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 {'/'.join(map(str, ALLOWED_DAYS))}（收到 {days}）",
        )
    now_utc = datetime.now(timezone.utc)
    today_sh = _day_bucket(now_utc)
    window_start = today_sh - timedelta(days=days - 1)
    # SQLite 列存 naive UTC；取 UTC 口径的宽松下限，避免 tz 比较
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)

    q = (
        db.query(FlowRun)
        .outerjoin(Flow, Flow.id == FlowRun.flow_id)
        .filter(FlowRun.created_at >= start_naive)
    )
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    rows = q.all()

    # 按上海自然日分桶（runs/success/failed/durations），rate_limited 只计入 runs
    daily: dict[date, dict] = {}
    for run in rows:
        d = _day_bucket(run.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        b = daily.setdefault(d, {"runs": 0, "success": 0, "failed": 0, "durations": []})
        b["runs"] += 1
        if run.status == "ok":
            b["success"] += 1
        elif run.status != "rate_limited":
            b["failed"] += 1
        b["durations"].append(run.duration_ms or 0)

    # 补齐无数据日期，保证连续序列
    result = []
    for i in range(days):
        d = window_start + timedelta(days=i)
        b = daily.get(d, {"runs": 0, "success": 0, "failed": 0, "durations": []})
        result.append(
            {
                "date": d.isoformat(),
                "runs": b["runs"],
                "success": b["success"],
                "failed": b["failed"],
                "avg_ms": round(mean(b["durations"])) if b["durations"] else 0,
            }
        )
    return result


@router.get("/node-failures")
def stats_node_failures(
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 1/7/14/30/90，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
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
    if days not in ALLOWED_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 {'/'.join(map(str, ALLOWED_DAYS))}（收到 {days}）",
        )
    now_utc = datetime.now(timezone.utc)
    today_sh = _day_bucket(now_utc)
    window_start = today_sh - timedelta(days=days - 1)
    # SQLite 列存 naive UTC；取 UTC 口径的宽松下限，避免 tz 比较
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)

    q = (
        db.query(FlowRun, Flow)
        .outerjoin(Flow, Flow.id == FlowRun.flow_id)
        .filter(FlowRun.created_at >= start_naive)
        .filter(FlowRun.status == "error")
        # 老记录无 node_outputs（M4 之前）无节点维度信息，跳过
        .filter(FlowRun.node_outputs.isnot(None))
        # Run58-D：按创建时间倒序（同秒按 id 倒序）——聚合本身顺序无关，
        # 但 sample_run_ids 取「最近 3 个失败运行」依赖稳定倒序
        .order_by(FlowRun.created_at.desc(), FlowRun.id.desc())
    )
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    rows = q.all()

    # 每流程节点 id → (label, type) 映射（当前 DSL；与 RunDetailDrawer 同口径）
    dsl_cache: dict[int, dict[str, tuple[str, str]]] = {}

    # 聚合键 = (label, type)；同 label 跨流程合并。先全量收集再出榜，保证
    # 「成功出现在先、失败在后」的运行也能计入 runs_containing（顺序无关）。
    appearances: dict[tuple[str, str], int] = defaultdict(int)  # 节点出现在失败运行中的运行数
    failures: dict[tuple[str, str], int] = defaultdict(int)     # 节点失败的运行数
    flow_ids: dict[tuple[str, str], set] = defaultdict(set)     # 节点失败涉及的流程
    # Run58-D：该 label 失败的最近运行 id（rows 已按 created_at 倒序 → 首见即最近，
    # 前 3 个去重运行即「最近 3 个失败运行」；单次运行经 seen_run 去重只计一次）
    sample_run_ids: dict[tuple[str, str], list[int]] = defaultdict(list)
    for run, flow in rows:
        d = _day_bucket(run.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        no = run.node_outputs
        if not isinstance(no, dict) or not no:
            continue  # 空 dict / 非 dict（脏数据）跳过
        fid = run.flow_id
        if fid is not None and fid not in dsl_cache:
            meta: dict[str, tuple[str, str]] = {}
            for n in ((flow.dsl or {}).get("nodes") or []) if flow is not None else []:
                if isinstance(n, dict) and n.get("id"):
                    meta[n["id"]] = (str(n.get("label") or n["id"]), str(n.get("type") or ""))
            dsl_cache[fid] = meta
        meta = dsl_cache.get(fid, {}) if fid is not None else {}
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
):
    """监控页「运行耗时分布」直方图数据：{buckets: [{range, count, pct}, ...]}。

    Run59-E：与 /trend 同窗口（ALLOWED_DAYS 白名单）、同归属隔离。duration_ms 从
    flow_runs.duration_ms 取值，NULL/0 跳过（试运行可能无完整计时）；running 态
    （无终态耗时）不参与。分桶为左闭右开 [min_ms, max_ms)，最后一档 30m+ 无上限。
    空窗口/全跳过时返回六档 count=0 pct=0（补零连续，前端可直接渲染空态）。
    """
    if days not in ALLOWED_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 {'/'.join(map(str, ALLOWED_DAYS))}（收到 {days}）",
        )
    now_utc = datetime.now(timezone.utc)
    today_sh = _day_bucket(now_utc)
    window_start = today_sh - timedelta(days=days - 1)
    # SQLite 列存 naive UTC；取 UTC 口径的宽松下限，避免 tz 比较
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)

    q = (
        db.query(FlowRun)
        .outerjoin(Flow, Flow.id == FlowRun.flow_id)
        .filter(FlowRun.created_at >= start_naive)
        # NULL/0 跳过（试运行可能无完整计时）；只有有耗时的运行才进直方图
        .filter(FlowRun.duration_ms.isnot(None), FlowRun.duration_ms > 0)
    )
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    rows = q.all()

    counts = [0] * len(DURATION_BUCKETS)
    for run in rows:
        d = _day_bucket(run.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        ms = run.duration_ms or 0
        for i, b in enumerate(DURATION_BUCKETS):
            if b["min_ms"] <= ms < (b["max_ms"] if b["max_ms"] is not None else float("inf")):
                counts[i] += 1
                break

    total = sum(counts)
    buckets = [
        {
            "range": b["range"],
            "count": counts[i],
            "pct": round(counts[i] / total, 4) if total else 0.0,
        }
        for i, b in enumerate(DURATION_BUCKETS)
    ]
    return {"days": days, "window_start": window_start.isoformat(), "window_end": today_sh.isoformat(), "total": total, "buckets": buckets}

