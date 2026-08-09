"""审计日志查询（仅管理员，D4/E2）。

GET /api/admin/audit-logs?user=&action=&resource=&page=&page_size=
- user：按用户名过滤（精确匹配；同时匹配 detail 中冗余的 username，用户被删除后仍可查）
- action：操作类型精确匹配；resource：资源类型精确匹配
- 时间倒序（id desc），分页返回
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import String, and_, cast, or_
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AuditLog, User
from .deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/audit-logs")
def list_audit_logs(
    user: str = Query(default=""),
    action: str = Query(default=""),
    resource: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = db.query(AuditLog).outerjoin(User, AuditLog.user_id == User.id)
    if user:
        # 优先按关联用户精确匹配；匿名条目（user_id 为空，如登录失败尝试不存在的用户）
        # 才走 detail 兜底——避免把「操作对象」误当成「操作者」命中
        q = q.filter(
            or_(
                User.username == user,
                and_(
                    AuditLog.user_id.is_(None),
                    cast(AuditLog.detail, String).like(f'%"{user}"%'),
                ),
            )
        )
    if action:
        q = q.filter(AuditLog.action == action)
    if resource:
        q = q.filter(AuditLog.resource_type == resource)

    total = q.count()
    rows = (
        q.order_by(AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "user_id": r.user_id,
                "username": (r.user.username if r.user else "")
                or (r.detail or {}).get("username", ""),
                "action": r.action,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "detail": r.detail or {},
                "ip": r.ip,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
