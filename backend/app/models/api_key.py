"""FormApiKey ORM model — 表单数据开放 API 鉴权（P5-5）。

独立于现有 ApiKey（流程开放端口），FormApiKey 绑定到 form_id，
供第三方系统（BI 工具/自动化平台）读取表单回复数据。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base

if TYPE_CHECKING:
    from .forms import Form


def _now() -> datetime:
    return datetime.now(timezone.utc)


class FormApiKey(Base):
    """表单数据开放 API Key。

    - form_id: 绑定的表单（FK → forms.id）
    - key_hash: SHA256(plaintext_key)，用于鉴权查找
    - expires_at: 可选过期时间（NULL = 永久）
    - enabled: 是否启用（False = 吊销但不删）
    """

    __tablename__ = "form_api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    owner_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # relationships
    form: Mapped[Form] = relationship(back_populates="api_keys")

    __table_args__ = (
        Index("idx_form_api_keys_form", "form_id"),
    )
