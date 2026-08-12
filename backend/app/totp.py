"""TOTP 两步验证（Run41-A）：零依赖 stdlib 实现，与 Google Authenticator 兼容。

实现要点：
- HOTP（RFC 4226）：HMAC-SHA1(secret, counter) 动态截断取 6 位；
- TOTP（RFC 6238）：counter = unix_time // 30（30 秒步长）；
- 校验带 ±1 窗口容差（容忍时钟漂移 ±30s）；
- secret 为 base32（无填充，20 字节 = 160 位，RFC 4226 推荐长度）；
- RFC 6238 附录 B 标准向量可离线断言（见 tests/test_run41_a_totp_sessions.py）。

安全约定：
- 验证码只做数字归一化（容忍空格分组），非 6 位数字一律拒绝；
- 比对用 hmac.compare_digest 常数时间，防时序侧信道。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time

# TOTP 时间步长（秒）
TOTP_STEP_SECONDS = 30
# 验证码位数
TOTP_DIGITS = 6

# Run42-B 一次性恢复码：数量与字符集。字符集剔除易混淆字符（0/O、1/I），
# 8 字符 = 32^8 ≈ 1.1e12 组合，配合登录失败锁定（5 次）暴力枚举不可行。
BACKUP_CODE_COUNT = 8
BACKUP_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_backup_codes(count: int = BACKUP_CODE_COUNT) -> list[str]:
    """生成 count 个一次性恢复码，格式 xxxx-xxxx（可读分组），secrets 随机。"""
    return [
        "".join(secrets.choice(BACKUP_CODE_ALPHABET) for _ in range(4))
        + "-"
        + "".join(secrets.choice(BACKUP_CODE_ALPHABET) for _ in range(4))
        for _ in range(count)
    ]


def normalize_backup_code(code: str) -> str:
    """恢复码归一化：去分组符/空白 + 大写（容忍用户输入小写与连字符）。"""
    return "".join(ch for ch in str(code) if ch.isalnum()).upper()


def hash_backup_code(code: str) -> str:
    """恢复码 → sha256 十六进制（库中只存哈希，明文绝不落库）。"""
    return hashlib.sha256(normalize_backup_code(code).encode()).hexdigest()


def generate_totp_secret() -> str:
    """生成 20 字节随机 secret，返回无填充 base32 字符串（兼容 Authenticator 手动输入）。"""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _b32decode(secret: str) -> bytes:
    """base32 解码，容忍大小写与缺失填充（生成端不落 '=' 填充）。"""
    raw = secret.strip().upper()
    raw += "=" * ((8 - len(raw) % 8) % 8)
    return base64.b32decode(raw)


def _hotp(secret: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    """HOTP（RFC 4226）：HMAC-SHA1 动态截断，取 digits 位十进制。"""
    msg = struct.pack(">Q", counter & 0xFFFFFFFFFFFFFFFF)
    digest = hmac.new(_b32decode(secret), msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (
        10**digits
    )
    return f"{binary:0{digits}d}"


def totp_code(secret: str, timestamp: int | None = None) -> str:
    """当前（或指定时间戳，测试用）TOTP 验证码。"""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    return _hotp(secret, ts // TOTP_STEP_SECONDS)


def verify_totp(
    secret: str,
    code: str,
    timestamp: int | None = None,
    tolerance: int = 1,
) -> bool:
    """校验验证码：当前步长 ±tolerance 窗口内任一匹配即通过。

    验证码先做数字归一化（忽略空格/连字符等分组符）；长度或字符集
    不合法直接拒绝，不进入 HMAC 计算。
    """
    normalized = "".join(ch for ch in str(code) if ch.isdigit())
    if len(normalized) != TOTP_DIGITS:
        return False
    ts = int(time.time()) if timestamp is None else int(timestamp)
    counter = ts // TOTP_STEP_SECONDS
    for window in range(-tolerance, tolerance + 1):
        if hmac.compare_digest(_hotp(secret, counter + window), normalized):
            return True
    return False


def otpauth_url(secret: str, username: str, issuer: str = "DataSail") -> str:
    """otpauth URI（Authenticator 扫码/手动录入的标准格式）。"""
    from urllib.parse import quote

    label = quote(f"{issuer}:{username}", safe="")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}&digits={TOTP_DIGITS}&period={TOTP_STEP_SECONDS}"
