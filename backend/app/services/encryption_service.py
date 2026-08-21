"""AES-256-GCM 敏感字段加密服务（Run65 Phase6 P6-4）。

加密/解密流程：
  encrypt(plaintext) → base64(nonce ‖ tag ‖ ciphertext)
  decrypt(ciphertext) → plaintext

密钥管理：
  1. 优先读取环境变量 ENCRYPTION_KEY（base64 编码的 32 字节）
  2. 无环境变量时读取 .encryption_key 文件
  3. 都没有时自动生成并持久化到 .encryption_key
"""
from __future__ import annotations

import base64
import json
import logging
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

_BASE_DIR = Path(__file__).resolve().parent.parent.parent  # backend/
_KEY_FILE = _BASE_DIR / ".encryption_key"
_NONCE_SIZE = 12  # 96-bit nonce for AES-GCM
_TAG_SIZE = 16    # 128-bit authentication tag (included in ciphertext by AESGCM)

_aesgcm: AESGCM | None = None


def _load_or_create_key() -> bytes:
    """加载或创建 AES-256 密钥（32 字节）。

    优先级：环境变量 ENCRYPTION_KEY > .encryption_key 文件 > 自动生成。
    """
    # 1) 环境变量
    env_key = os.environ.get("ENCRYPTION_KEY")
    if env_key:
        try:
            key = base64.b64decode(env_key)
            if len(key) == 32:
                return key
            logger.warning("ENCRYPTION_KEY 长度不为 32 字节，忽略")
        except Exception:
            logger.warning("ENCRYPTION_KEY base64 解码失败，忽略")

    # 2) 文件
    if _KEY_FILE.exists():
        try:
            key = base64.b64decode(_KEY_FILE.read_text().strip())
            if len(key) == 32:
                return key
        except Exception:
            pass

    # 3) 自动生成并持久化
    key = secrets.token_bytes(32)
    try:
        _KEY_FILE.write_text(base64.b64encode(key).decode())
        _KEY_FILE.chmod(0o600)
        logger.info("已自动生成 AES-256-GCM 加密密钥并保存到 %s", _KEY_FILE)
    except OSError as e:
        logger.error("无法持久化加密密钥到 %s: %s", _KEY_FILE, e)

    return key


def _get_aesgcm() -> AESGCM:
    global _aesgcm
    if _aesgcm is None:
        _aesgcm = AESGCM(_load_or_create_key())
    return _aesgcm


def encrypt(plaintext: str) -> str:
    """AES-256-GCM 加密，返回 base64 编码的 (nonce ‖ tag ‖ ciphertext)。"""
    aesgcm = _get_aesgcm()
    nonce = secrets.token_bytes(_NONCE_SIZE)
    ct = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.b64encode(nonce + ct).decode("ascii")


def decrypt(ciphertext: str) -> str:
    """AES-256-GCM 解密。解密失败时抛出 ValueError。"""
    aesgcm = _get_aesgcm()
    raw = base64.b64decode(ciphertext)
    nonce = raw[:_NONCE_SIZE]
    ct = raw[_NONCE_SIZE:]
    try:
        return aesgcm.decrypt(nonce, ct, None).decode("utf-8")
    except Exception as e:
        raise ValueError(f"解密失败: {e}") from e


def encrypt_dict_answers(
    answers: dict,
    fields: list[dict],
) -> dict:
    """遍历 fields，对 config.sensitive=true 的字段值加密后返回新 dict。"""
    sensitive_ids = {
        f["id"]
        for f in fields
        if isinstance(f.get("config"), dict) and f["config"].get("sensitive")
    }
    if not sensitive_ids:
        return answers

    encrypted = {}
    for k, v in answers.items():
        if k in sensitive_ids and v is not None and v != "":
            # 对非字符串值先序列化为 JSON
            if isinstance(v, str):
                encrypted[k] = encrypt(v)
            else:
                encrypted[k] = encrypt(json.dumps(v, ensure_ascii=False))
        else:
            encrypted[k] = v
    return encrypted


def decrypt_dict_answers(
    answers: dict,
    fields: list[dict],
) -> dict:
    """遍历 fields，对 config.sensitive=true 的字段值解密后返回新 dict。"""
    sensitive_ids = {
        f["id"]
        for f in fields
        if isinstance(f.get("config"), dict) and f["config"].get("sensitive")
    }
    if not sensitive_ids:
        return answers

    decrypted = {}
    for k, v in answers.items():
        if k in sensitive_ids and isinstance(v, str) and v:
            try:
                decrypted[k] = decrypt(v)
            except (ValueError, Exception):
                # 无法解密（可能是未加密的旧数据）→ 保持原值
                decrypted[k] = v
        else:
            decrypted[k] = v
    return decrypted


def mask_dict_answers(
    answers: dict,
    fields: list[dict],
) -> dict:
    """遍历 fields，对 config.sensitive=true 的字段值替换为 [ENCRYPTED]。"""
    sensitive_ids = {
        f["id"]
        for f in fields
        if isinstance(f.get("config"), dict) and f["config"].get("sensitive")
    }
    if not sensitive_ids:
        return answers

    masked = {}
    for k, v in answers.items():
        if k in sensitive_ids and v is not None and v != "":
            masked[k] = "[ENCRYPTED]"
        else:
            masked[k] = v
    return masked
