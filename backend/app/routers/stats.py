"""运行监控统计：按天运行量/成功率/平均耗时、Top 流程、来源分布、限流次数。

一期「运行监控」的聚合层：flow_runs 表已逐条记录每次 open/debug/schedule 运行，
本模块按时间窗口（近 1/7/14/30/90 天，F6 白名单）聚合出监控页所需指标。
日期口径为 Asia/Shanghai 自然日（与定时任务一致），created_at 落库为 UTC。
"""
from __future__ import annotations

from collections import Counter, defaultdict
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
SOURCE_ORDER = ["open", "debug", "schedule"]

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
    sources: Counter[str] = Counter()
    total = {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0, "durations": []}

    for run, flow_name in rows:
        d = _day_bucket(run.created_at)
        if d < window_start or d > today_sh:
            continue  # 窗口边界外的（含未来脏数据）不计入
        if run.status == "running":
            # L2：运行中——计入 total.runs（监控页空态与「今日运行」依赖 total，
            # 否则运行中的首条记录会让页面误判为「还没有运行记录」而隐藏全部表格），
            # 但不进成功/失败/限流桶、不进平均耗时与按天图表（未终态不参与统计，
            # 完成后再由 record_run 落终态聚合）
            total["runs"] += 1
            sources[run.source or "open"] += 1
            continue
        b = daily.setdefault(d, {"runs": 0, "ok": 0, "failures": 0, "rate_limited": 0, "durations": []})
        b["runs"] += 1
        total["runs"] += 1
        sources[run.source or "open"] += 1
        dur = run.duration_ms or 0
        if run.status == "ok":
            b["ok"] += 1
            total["ok"] += 1
        elif run.status == "rate_limited":
            b["rate_limited"] += 1
            total["rate_limited"] += 1
        else:
            b["failures"] += 1
            total["failures"] += 1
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
            {"source": s, "runs": sources.get(s, 0)}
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
