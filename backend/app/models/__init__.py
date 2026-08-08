"""SQLAlchemy ORM 模型。"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)  # 禁用后不能登录
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


def _owner_fk() -> Mapped[int | None]:
    """资源归属：owner_id 为 NULL 表示存量数据（迁移后回填首个管理员）。"""
    return mapped_column(ForeignKey("users.id"), nullable=True, index=True)


class DataSource(Base):
    __tablename__ = "datasources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    db_type: Mapped[str] = mapped_column(String(16))  # mysql / postgresql / sqlite
    host: Mapped[str] = mapped_column(String(128), default="")
    port: Mapped[int] = mapped_column(Integer, default=0)
    database: Mapped[str] = mapped_column(String(128), default="")
    username: Mapped[str] = mapped_column(String(128), default="")
    password_encrypted: Mapped[str] = mapped_column(Text, default="")  # Fernet
    options: Mapped[dict] = mapped_column(JSON, default=dict)  # sqlite 路径等
    owner_id: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    owner: Mapped[User | None] = relationship()


class Flow(Base):
    __tablename__ = "flows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    dsl: Mapped[dict] = mapped_column(JSON)  # {nodes, edges}
    current_version: Mapped[str] = mapped_column(String(16), default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_id: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    owner: Mapped[User | None] = relationship()

    versions: Mapped[list["FlowVersion"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    runs: Mapped[list["FlowRun"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    api_keys: Mapped[list["ApiKey"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    schedules: Mapped[list["FlowSchedule"]] = relationship(
        back_populates="flow", cascade="all, delete-orphan"
    )
    share: Mapped["FlowShare | None"] = relationship(
        back_populates="flow", cascade="all, delete-orphan", uselist=False
    )


class FlowShare(Base):
    """流程只读分享（C2）：token 只存哈希，可撤销，默认 7 天过期。

    token 明文仅在创建时返回一次；GET /share/{token} 公开只读（不鉴权），
    返回脱敏后的流程视图（不含数据源引用等敏感配置）。
    """

    __tablename__ = "flow_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)  # sha256
    token_prefix: Mapped[str] = mapped_column(String(16))  # 展示用前缀（前 8 位）
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    flow: Mapped[Flow] = relationship(back_populates="share")
    creator: Mapped[User | None] = relationship()


class FlowVersion(Base):
    __tablename__ = "flow_versions"
    __table_args__ = (UniqueConstraint("flow_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"))
    version: Mapped[str] = mapped_column(String(16))
    dsl: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    flow: Mapped[Flow] = relationship(back_populates="versions")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    key_prefix: Mapped[str] = mapped_column(String(16))  # 展示用前缀
    flow_id: Mapped[int | None] = mapped_column(ForeignKey("flows.id"), nullable=True)  # 作用域
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    owner_id: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    flow: Mapped[Flow | None] = relationship(back_populates="api_keys")
    owner: Mapped[User | None] = relationship()


class FlowSchedule(Base):
    """定时任务：按 cron 周期执行已发布的流程版本（二期「定时任务」）。

    next_run_at 由 scheduler 模块维护：创建/启用/每次执行后推进到下一个触发点。
    params 为固定 JSON 参数模板，支持 {{today}} / {{yesterday}} / {{now}} 占位符。
    """

    __tablename__ = "flow_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id"), index=True)
    version: Mapped[str] = mapped_column(String(16))  # 已发布版本号
    cron: Mapped[str] = mapped_column(String(64))  # 5 段 cron 表达式
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    owner_id: Mapped[int | None] = _owner_fk()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    flow: Mapped[Flow] = relationship(back_populates="schedules")
    owner: Mapped[User | None] = relationship()


class FlowRun(Base):
    """运行历史：每次开放端口调用 / 试运行都记录（二期「运行监控」的第一块）。

    params_keys 只存参数名不存值，避免敏感数据落库；debug 试运行额外存 node_outputs。
    """

    __tablename__ = "flow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_id: Mapped[int | None] = mapped_column(
        ForeignKey("flows.id"), nullable=True, index=True
    )
    version: Mapped[str] = mapped_column(String(16), default="")  # open 调用为版本号，试运行为 "draft"
    api_key_id: Mapped[int | None] = mapped_column(
        ForeignKey("api_keys.id"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(16), default="open")  # open / debug
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok / error / rate_limited
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    row_count: Mapped[int] = mapped_column(Integer, default=0)  # 输出行数（列表输出时）
    params_keys: Mapped[list] = mapped_column(JSON, default=list)  # 参数名列表
    node_outputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 试运行专用
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    flow: Mapped[Flow | None] = relationship(back_populates="runs")


class AuditLog(Base):
    """审计日志（D4/E2）：关键操作留痕，管理员可查。

    在 routers 的关键写操作处显式写入（不做全局中间件，避免误伤开放端口调用）。
    detail 只存名称/ID 级别信息：密码、API Key 明文、参数值、SQL/DSL 一律不落库。
    user_id 可空：登录失败（用户不存在）等匿名场景；username 冗余进 detail，
    便于用户被删除后仍可追溯。
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(32), index=True)  # login/logout/create/update/publish/delete/...
    resource_type: Mapped[str] = mapped_column(String(32), index=True)  # auth/flow/datasource/api_key/user/schedule/...
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    user: Mapped[User | None] = relationship()
