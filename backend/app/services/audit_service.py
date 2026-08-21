"""表单操作审计服务（Run65-P6-5）。

提供 log_action 和 get_logs 两个核心函数：
- log_action: 记录表单操作到 form_audit_logs 表
- get_logs: 分页查询审计日志，支持操作类型和时间范围筛选

与系统级 audit.py（全局审计日志）分工：
- audit.py 记录全局操作（登录/创建流程/数据源等）
- 本服务记录表单粒度操作（创建/发布/关闭/删除/查看回复/导出）
"""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy.orm import Session

from ..models.audit_log import FormAuditLog


def log_action(
    db: Session,
    *,
    form_id: int,
    user_id: int | None = None,
    action: str,
    detail: dict | None = None,
    ip_address: str = "",
) -> None:
    """记录一条表单操作审计日志（不主动 commit，由调用方事务统一提交）。"""
    db.add(
        FormAuditLog(
            form_id=form_id,
            user_id=user_id,
            action=action,
            detail=json.dumps(detail or {}, ensure_ascii=False),
            ip_address=ip_address,
        )
    )


def get_logs(
    db: Session,
    form_id: int,
    *,
    action: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    """分页查询表单审计日志。

    返回:
        { total, items: [{ id, form_id, user_id, username, action, detail, ip_address, created_at }] }
    """
    query = db.query(FormAuditLog).filter(FormAuditLog.form_id == form_id)

    if action:
        query = query.filter(FormAuditLog.action == action)

    if from_date:
        try:
            dt = datetime.fromisoformat(from_date)
            query = query.filter(FormAuditLog.created_at >= dt)
        except ValueError:
            pass

    if to_date:
        try:
            dt = datetime.fromisoformat(to_date)
            query = query.filter(FormAuditLog.created_at <= dt)
        except ValueError:
            pass

    total = query.count()
    items = (
        query.order_by(FormAuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    # 批量查询用户名（避免 N+1 查询）
    from ..models import User

    user_ids = list({item.user_id for item in items if item.user_id is not None})
    user_map: dict[int, str] = {}
    if user_ids:
        users = db.query(User.id, User.username).filter(User.id.in_(user_ids)).all()
        user_map = {u.id: u.username for u in users}

    return {
        "total": total,
        "items": [
            {
                "id": item.id,
                "form_id": item.form_id,
                "user_id": item.user_id,
                "username": user_map.get(item.user_id, "") if item.user_id else "",
                "action": item.action,
                "detail": json.loads(item.detail) if item.detail else {},
                "ip_address": item.ip_address,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in items
        ],
    }
