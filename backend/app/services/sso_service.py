"""SSO 认证服务（P9-3 企业 SSO 集成）。

OIDC 授权码流程核心逻辑：state 生成/校验、授权码换 token、获取用户信息、
本地用户查找/创建。
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy.orm import Session

from ..config import settings, get_fernet_key
from ..models import User
from ..models.sso_config import SSOConfig
from ..security import hash_password

logger = logging.getLogger(__name__)

# ── state 参数存储（内存 dict，TTL 5 分钟）──
_state_store: dict[str, dict[str, Any]] = {}
_STATE_TTL_SECONDS = 300

SSO_SENTINEL_PASSWORD = "sso$no_password"


def _cleanup_states() -> None:
    """清理过期 state（惰性 GC）。"""
    now = time.time()
    expired = [k for k, v in _state_store.items() if now - v["created_at"] > _STATE_TTL_SECONDS]
    for k in expired:
        del _state_store[k]


def generate_oidc_state(config_id: int) -> str:
    """生成 CSRF state 参数并存入内存（5 分钟有效）。"""
    _cleanup_states()
    state = secrets.token_urlsafe(32)
    _state_store[state] = {"config_id": config_id, "created_at": time.time()}
    return state


def verify_oidc_state(state: str) -> int | None:
    """校验 state 参数，返回 config_id 或 None（过期/不存在）。"""
    entry = _state_store.pop(state, None)
    if not entry:
        return None
    if time.time() - entry["created_at"] > _STATE_TTL_SECONDS:
        return None
    return entry["config_id"]


def get_oidc_authorize_url(config: SSOConfig, state: str, next_url: str = "/") -> str:
    """构建 OIDC 授权 URL。"""
    # redirect_uri 回退：如果未配置，从请求构建
    redirect_uri = config.redirect_uri
    if not redirect_uri:
        redirect_uri = f"{settings.cors_origins or 'http://localhost:5173'}/api/sso/callback/{config.id}"
    params = {
        "client_id": config.client_id,
        "response_type": "code",
        "scope": " ".join(config.scopes),
        "redirect_uri": redirect_uri,
        "state": state,
    }
    return f"{config.authorize_url}?{urlencode(params)}"


async def exchange_code_for_tokens(config: SSOConfig, code: str) -> dict[str, Any]:
    """用授权码换取 access_token 和 id_token。"""
    redirect_uri = config.redirect_uri
    if not redirect_uri:
        redirect_uri = f"{settings.cors_origins or 'http://localhost:5173'}/api/sso/callback/{config.id}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            config.token_url,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": config.client_id,
                "client_secret": _decrypt_secret(config.client_secret_encrypted),
            },
            headers={"Accept": "application/json"},
        )
        resp.raise_for_status()
        return resp.json()


async def get_user_info(config: SSOConfig, access_token: str) -> dict[str, Any]:
    """获取 OIDC userinfo。"""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(
            config.userinfo_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
        )
        resp.raise_for_status()
        return resp.json()


def find_or_create_user(db: Session, userinfo: dict[str, Any], config: SSOConfig) -> User:
    """查找或创建本地用户。

    1. 按 sso_provider + sso_subject 精确匹配（已关联的 SSO 用户）。
    2. 按 email 匹配（本地已有同邮箱用户，自动关联 SSO）。
    3. 创建新用户（SSO-only，密码为哨兵值）。
    """
    sub = userinfo.get("sub", "")
    email = userinfo.get("email", "")
    name = userinfo.get("name", "") or userinfo.get("preferred_username", "")
    preferred_username = userinfo.get("preferred_username", "")

    # 1. 按 sso_provider + sso_subject 精确匹配
    user = db.query(User).filter(
        User.sso_provider == config.provider_name,
        User.sso_subject == sub,
    ).first()
    if user:
        return user

    # 2. 按 email 关联已有本地用户
    if email:
        user = db.query(User).filter(User.email == email).first()
        if user and not user.sso_provider:
            # 自动关联 SSO
            user.sso_provider = config.provider_name
            user.sso_subject = sub
            return user

    # 3. 创建新用户
    username = preferred_username or email.split("@")[0] if email else f"sso_{sub[:16]}"
    # 确保用户名唯一
    base_username = username
    counter = 1
    while db.query(User).filter(User.username == username).first():
        username = f"{base_username}_{counter}"
        counter += 1

    user = User(
        username=username,
        password_hash=SSO_SENTINEL_PASSWORD,
        nickname=name or username,
        email=email or None,
        is_active=True,
        sso_provider=config.provider_name,
        sso_subject=sub,
    )
    db.add(user)
    db.flush()
    return user


def _decrypt_secret(encrypted: str) -> str:
    """解密 Fernet 加密的 client_secret。"""
    if not encrypted:
        return ""
    try:
        from cryptography.fernet import Fernet
        key = get_fernet_key()
        return Fernet(key).decrypt(encrypted.encode()).decode()
    except Exception:
        logger.warning("SSO client_secret 解密失败")
        return ""


def encrypt_secret(plaintext: str) -> str:
    """Fernet 加密 client_secret 明文。"""
    from cryptography.fernet import Fernet
    key = get_fernet_key()
    return Fernet(key).encrypt(plaintext.encode()).decode()
