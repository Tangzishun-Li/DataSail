"""安全组件：密码哈希、JWT、Fernet 加密、API Key 生成。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet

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

def create_access_token(user_id: int, username: str, is_admin: bool = False) -> str:
    from .config import settings

    payload = {
        "sub": str(user_id),
        "username": username,
        "admin": is_admin,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes),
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
