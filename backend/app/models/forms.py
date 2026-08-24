"""表单收集模块 ORM 模型（Run65 Phase 1）。

四张新表：forms / form_shares / form_responses / form_files。
参照 00-完整架构设计.md 第四节。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base

if TYPE_CHECKING:
    from .api_key import FormApiKey
    from .form_sync import FormSyncConfig
    from .form_webhook import ExternalFormMapping
    from .webhook_config import WebhookConfig


# Re-export approval models so Base.metadata.create_all picks them up
from .form_approval import (  # noqa: F401
    FormApprovalChain,
    FormApprovalRecord,
    FormApprovalStep,
    FormResponseApproval,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Form(Base):
    """表单定义。

    - definition: JSON，存表单字段定义（完整 schema）。
    - settings: JSON，表单级设置。
    - status: draft / published / closed / expired。
    """

    __tablename__ = "forms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    # JSON: 表单字段定义（完整 schema）
    definition: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    # JSON: 表单级设置（allow_anonymous / require_login / ...）
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    theme: Mapped[str] = mapped_column(String(32), default="default")
    owner_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    # orgspace P1-A 组织归属：NULL=个人空间（现状语义完全不变），非空=组织资源；
    # 存量库由 db._MIGRATE_COLUMNS 幂等补列（同 _org_fk 约定）
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    linked_flow_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("flows.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # P7-1：表单专属 OpenAPI 文档开关（默认 True，settings.openapi_enabled 可覆盖关闭）
    openapi_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # P11-4 表单回收站：软删除标记（非空 = 在回收站，列表/详情/公开填写均不可见）
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, index=True
    )
    # P11-4：彻底删除时间点（deleted_at + 30 天，启动钩子/手动 purge 清理）
    purge_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # relationships
    shares: Mapped[list["FormShare"]] = relationship(
        back_populates="form", cascade="all, delete-orphan"
    )
    responses: Mapped[list["FormResponse"]] = relationship(
        back_populates="form", cascade="all, delete-orphan"
    )
    files: Mapped[list["FormFile"]] = relationship(
        back_populates="form", cascade="all, delete-orphan"
    )
    api_keys: Mapped[list["FormApiKey"]] = relationship(
        back_populates="form", cascade="all, delete-orphan"
    )
    webhook_configs: Mapped[list["WebhookConfig"]] = relationship(
        back_populates="form", cascade="all, delete-orphan"
    )
    # P7-5 数据同步：一对一
    sync_config: Mapped["FormSyncConfig | None"] = relationship(
        back_populates="form", cascade="all, delete-orphan", uselist=False
    )
    push_configs: Mapped[list["FormPushConfig"]] = relationship(  # type: ignore[name-defined]
        back_populates="form", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_forms_owner", "owner_id"),
        Index("idx_forms_status", "status"),
    )


class FormShare(Base):
    """分享配置。

    - token_hash: SHA256(token)，索引。
    - is_active: 软删除标记。
    """

    __tablename__ = "form_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    access_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    max_views: Mapped[int] = mapped_column(Integer, default=0)
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    is_active: Mapped[bool] = mapped_column(Integer, default=1)

    # relationships
    form: Mapped[Form] = relationship(back_populates="shares")

    __table_args__ = (
        Index("idx_form_shares_token", "token_hash"),
        Index("idx_form_shares_form", "form_id"),
    )


class FormResponse(Base):
    """表单回复。

    - answers: JSON，存 {field_id: value}。
    - status: submitted / processed / error。
    """

    __tablename__ = "form_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    share_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    respondent_ip: Mapped[str] = mapped_column(String(64), default="")
    respondent_ua: Mapped[str] = mapped_column(String(256), default="")
    # JSON: {user_id, name, ...}
    respondent_info: Mapped[dict] = mapped_column(JSON, default=dict)
    # JSON: {field_id: value}
    answers: Mapped[dict] = mapped_column(JSON, nullable=False)
    # JSON: {field_id: [file_ids]}
    files: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="submitted", nullable=False)
    # Phase 9-5：部门关联（可选，SSO 登录用户自动写入，匿名填写为 NULL）
    department_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("departments.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # P5-6：归档标记（非空 = 已归档，查询默认排除）
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # P8-2：客户端幂等键（离线提交队列重放去重；NULL = 非离线提交，存量库兼容）
    client_nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # relationships
    form: Mapped[Form] = relationship(back_populates="responses")
    file_records: Mapped[list["FormFile"]] = relationship(
        back_populates="response", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_form_responses_form", "form_id"),
        Index("idx_form_responses_created", "created_at"),
        Index("idx_form_responses_status", "status"),
    )


class FormFile(Base):
    """文件上传记录。

    - stored_path: 内部存储路径。
    """

    __tablename__ = "form_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    response_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("form_responses.id", ondelete="CASCADE"), nullable=True
    )
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    field_id: Mapped[str] = mapped_column(String(128), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    # relationships
    form: Mapped[Form] = relationship(back_populates="files")
    response: Mapped[FormResponse | None] = relationship(back_populates="file_records")

    __table_args__ = (
        Index("idx_form_files_response", "response_id"),
    )


class FormTemplate(Base):
    """表单模板。is_system=True 为预置，False 为用户自定义。"""

    __tablename__ = "form_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(32), default="custom")  # system/custom
    icon: Mapped[str] = mapped_column(String(16), default="📋")
    definition: Mapped[dict] = mapped_column(JSON, nullable=False)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    is_system: Mapped[int] = mapped_column(Integer, default=0)  # 1=预置模板
    owner_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    # P11-1 模板市场：is_public=1 时进入 /marketplace 公开列表；
    # published_at 记录发布时间；downloads 记录被安装次数（install 时 +1）。
    is_public: Mapped[int] = mapped_column(Integer, default=0)  # 1=已发布到市场
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    downloads: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        Index("idx_form_templates_category", "category"),
        Index("idx_form_templates_owner", "owner_id"),
    )
