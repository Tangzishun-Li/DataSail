"""审计日志查询（仅管理员，D4/E2）。

GET /api/admin/audit-logs?user=&action=&resource=&start_at=&end_at=&page=&page_size=
- user：按用户名过滤（精确匹配；同时匹配 detail 中冗余的 username，用户被删除后仍可查）
- action：操作类型精确匹配；resource：资源类型精确匹配
- start_at/end_at：时间范围筛选（S2，t_fb2a1596）。ISO 时间串或 "YYYY-MM-DD" 日期串
  （日期串补 00:00:00 / 23:59:59 边界），naive UTC 口径与库中 created_at 存储一致；
  解析失败 422 带 detail。与 user/action/resource 叠加（AND）
- 时间倒序（id desc），分页返回
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import String, and_, cast, or_
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AuditLog, User
from .deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])


# ---------- S2 时间范围筛选（t_fb2a1596） ----------
def _parse_bound(raw: str, *, upper: bool = False) -> datetime:
    """宽松解析 start_at/end_at 边界。

    - "YYYY-MM-DD" 日期串 → 补边界：开始 00:00:00，结束 23:59:59；
    - ISO 时间串（如 "2026-08-01T10:30:00"，带 Z/偏移也可）→ 原样，统一转 naive UTC；
    - naive UTC 口径与库中 created_at 存储一致（参考 stats.py 宽松下限写法）。
    解析失败抛 ValueError（路由层转 422 带 detail）。
    """
    s = raw.strip()
    try:
        d = date.fromisoformat(s)
        if upper:
            return datetime(d.year, d.month, d.day, 23, 59, 59)
        return datetime(d.year, d.month, d.day)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError(
            f"无效的时间参数 {raw!r}：支持 YYYY-MM-DD 日期串或 ISO 时间串"
        ) from e
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@router.get("/audit-logs")
def list_audit_logs(
    user: str = Query(default=""),
    action: str = Query(default=""),
    resource: str = Query(default=""),
    start_at: str = Query(default="", description="起始时间（YYYY-MM-DD 或 ISO 时间串，naive UTC）"),
    end_at: str = Query(default="", description="结束时间（YYYY-MM-DD 或 ISO 时间串，naive UTC）"),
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

    # ---------- S2 时间范围筛选（start_at/end_at，naive UTC 口径，与上叠加 AND） ----------
    try:
        start = _parse_bound(start_at) if start_at else None
        end = _parse_bound(end_at, upper=True) if end_at else None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if start is not None:
        q = q.filter(AuditLog.created_at >= start)
    if end is not None:
        q = q.filter(AuditLog.created_at <= end)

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
