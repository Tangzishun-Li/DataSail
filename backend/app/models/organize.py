"""组织空间四表 ORM 模型（orgspace P1-A）。

严格对照 docs/iterations/orgspace/00-完整架构设计.md §5 冻结 SQL：
- organizations / org_members / org_invites / change_log 四表；
- 角色字面量冻结：owner/admin/editor/viewer（全小写，挂在成员关系行上而非用户上，
  同一人跨组织可角色各异）；平台超管 users.is_admin 不隐式获得组织角色；
- 邀请令牌仅存 sha256（token_hash），原始 token 只在创建响应里出现一次；
- change_log 是业务数据改动记录（只增不改不删），区别于 audit_logs 的安全审计双轨。

新表由 init_db 的 create_all 幂等建表，无需登记迁移；存量七张资源表的
org_id 补列登记在 db._MIGRATE_COLUMNS（NULL=个人空间，现状语义完全不变）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── 字面量冻结（01-轨道文本 · API 契约）──
# 成员/邀请角色（全小写）
ORG_ROLES = ("owner", "admin", "editor", "viewer")
# 可经邀请/改角色授予的角色子集（owner 只能经转让产生，不可直接授予）
ASSIGNABLE_ROLES = ("admin", "editor", "viewer")
# 邀请状态
INVITE_STATUSES = ("pending", "accepted", "revoked", "expired")
# change_log.action
CHANGE_ACTIONS = ("create", "update", "delete", "run", "share", "permission_change")
# 邀请默认有效期（00 文档 §5「expires_at 默认 7 天」；P1-B 路由可按 expires_hours 覆盖）
INVITE_DEFAULT_EXPIRES_HOURS = 7 * 24


class Organization(Base):
    """组织（租户边界）。slug 为 URL 友好唯一标识；创建者自动成为 owner 成员。"""

    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(512), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    # 组织删除级联：members / invites 经 ORM 级联清理（SQLite 默认不启用 FK 级联，
    # 必须靠 relationship cascade，与 DataSource.test_logs 同模式）；
    # change_log 无 relationship —— 改动记录不随组织删除丢失。
    members: Mapped[list["OrgMember"]] = relationship(
        back_populates="org", cascade="all, delete-orphan"
    )
    invites: Mapped[list["OrgInvite"]] = relationship(
        back_populates="org", cascade="all, delete-orphan"
    )


class OrgMember(Base):
    """成员关系：角色挂行上（00 文档 §4），UNIQUE(org_id,user_id) 一组织一成员一行。"""

    __tablename__ = "org_members"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id", name="uq_org_members_org_user"),
        Index("idx_org_members_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # owner/admin/editor/viewer
    invited_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    org: Mapped[Organization] = relationship(back_populates="members")


class OrgInvite(Base):
    """入组邀请（pending ≠ member）：令牌仅存哈希，status 默认 pending，默认 7 天过期。"""

    __tablename__ = "org_invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)  # sha256(raw_token)
    role: Mapped[str] = mapped_column(String(16))  # 入组角色，admin 及以上可发
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending/accepted/revoked/expired
    expires_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: _now() + timedelta(hours=INVITE_DEFAULT_EXPIRES_HOURS)
    )
    accepted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    org: Mapped[Organization] = relationship(back_populates="invites")


class ChangeLog(Base):
    """业务数据改动记录（00 文档 §5）：谁在何时对什么做了什么，列表按人话摘要展示。

    - org_id NULL = 个人空间动作（改动记录全量化）；非空 = 组织内动作；
    - diff 为字段级变更 {field:[old,new]}，大对象只存关键字段（可为 NULL）；
    - action 字面量冻结：create/update/delete/run/share/permission_change；
    - 只增不改不删（无更新/删除端点），保留期跟随现有数据保留策略。
    """

    __tablename__ = "change_log"
    __table_args__ = (
        Index("idx_change_log_entity", "entity_type", "entity_id"),
        # 时间线倒序查询（组织页改动记录流），DESC 下探最新优先
        Index("idx_change_log_org_time", "org_id", text("created_at DESC")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id"), nullable=True
    )
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    entity_type: Mapped[str] = mapped_column(String(32))  # flow/datasource/form/api_key/schedule/testcase/org/member
    entity_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(String(256), default="")  # 人话摘要，列表直接展示
    diff: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
