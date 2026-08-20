"""表单数据同步配置 ORM 模型（Run65 Phase 7-5）。

FormSyncConfig 表：每个表单最多一条同步配置，存储目标平台、配置 JSON、
调度间隔、上次同步时间等信息。

与 Form 是一对一关系（form_id UNIQUE）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class FormSyncConfig(Base):
    """表单同步配置：一对一关联 Form，记录目标平台与调度频率。

    - platform: feishu / airtable / google_sheets
    - config_json: 平台特定配置（app_token/table_id/api_key 等）
    - enabled: 是否启用自动同步
    - last_synced_at: 上次同步完成时间（NULL = 从未同步）
    - last_sync_status: success / failed / NULL
    - last_sync_count: 上次同步推送的记录数
    - sync_interval_minutes: 同步频率（5/15/30/60）
    """

    __tablename__ = "form_sync_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(24), nullable=False)  # feishu/airtable/google_sheets
    # 平台特定配置 JSON（飞书: app_token+table_id; Airtable: api_key+base_id+table_id;
    # Google Sheets: service_account_json+spreadsheet_id+sheet_name）
    config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # 字段映射 JSON：{dataSail_field_id: platform_column_name}
    field_mapping: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Integer, default=1)  # 1=启用, 0=停用
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=15)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sync_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # success/failed
    last_sync_count: Mapped[int] = mapped_column(Integer, default=0)
    last_sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    # relationships
    form = relationship("Form", back_populates="sync_config")
    logs: Mapped[list["FormSyncLog"]] = relationship(
        back_populates="config", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("form_id"),
        Index("idx_form_sync_configs_form", "form_id"),
        Index("idx_form_sync_configs_platform", "platform"),
    )


class FormSyncLog(Base):
    """同步日志：每次同步操作记录一条（成功/失败），保留最近 50 条。

    - status: success / failed
    - record_count: 推送记录数
    - error_message: 失败原因（成功为 NULL）
    - duration_ms: 同步耗时
    """

    __tablename__ = "form_sync_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sync_config_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("form_sync_configs.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # success/failed
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    config: Mapped[FormSyncConfig] = relationship(back_populates="logs")

    __table_args__ = (
        Index("idx_form_sync_logs_config", "sync_config_id"),
        Index("idx_form_sync_logs_created", "created_at"),
    )
