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


class DataSourceCreate(BaseModel):
    name: str
    db_type: str = Field(pattern="^(mysql|postgresql|sqlite)$")
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    password: str = ""
    options: dict[str, Any] = Field(default_factory=dict)


class DataSourceOut(BaseModel):
    id: int
    name: str
    db_type: str
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    options: dict[str, Any] = Field(default_factory=dict)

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
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ApiKeyCreated(ApiKeyOut):
    key: str  # 完整 Key，仅创建时返回
