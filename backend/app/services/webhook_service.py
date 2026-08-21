"""表单 Webhook 回调执行服务（P5-4）。

fire_webhook()：POST JSON 到配置的 URL，支持重试和 HMAC-SHA256 签名。
用于 form_public.py 提交回复后的 BackgroundTasks 异步触发。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from ..security import decrypt_secret

logger = logging.getLogger(__name__)

# 指数退避重试间隔（秒）：retry_count=3 时退避 1s/5s/30s
RETRY_BACKOFFS = (1, 5, 30)

# 投递超时（秒）
DELIVERY_TIMEOUT = 10


def _hmac_signature(secret: str, body_raw: bytes) -> str:
    """计算 HMAC-SHA256 签名。"""
    return hmac.new(secret.encode(), body_raw, hashlib.sha256).hexdigest()


def fire_webhook(
    config_url: str,
    config_method: str,
    config_headers: dict[str, str] | None,
    config_secret_enc: str | None,
    config_retry_count: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """向配置的 URL 发送 webhook 回调。

    参数:
        config_url: 目标 URL
        config_method: HTTP 方法（POST/PUT/PATCH）
        config_headers: 自定义请求头（键值均为字符串）
        config_secret_enc: Fernet 加密的签名密钥（NULL = 无签名）
        config_retry_count: 失败重试次数
        payload: JSON 请求体

    返回:
        {"success": bool, "status_code": int, "detail": str, "attempts": int}
    """
    body_raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "User-Agent": "DataSail-Webhook/1.0",
    }
    if config_headers:
        headers.update(config_headers)

    # HMAC-SHA256 签名（如配置了 secret）
    secret_plain = None
    if config_secret_enc:
        try:
            secret_plain = decrypt_secret(config_secret_enc)
        except Exception:
            logger.warning("Webhook secret decryption failed for %s", config_url)

    if secret_plain:
        sig = _hmac_signature(secret_plain, body_raw)
        headers["X-Webhook-Signature"] = f"sha256={sig}"

    last_error = ""
    max_attempts = 1 + max(0, config_retry_count)

    for attempt in range(1, max_attempts + 1):
        try:
            with httpx.Client(timeout=DELIVERY_TIMEOUT) as client:
                resp = client.request(
                    method=config_method.upper() or "POST",
                    url=config_url,
                    content=body_raw,
                    headers=headers,
                )
                if resp.status_code < 400:
                    return {
                        "success": True,
                        "status_code": resp.status_code,
                        "detail": "",
                        "attempts": attempt,
                    }
                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                logger.warning(
                    "Webhook delivery failed (attempt %d/%d): %s → %s",
                    attempt, max_attempts, config_url, last_error,
                )
        except Exception as e:
            last_error = str(e)[:200]
            logger.warning(
                "Webhook delivery error (attempt %d/%d): %s → %s",
                attempt, max_attempts, config_url, last_error,
            )

        # 指数退避（最后一次不等待）
        if attempt < max_attempts:
            backoff = RETRY_BACKOFFS[min(attempt - 1, len(RETRY_BACKOFFS) - 1)]
            time.sleep(backoff)

    return {
        "success": False,
        "status_code": 0,
        "detail": last_error,
        "attempts": max_attempts,
    }
