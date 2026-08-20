"""SSO 配置模型（P9-3 企业 SSO 集成）。

支持 OIDC 协议的 SSO 配置，client_secret 使用 Fernet 对称加密存储。
provider_type 目前只支持 'oidc'，预留 'saml' 扩展位。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SSOConfig(Base):
    """SSO 提供商配置。

    每行代表一个 SSO Identity Provider（如 Azure AD、Okta、Authing 等）。
    client_secret 以 Fernet 对称加密存储（密钥来自 SSO_ENCRYPT_KEY 环境变量，
    未配置时回退到 Fernet 主密钥）。
    """

    __tablename__ = "sso_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_name: Mapped[str] = mapped_column(String(128))  # 显示名，如 "Azure AD"
    provider_type: Mapped[str] = mapped_column(String(16), default="oidc")  # oidc | saml（预留）
    client_id: Mapped[str] = mapped_column(String(256))
    client_secret_encrypted: Mapped[str] = mapped_column(Text, default="")  # Fernet 加密
    issuer_url: Mapped[str] = mapped_column(String(512))
    authorize_url: Mapped[str] = mapped_column(String(512))
    token_url: Mapped[str] = mapped_column(String(512))
    userinfo_url: Mapped[str] = mapped_column(String(512))
    jwks_url: Mapped[str] = mapped_column(String(512), default="")
    redirect_uri: Mapped[str] = mapped_column(String(512), default="")
    scopes: Mapped[list] = mapped_column(JSON, default=lambda: ["openid", "profile", "email"])
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
