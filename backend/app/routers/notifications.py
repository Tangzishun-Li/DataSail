"""站内通知（F7）：列表 / 未读数 / 标记已读。仅本人可见（管理员也不例外）。

通知只由系统事件写入（notify.py），无对外创建接口；越权防护：
- 列表/未读数按 user_id 过滤当前用户；
- 标记已读时校验归属，他人通知一律 404（不泄露存在性）。
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Notification, User
from .deps import get_current_user

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

# Run24-B：通知类型白名单（列表 kind 筛选 / 未读数按类型计数共用；与前端 KIND_META 对齐）
VALID_KINDS = {"schedule_failed", "key_expiring", "run_failed"}


def _check_kind(kind: str | None) -> None:
    if kind is not None and kind not in VALID_KINDS:
        raise HTTPException(status_code=400, detail=f"未知通知类型: {kind}")


def _row(n: Notification) -> dict:
    return {
        "id": n.id,
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "flow_id": n.flow_id,
        "schedule_id": n.schedule_id,
        "read": n.read_at is not None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


@router.get("")
def list_notifications(
    limit: int = Query(default=50, ge=1, le=200),
    unread_only: int = Query(default=0, ge=0, le=1),
    before_id: int | None = Query(default=None, ge=1),
    kind: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """通知列表（新 → 旧，游标分页）。unread_only=1 只返回未读；kind 只返回该类型
    （Run24-B：通知中心类型 tab）。两者可叠加（未读且该类型）。仅本人可见。

    before_id：游标分页——非 None 时只返回 id < before_id 的更早通知；
    has_more：当前页之后是否还有更早记录（取 limit+1 判截断）。不传
    before_id 即最新一页（与旧行为一致，仅包一层 items/has_more）。
    """
    _check_kind(kind)
    q = db.query(Notification).filter(Notification.user_id == user.id)
    if unread_only:
        q = q.filter(Notification.read_at.is_(None))
    if kind is not None:
        q = q.filter(Notification.kind == kind)
    if before_id is not None:
        q = q.filter(Notification.id < before_id)
    rows = q.order_by(Notification.id.desc()).limit(limit + 1).all()
    has_more = len(rows) > limit
    return {"items": [_row(n) for n in rows[:limit]], "has_more": has_more}


@router.get("/unread-count")
def unread_count(
    kind: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """未读数（顶栏铃铛红点）。kind 传类型时只统计该类型的未读
    （Run24-B：类型 tab 未读角标）；不传保持总未读数。"""
    _check_kind(kind)
    q = db.query(Notification).filter(
        Notification.user_id == user.id, Notification.read_at.is_(None)
    )
    if kind is not None:
        q = q.filter(Notification.kind == kind)
    return {"count": q.count()}


@router.post("/{notification_id}/read")
def mark_read(
    notification_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """标记单条已读（幂等）。他人的通知统一 404。"""
    n = db.get(Notification, notification_id)
    if not n or n.user_id != user.id:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.read_at is None:
        n.read_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
    return {"ok": True}


@router.post("/read-all")
def mark_all_read(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """全部标为已读，返回本次更新条数。"""
    updated = (
        db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.read_at.is_(None))
        .update(
            {Notification.read_at: datetime.now(timezone.utc).replace(tzinfo=None)},
            synchronize_session=False,
        )
    )
    db.commit()
    return {"updated": updated}
