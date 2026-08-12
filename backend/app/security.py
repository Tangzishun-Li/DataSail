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

# Run41-A：2FA 临时票据有效期（分钟）。密码正确但未过验证码时的短时
# JWT，仅能用于 POST /api/auth/2fa/verify 换发正式 token。
TOTP_TEMP_TTL_MINUTES = 5


def create_access_token(
    user_id: int,
    username: str,
    is_admin: bool = False,
    db: Session | None = None,
    token_version: int = 0,
    session_id: int | None = None,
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

    Run41-A：session_id 编码进自定义 claim sid（None = 不携带，兼容旧调用点/
    旧 token）。get_current_user 校验时查 user_sessions 行存在——行被删（登出/
    自助下线/管理员清会话）即该设备下线，未携带 sid 的旧 token 保持兼容放行。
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
    if session_id is not None:
        payload["sid"] = session_id
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def create_2fa_temp_token(user_id: int, username: str) -> str:
    """签发 2FA 临时票据：短时效（TOTP_TEMP_TTL_MINUTES 分钟）、仅可换发。

    purpose=2fa 标记：任何依赖解析（get_current_user / resolve_open_caller）
    遇到该标记一律 401，杜绝「密码正确后的临时票据被当正式 token 使用」。
    """
    payload = {
        "sub": str(user_id),
        "username": username,
        "purpose": "2fa",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=TOTP_TEMP_TTL_MINUTES),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def create_2fa_setup_temp_token(user_id: int, username: str) -> str:
    """签发 2FA 绑定临时票据（Run45-D）：短时效、仅可完成绑定。

    强制 2FA 策略开启时，未绑定用户密码验证通过后被登录拦截（403
    2fa_required），响应携带本票据：仅 /api/auth/2fa/setup 与 /2fa/enable
    接受（绑定完成后即失效）；任何其它依赖解析一律 401（同 purpose=2fa
    拦截口径），不能当正式 token 使用。
    """
    payload = {
        "sub": str(user_id),
        "username": username,
        "purpose": "2fa_setup",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=TOTP_TEMP_TTL_MINUTES),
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
