"""表单操作审计日志 ORM 模型（Run65-P6-5）。

记录表单的关键操作（创建/发布/关闭/删除/查看回复/导出），
供管理员追踪表单生命周期中的所有变更。

与系统级 audit_logs 表（审计整体操作）不同，本表聚焦于表单粒度的审计，
支持按 form_id 高效查询和时间范围筛选。

注意：form_id 使用 ON DELETE SET NULL 而非 CASCADE，确保表单被删除后
审计记录仍然保留（form_id 变为 NULL），便于追溯历史操作。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base


def _now() -> datetime:
    return datetime.now()


class FormAuditLog(Base):
    """表单操作审计日志。

    - action: created / published / closed / deleted /
              viewed_responses / exported
    - detail: JSON 字符串，存操作详情（如导出格式、回复 ID 等）
    - ip_address: 操作者 IP（X-Forwarded-For 优先）
    """

    __tablename__ = "form_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="")
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, nullable=False
    )

    __table_args__ = (
        Index("idx_audit_logs_form", "form_id"),
        Index("idx_audit_logs_created", "created_at"),
    )
