"""第三方表单平台入站 Webhook 映射模型（Run65 P7-2）。

ExternalFormMapping：把外部平台（Typeform/JotForm/Tally）的表单 ID 映射到
DataSail 本地表单，并保存字段映射与签名密钥。外部平台推送 Webhook 到
/api/forms/webhook/receive/{platform} 时，按 external_form_id 反查本表定位
目标表单，完成 external field → DataSail field 转换后写入 form_responses。

新表由 init_db 的 create_all 幂等建表（models 注册即建），无需 Alembic 迁移
（与 Run65 其余表单表同约定）。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from ..models import _now


class ExternalFormMapping(Base):
    """外部表单平台 → DataSail 表单映射。

    - platform: typeform / jotform / tally（接收端点按平台区分签名校验方式）
    - external_form_id: 外部平台的表单 ID（Typeform form_id / JotForm formID /
      Tally formId），同一 (platform, external_form_id) 只允许一条活跃映射。
    - field_mapping: JSON {external_field_id: dataSail_field_id}。
    - signature_secret: 验签密钥。Typeform = HMAC-SHA256（X-Typeform-Signature，
      "sha256=<hex>"，输入 = 原始请求体）；Tally = HMAC-SHA256（Tally-Signature，
      输入 = 原始请求体）；JotForm 官方无签名 → 为空则跳过验签，非空则按
      Typeform 同款 HMAC 头 X-DataSail-Webhook-Signature 校验。
    """

    __tablename__ = "form_external_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    external_form_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # JSON: {external_field_id: dataSail_field_id}
    field_mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    signature_secret: Mapped[str] = mapped_column(String(256), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )

    form = relationship("Form", backref="external_mappings")

    __table_args__ = (
        Index("idx_form_external_mappings_form", "form_id"),
        Index(
            "uq_form_external_mappings_platform_external",
            "platform",
            "external_form_id",
            unique=True,
        ),
    )
