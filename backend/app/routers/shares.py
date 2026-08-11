"""公开只读分享视图：GET /share/{token}（不鉴权）+ 分享管理一览：GET/DELETE /api/shares（鉴权）。

- GET    /api/shares          全部活跃分享一览（仅本人创建；自动过滤已过期/已归档流程）
- DELETE /api/shares/{flow_id} 撤销指定流程的分享（复用 flows.py 同一套撤销逻辑，幂等 204）
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip
from ..db import get_db
from ..models import Flow, FlowShare, User
from ..share import (
    hash_token,
    is_expired,
    now_utc,
    revoke_flow_share,
    sanitize_for_share,
)
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/share", tags=["share"])
admin_router = APIRouter(prefix="/api/shares", tags=["shares"])


@router.get("/{token}")
def view_shared_flow(token: str, db: Session = Depends(get_db)):
    share = db.query(FlowShare).filter(FlowShare.token_hash == hash_token(token)).first()
    if share is None or is_expired(share.expires_at):
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    flow = db.get(Flow, share.flow_id)
    # H6：软删除的流程分享按 404 处理（与「不存在/已归档」同一语义）
    if flow is None or flow.archived or flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    dsl, warnings = sanitize_for_share(flow.dsl)
    # Run29-D 访问统计：校验全部通过后 +1（404/过期/归档均不计数；创建/编辑不影响计数）
    share.view_count = (share.view_count or 0) + 1
    db.commit()
    return {
        "name": flow.name,
        "description": flow.description,
        "dsl": dsl,
        "current_version": flow.current_version,
        "warnings": warnings,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        "view_count": share.view_count,
    }


def _remaining_days(expires_at: datetime | None) -> int:
    """距过期剩余整天数（向上取整）：36 小时后过期 → 2 天；无过期时间 → -1。"""
    if expires_at is None:
        return -1
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    seconds = (expires_at - now_utc()).total_seconds()
    if seconds <= 0:
        return 0
    return math.ceil(seconds / 86400)


@admin_router.get("")
def list_my_shares(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """全部活跃分享一览：仅本人创建、未过期、流程未归档/未删除；按到期时间升序（最紧迫在前）。"""
    shares = (
        db.query(FlowShare)
        .join(Flow, Flow.id == FlowShare.flow_id)
        .filter(FlowShare.created_by == user.id)
        .filter(Flow.archived.is_(False))
        # H6：软删除流程的分享不出现在一览（分享视图已按 404 处理）
        .filter(Flow.deleted_at.is_(None))
        .order_by(FlowShare.expires_at.asc())
        .all()
    )
    items = []
    for s in shares:
        if is_expired(s.expires_at):
            continue
        items.append({
            "flow_id": s.flow_id,
            "flow_name": s.flow.name,
            "token_prefix": s.token_prefix,
            "expires_at": s.expires_at.isoformat() if s.expires_at else None,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "remaining_days": _remaining_days(s.expires_at),
            "view_count": s.view_count or 0,
        })
    return items


@admin_router.delete("/{flow_id}", status_code=204)
def revoke_share(
    flow_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """撤销指定流程的分享：token 立即失效（幂等，无分享也返回 204）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    revoke_flow_share(db, flow, user, client_ip(request))
