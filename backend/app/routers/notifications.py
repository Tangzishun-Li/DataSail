"""站内通知（F7）：列表 / 未读数 / 标记已读 / 清理。仅本人可见（管理员也不例外）。

通知只由系统事件写入（notify.py），无对外创建接口；越权防护：
- 列表/未读数按 user_id 过滤当前用户；
- 标记已读时校验归属，他人通知一律 404（不泄露存在性）；
- 清理（P2）只作用于当前用户自己的通知；未读一律不删（用户待办信号），
  管理员可用 all=true 做全局清理。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import Notification, User
from .deps import get_current_user

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


class CleanupBody(BaseModel):
    """清理站内通知（P2：通知表只增不减 → 提供「清空已读 / 清理 N 天前」入口）。

    - only_read=true：删除本人全部已读通知（keep_days 忽略）；
    - only_read=false：保留最近 keep_days 天（默认 30），删除 created_at 早于
      cutoff 的已读通知；
    - 未读一律不删——未读是用户待办信号（取舍弃）；
    - all=true（仅管理员）：作用于全部用户，普通用户传 all=true 返回 403。
    """

    keep_days: int = Field(default=30, ge=1, le=3650)
    only_read: bool = False
    all: bool = False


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
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """通知列表（新 → 旧）。unread_only=1 只返回未读。仅本人可见。"""
    q = db.query(Notification).filter(Notification.user_id == user.id)
    if unread_only:
        q = q.filter(Notification.read_at.is_(None))
    rows = q.order_by(Notification.id.desc()).limit(limit).all()
    return [_row(n) for n in rows]


@router.get("/unread-count")
def unread_count(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """未读数（顶栏铃铛红点）。"""
    n = (
        db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.read_at.is_(None))
        .count()
    )
    return {"count": n}


@router.post("/cleanup")
def cleanup_notifications(
    body: CleanupBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """P2：清理通知——未读永不删除，已读按策略删，只作用于本人（all=true 仅管理员）。

    - only_read=true：删除全部已读通知；
    - only_read=false：删除 created_at 早于 now-keep_days 天的已读通知
      （保留最近 keep_days 天窗口，cutoff 边界：严格早于 cutoff 才删）；
    - 归属隔离：默认只清理当前用户自己的通知（与列表同口径，管理员也不例外）；
      all=true 需管理员，作用于全部用户；
    - 返回 {deleted, remaining}（remaining 为清理后同作用域剩余通知数）；
    - 写审计（action=cleanup, resource_type=notification）。
    """
    if body.all and not user.is_admin:
        raise HTTPException(status_code=403, detail="仅管理员可执行全局清理")

    q = db.query(Notification).filter(Notification.read_at.is_not(None))
    if body.all:
        q = q.filter(Notification.user_id.is_not(None))
    else:
        q = q.filter(Notification.user_id == user.id)
    if not body.only_read:
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            days=body.keep_days
        )
        q = q.filter(Notification.created_at < cutoff)
    victims = q.all()
    for n in victims:
        db.delete(n)
    db.flush()  # 先落删除，再数 remaining（否则 count 会读到未 flush 的旧状态）
    rq = db.query(Notification)
    if not body.all:
        rq = rq.filter(Notification.user_id == user.id)
    remaining = rq.count()
    write_audit(
        db, user, "cleanup", "notification", None,
        {
            "count": len(victims),
            "remaining": remaining,
            "only_read": body.only_read,
            "keep_days": body.keep_days,
            "all": body.all,
        },
        ip=client_ip(request),
    )
    db.commit()
    return {"deleted": len(victims), "remaining": remaining}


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
