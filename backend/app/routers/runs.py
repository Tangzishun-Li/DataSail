"""运行历史：开放端口调用 / 试运行记录查询（二期「运行监控」第一块）+ 两次运行结果对比（D2）。

W5：列表接口增加 flow_name（导出 CSV 需要流程名）与 days 窗口参数
（近 N 天，Asia/Shanghai 自然日含今天，与 /api/stats/overview 口径一致）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Flow, FlowRun, User
from ..runlog import compare_snapshots
from .deps import get_current_user

router = APIRouter(prefix="/api/runs", tags=["runs"])

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _row(r: FlowRun, flow_name: str | None = None) -> dict:
    return {
        "id": r.id,
        "flow_id": r.flow_id,
        "flow_name": flow_name if flow_name is not None else (r.flow.name if r.flow else None),
        "version": r.version,
        "api_key_id": r.api_key_id,
        "source": r.source,
        "status": r.status,
        "duration_ms": r.duration_ms,
        "error": r.error,
        "row_count": r.row_count,
        "params_keys": r.params_keys or [],
        "has_snapshot": r.result_snapshot is not None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _window_start_naive(days: int) -> datetime:
    """近 N 天（含今天）窗口的 UTC naive 起点，与 stats 的 Asia/Shanghai 自然日口径一致。"""
    today_sh = datetime.now(SHANGHAI).date()
    start = today_sh - timedelta(days=days - 1)
    return (
        datetime(start.year, start.month, start.day, tzinfo=SHANGHAI)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )


def _get_visible_run(db: Session, user: User, run_id: int) -> FlowRun:
    r = db.get(FlowRun, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if not user.is_admin:
        if r.flow_id is None:
            raise HTTPException(status_code=404, detail="运行记录不存在")
        flow = db.get(Flow, r.flow_id)
        if not flow or flow.owner_id != user.id:
            raise HTTPException(status_code=404, detail="运行记录不存在")
    return r


@router.get("")
def list_runs(
    flow_id: int | None = Query(default=None, description="只看某个流程"),
    source: str | None = Query(default=None, description="open / debug / schedule / webhook"),
    status: str | None = Query(default=None, description="ok / error / rate_limited"),
    days: int | None = Query(
        default=None, ge=1, le=90, description="近 N 天窗口（Asia/Shanghai 自然日含今天，与监控页一致）"
    ),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # 与 stats 一致：join 一次取出流程名，避免逐行懒加载（N+1）
    q = db.query(FlowRun, Flow.name).outerjoin(Flow, Flow.id == FlowRun.flow_id)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    if flow_id is not None:
        q = q.filter(FlowRun.flow_id == flow_id)
    if source:
        q = q.filter(FlowRun.source == source)
    if status:
        q = q.filter(FlowRun.status == status)
    if days is not None:
        q = q.filter(FlowRun.created_at >= _window_start_naive(days))
    total = q.count()
    items = q.order_by(FlowRun.id.desc()).offset(offset).limit(limit).all()
    return {"items": [_row(r, name) for r, name in items], "total": total}


@router.get("/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = _get_visible_run(db, user, run_id)
    row = _row(r)
    row["node_outputs"] = r.node_outputs
    # Run 13 运行详情页：完整入参 + 节点耗时瀑布 + 输出记录
    row["params"] = r.params
    row["node_durations"] = r.node_durations
    row["output"] = r.output if hasattr(r, "output") else None
    # S2 运行详情快照：脱敏入参 / 输出预览（历史数据无快照字段 → null + has_detail=false）
    row["started_at"] = row["created_at"]
    row["request_params_masked"] = r.request_params_masked
    row["output_preview"] = r.output_preview
    row["has_detail"] = r.request_params_masked is not None or r.output_preview is not None
    return row


@router.get("/{run_id}/diff")
def diff_run(
    run_id: int,
    against: int = Query(description="对比对象：上一次运行 id"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """两次运行结果对比：行数差异 + 差异行（新增绿 / 删除红 / 修改黄）。

    对比上限 1 万行（快照完整时按主键或全字段配对）；超出或快照缺失仅给汇总。
    """
    cur = _get_visible_run(db, user, run_id)
    prev = _get_visible_run(db, user, against)
    if cur.flow_id != prev.flow_id:
        raise HTTPException(status_code=422, detail="只能对比同一流程的两次运行记录")
    if cur.flow_id is None or prev.flow_id is None:
        raise HTTPException(status_code=422, detail="运行记录未关联流程，无法对比")
    result = compare_snapshots(prev.result_snapshot, cur.result_snapshot)
    result["run_id"] = cur.id
    result["against_id"] = prev.id
    return result
