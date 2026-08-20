"""表单推送配置 ORM 模型（Run65 Phase 9）。

FormPushConfig：表单回复推送配置，支持企微/飞书等渠道。
P9-1 创建模型 + 企微推送；P9-2 添加飞书推送。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    return datetime.utcnow()


class FormPushConfig(Base):
    """表单推送配置。

    channel_type: 'wecom' | 'feishu'（后续可扩展其他渠道）
    webhook_url: 渠道 Webhook 地址
    secret: 可选签名密钥（为空时不签名验证）
    is_active: 是否启用
    """

    __tablename__ = "form_push_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    channel_type: Mapped[str] = mapped_column(String(16), nullable=False)  # wecom | feishu
    webhook_url: Mapped[str] = mapped_column(String(512), nullable=False)
    secret: Mapped[str | None] = mapped_column(String(256), nullable=True)
    is_active: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    # relationship
    form: Mapped["Form"] = relationship(back_populates="push_configs")  # type: ignore[name-defined]
