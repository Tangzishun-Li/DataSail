"""安全组件：密码哈希、JWT、Fernet 加密、API Key 生成。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from .config import get_fernet_key

_fernet = Fernet(get_fernet_key())


# ---------- 密码 ----------

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hexdigest = stored.split("$", 1)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return hmac.compare_digest(digest.hex(), hexdigest)


# ---------- JWT ----------

def create_access_token(
    user_id: int,
    username: str,
    is_admin: bool = False,
    db: Session | None = None,
    token_version: int = 0,
) -> str:
    """签发 JWT。有效时长读取顺序（Run28-D）：

    - 传入 db 时：settings_store.get_session_ttl_minutes —— AppSetting 覆盖值优先，
      config.jwt_expire_minutes 兜底（登录等带请求会话的调用点必须传 db，保证
      设置页「登录会话时长」对全部签发点生效）；
    - db 为 None：静态读 config.jwt_expire_minutes（无 DB 场景保持原行为）。

    Run36-A：token_version 编码进自定义 claim tv（默认 0 = 无版本概念，兼容
    旧调用点/旧 token）。get_current_user 解码时与 users.token_version 比对，
    不一致即 401 —— 管理员强制下线后旧 token 立即失效。登录等真实签发点
    必须传 db 且带上 user.token_version；测试里直接调用的无 db 场景保持原行为。
    """
    from .config import settings
    from .settings_store import get_session_ttl_minutes

    ttl_minutes = (
        get_session_ttl_minutes(db) if db is not None else settings.jwt_expire_minutes
    )
    payload = {
        "sub": str(user_id),
        "username": username,
        "admin": is_admin,
        "tv": token_version,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def get_jwt_secret() -> str:
    from .config import settings

    return settings.jwt_secret


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_jwt_secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


# ---------- Fernet（数据源密码加密） ----------

def encrypt_secret(plain: str) -> str:
    return _fernet.encrypt(plain.encode()).decode()


def decrypt_secret(token: str) -> str:
    return _fernet.decrypt(token.encode()).decode()


# ---------- API Key ----------

def generate_api_key() -> str:
    return f"ds_{secrets.token_urlsafe(32)}"


def generate_key_secret() -> str:
    """API Key 的展示密钥（仅创建时返回一次）。"""
    return secrets.token_urlsafe(16)
