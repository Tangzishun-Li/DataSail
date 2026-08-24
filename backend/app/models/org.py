"""组织空间四表（orgspace P1）：organizations / org_members / org_invites / change_log。

契约依据 docs/iterations/orgspace/00-完整架构设计.md §5（字段级冻结）：
- 角色字面量 owner/admin/editor/viewer（全小写），挂在成员关系行上而非用户上；
- 邀请令牌仅存 sha256 哈希（token_hash），明文只在创建响应里出现一次；
- change_log 只增不改不删（无删除端点），action 字面量冻结
  create/update/delete/run/share/permission_change。

说明：本文件按 §5 DDL 由 P1-B 先行落地（P1-A 并行未合并前，本卡的
service/router/tests 无法自证）；INTEG-P1 合并时若与 P1-A 版本冲突，
以双方共同契约（§5 表格）为准对齐。新表由 init_db 的 create_all 幂等建表，
无需登记 _MIGRATE_COLUMNS（同 FlowRunLock/AppSetting 模式）。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    """UTC 当前时间（与 models.__init__._now 同口径；SQLite 落库为 naive UTC）。"""
    return datetime.now(timezone.utc)


class Organization(Base):
    """组织：新的租户边界。slug 为 URL 友好唯一标识。"""

    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(512), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    creator: Mapped["User"] = relationship()
    # SQLite 默认不启用 FK 级联，删组织的成员/邀请清理必须靠 ORM cascade
    # （与 DataSource.test_logs / Flow.webhook 同模式）
    members: Mapped[list["OrgMember"]] = relationship(
        back_populates="org", cascade="all, delete-orphan"
    )
    invites: Mapped[list["OrgInvite"]] = relationship(
        back_populates="org", cascade="all, delete-orphan"
    )


class OrgMember(Base):
    """成员关系：角色挂这里，不在 users 上；一人可属多组织、角色各异。"""

    __tablename__ = "org_members"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id", name="uq_org_members_org_user"),
        Index("idx_org_members_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id"), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(16))  # owner/admin/editor/viewer
    invited_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    org: Mapped[Organization] = relationship(back_populates="members")


class OrgInvite(Base):
    """入组邀请：独立于成员关系（pending ≠ member），令牌仅存哈希。

    status 状态机：pending → accepted / revoked / expired（expired 由服务层
    在读到过期 pending 时惰性落库，保证邀请列表口径准确）。
    """

    __tablename__ = "org_invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)  # sha256(raw)
    role: Mapped[str] = mapped_column(String(16))  # 入组角色（发链即定死）
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    accepted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    org: Mapped[Organization] = relationship(back_populates="invites")


class ChangeLog(Base):
    """业务数据改动记录（区别于 audit_logs 的安全审计）：只增不改不删。

    org_id 为 NULL 表示个人空间动作（P2-E 六路由挂钩后全量化记录）。
    summary 为人话摘要（列表直接展示）；diff 只存关键字段级变更。
    """

    __tablename__ = "change_log"
    __table_args__ = (
        Index("idx_change_log_entity", "entity_type", "entity_id"),
        Index("idx_change_log_org_time", "org_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id"), nullable=True
    )
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    entity_type: Mapped[str] = mapped_column(String(32))  # flow/.../org/member
    entity_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))  # 冻结字面量见模块 docstring
    summary: Mapped[str] = mapped_column(String(256), default="")
    diff: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
