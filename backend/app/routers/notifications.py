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
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..audit import RESOURCE_ALERT_CONFIG, client_ip, write_audit
from ..db import get_db
from ..models import Notification, User
from ..notify import push_test_alert
from .deps import get_current_user

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

# Run24-B：通知类型白名单（列表 kind 筛选 / 未读数按类型计数共用；与前端 KIND_META 对齐）
# Run36-A：system = 管理员强制下线等系统级事件（users.revoke_user_sessions 写入）
# Run39-B：webhook_auto_disabled = Webhook 连续失败达阈值自动停用（熔断）
# Run41-E：row_change = 调度运行行数差异告警（scheduler._maybe_notify_row_change 写入）
# Run44-B：schedule_skipped = 调度跳过下一次运行被 cron 触发消费（scheduler.tick_due_schedules 写入）
# Run46-E：testcase_failed = 测试用例回归失败（routers/testcases.py 一键回归 / 单用例运行）
VALID_KINDS = {"schedule_failed", "schedule_auto_paused", "webhook_auto_disabled", "key_expiring", "run_failed", "system", "row_change", "schedule_skipped", "testcase_failed"}


def _check_kind(kind: str | None) -> None:
    if kind is not None and kind not in VALID_KINDS:
        raise HTTPException(status_code=400, detail=f"未知通知类型: {kind}")


def _escape_like(s: str) -> str:
    """LIKE 通配符转义：%/_/\\ 按字面匹配（配合 like(..., escape='\\\\')）。

    Run36-C：与 audit.py 的 _escape_like 同款实现——关键词含 %/_/\\ 时
    按字面匹配，防通配符注入（搜「100%」不会退化成匹配全部）。
    """
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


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
    before_id: int | None = Query(default=None, ge=1),
    kind: str | None = Query(default=None),
    keyword: str = Query(
        default="",
        description="自由文本关键词：LIKE 子串匹配 title/body（%/_/\\\\ 按字面，防通配符注入）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """通知列表（新 → 旧，游标分页）。unread_only=1 只返回未读；kind 只返回该类型
    （Run24-B：通知中心类型 tab）；keyword 对 title/body 做 LIKE 子串匹配
    （Run36-C：通知中心关键词搜索）。三者可叠加（未读且该类型且命中关键词）。
    仅本人可见。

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
    if keyword and keyword.strip():
        # Run36-C：LIKE 子串匹配标题/正文（参数化 + %/_ 转义，通配符按字面匹配）
        pat = f"%{_escape_like(keyword.strip())}%"
        q = q.filter(
            or_(
                Notification.title.like(pat, escape="\\"),
                Notification.body.like(pat, escape="\\"),
            )
        )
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


@router.post("/test")
def send_test_notification(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run44-C：配置后一键验证外部告警通道可达性（登录即可）。

    - 走 notify.push_test_alert：与真实失败通知完全相同的投递路径 / 消息体
      结构 / 超时（同一 _post_channel），测试结果即真实可达性；
    - 逐渠道返回 {channel, name, status: ok|skipped|error, error?}，
      skipped = 该通道未配置；未配置任何通道 → 200 + {channels: [], note: '未配置渠道'}
      （前端据此禁用「发送测试通知」按钮）；
    - 决策：不落站内通知（测试消息是配置验证动作，不污染通知列表 / 未读红点）；
    - 写审计（action=test, resource=alert_config，只记各通道结果状态，不含明文 URL）。
    """
    results = push_test_alert(db)
    if not results:
        return {"channels": [], "note": "未配置渠道"}
    write_audit(
        db,
        user,
        "test",
        RESOURCE_ALERT_CONFIG,
        None,
        {"channels": {r["channel"]: r["status"] for r in results}},
        ip=client_ip(request),
    )
    db.commit()
    return {"channels": results}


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


@router.delete("/{notification_id}")
def delete_notification(
    notification_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run26-A：删除单条通知（前端 hover × + 二次确认）。

    归属校验与标记已读同口径：只能删自己的通知，他人的（或不存在）统一 404
    （不泄露存在性）；已读/未读均可删。返回 {"deleted": true}，写审计。
    """
    n = db.get(Notification, notification_id)
    if not n or n.user_id != user.id:
        raise HTTPException(status_code=404, detail="通知不存在")
    title = n.title
    db.delete(n)
    write_audit(
        db, user, "delete", "notification", n.id,
        {"title": title},
        ip=client_ip(request),
    )
    db.commit()
    return {"deleted": True}
