"""表单 Webhook 回调配置（P5-4）。

表单提交后自动 POST JSON 到配置的 URL，用于推送到 CRM、数据库、第三方工具等。
与 FlowWebhook（流程触发运行）不同，这是纯通知型 webhook——不触发流程执行。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class WebhookConfig(Base):
    """表单 Webhook 回调配置。

    - url: 回调目标 URL
    - method: HTTP 方法（默认 POST）
    - headers: 自定义请求头（JSON dict，键值均为字符串）
    - secret_enc: HMAC-SHA256 签名密钥（Fernet 加密存储；NULL = 无签名）
    - secret_prefix: 签名密钥前缀（展示用，绝不回显明文）
    - enabled: 是否启用
    - retry_count: 失败重试次数（默认 3，指数退避 1s/5s/30s）
    """

    __tablename__ = "form_webhook_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    method: Mapped[str] = mapped_column(String(8), default="POST", nullable=False)
    # JSON dict: 自定义请求头（键值均为字符串）
    headers: Mapped[dict] = mapped_column(JSON, default=dict)
    # HMAC-SHA256 签名密钥（Fernet 加密存储；NULL = 无签名）
    secret_enc: Mapped[str | None] = mapped_column(String(512), nullable=True)
    secret_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=3)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    # relationships
    from .forms import Form  # noqa: F811, E402

    form: Mapped["Form"] = relationship(back_populates="webhook_configs")

    __table_args__ = (
        Index("idx_form_webhook_configs_form", "form_id"),
    )
