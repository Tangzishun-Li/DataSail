"""Pydantic 请求/响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


# ---------- 用户（二期：多用户权限） ----------

class UserOut(BaseModel):
    id: int
    username: str
    is_admin: bool = False
    is_active: bool = True
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    is_admin: bool = False


class UserPatch(BaseModel):
    """管理员操作：重置密码 / 改角色 / 禁用启用。"""

    password: Optional[str] = Field(default=None, min_length=6, max_length=128)
    is_admin: Optional[bool] = None
    is_active: Optional[bool] = None


class DataSourceCreate(BaseModel):
    name: str
    db_type: str = Field(pattern="^(mysql|postgresql|sqlite)$")
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    password: str = ""
    options: dict[str, Any] = Field(default_factory=dict)


class DataSourcePatch(BaseModel):
    """局部更新：字段均可选；password 留空/None = 保持原密码不变（避免回显密文）。"""

    name: str | None = None
    db_type: str | None = Field(default=None, pattern="^(mysql|postgresql|sqlite)$")
    host: str | None = None
    port: int | None = None
    database: str | None = None
    username: str | None = None
    password: str | None = None
    options: dict[str, Any] | None = None


class FlowRef(BaseModel):
    id: int
    name: str


class DataSourceOut(BaseModel):
    id: int
    name: str
    db_type: str
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    owner_id: Optional[int] = None

    class Config:
        from_attributes = True


class FlowSave(BaseModel):
    name: str
    description: str = ""
    dsl: dict[str, Any]  # {nodes, edges}


class FlowPatch(BaseModel):
    """局部更新：重命名 / 改描述 / 归档（不校验 DSL，用于列表页操作）。"""

    name: str | None = None
    description: str | None = None
    archived: bool | None = None


class FlowOut(BaseModel):
    id: int
    name: str
    description: str = ""
    current_version: str = ""
    archived: bool = False
    owner_id: Optional[int] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class DebugRunRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class ApiKeyCreate(BaseModel):
    name: str
    flow_id: Optional[int] = None  # 作用域：绑定流程
    expires_at: Optional[datetime] = None
    rate_limit_per_minute: int = 60


class ApiKeyOut(BaseModel):
    id: int
    name: str
    key_prefix: str
    flow_id: Optional[int] = None
    expires_at: Optional[datetime] = None
    rate_limit_per_minute: int
    enabled: bool
    owner_id: Optional[int] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ApiKeyCreated(ApiKeyOut):
    key: str  # 完整 Key，仅创建时返回


class ScheduleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    flow_id: int
    version: str = Field(min_length=1, max_length=16)  # 已发布版本号
    cron: str = Field(min_length=1, max_length=64)  # 5 段 cron，服务端校验
    params: dict[str, Any] = Field(default_factory=dict)  # 支持 {{today}} 等占位符
    enabled: bool = True


class SchedulePatch(BaseModel):
    """局部更新：改名 / 换版本 / 改 cron / 改参数 / 启停。"""

    name: str | None = None
    version: str | None = None
    cron: str | None = None
    params: dict[str, Any] | None = None
    enabled: bool | None = None


class ScheduleOut(BaseModel):
    id: int
    name: str
    flow_id: int
    version: str
    cron: str
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool
    next_run_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    flow_name: str = ""

    class Config:
        from_attributes = True
