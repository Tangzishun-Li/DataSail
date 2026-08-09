"""运行历史：开放端口调用 / 试运行记录查询（二期「运行监控」第一块）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Flow, FlowRun, User
from .deps import get_current_user

router = APIRouter(prefix="/api/runs", tags=["runs"])


def _row(r: FlowRun) -> dict:
    return {
        "id": r.id,
        "flow_id": r.flow_id,
        "flow_name": r.flow.name if r.flow else None,
        "version": r.version,
        "api_key_id": r.api_key_id,
        "source": r.source,
        "status": r.status,
        "duration_ms": r.duration_ms,
        "error": r.error,
        "row_count": r.row_count,
        "params_keys": r.params_keys or [],
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _visible_runs_q(db: Session, user: User):
    """普通用户只能看自己流程的运行历史；管理员全量。"""
    q = db.query(FlowRun)
    if not user.is_admin:
        q = q.join(Flow, FlowRun.flow_id == Flow.id).filter(Flow.owner_id == user.id)
    return q


@router.get("")
def list_runs(
    flow_id: int | None = Query(default=None, description="只看某个流程"),
    source: str | None = Query(default=None, description="open / debug"),
    status: str | None = Query(default=None, description="ok / error / rate_limited"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = _visible_runs_q(db, user)
    if flow_id is not None:
        q = q.filter(FlowRun.flow_id == flow_id)
    if source:
        q = q.filter(FlowRun.source == source)
    if status:
        q = q.filter(FlowRun.status == status)
    total = q.count()
    items = (
        q.order_by(FlowRun.id.desc()).offset(offset).limit(limit).all()
    )
    return {"items": [_row(r) for r in items], "total": total}


@router.get("/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = db.get(FlowRun, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if not user.is_admin:
        if r.flow_id is None:
            raise HTTPException(status_code=404, detail="运行记录不存在")
        flow = db.get(Flow, r.flow_id)
        if not flow or flow.owner_id != user.id:
            raise HTTPException(status_code=404, detail="运行记录不存在")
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
