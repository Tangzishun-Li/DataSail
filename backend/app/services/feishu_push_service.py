"""飞书 Webhook 推送服务（Run65 Phase 9 P9-2）。

当表单收到新回复时，自动推送富文本卡片消息到飞书群/个人。
飞书 Webhook API: POST https://open.feishu.cn/open-apis/bot/v2/hook/{webhook_id}
签名算法: HMAC-SHA256(timestamp + "\n" + secret, key=secret), Base64 编码
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from ..models.forms import Form, FormResponse

logger = logging.getLogger(__name__)

# 飞书 Webhook 基础 URL
FEISHU_WEBHOOK_BASE = "https://open.feishu.cn/open-apis/bot/v2/hook/"


def sign(secret: str, timestamp: str | None = None) -> tuple[str, str]:
    """生成飞书 Webhook 签名。

    飞书签名算法:
    1. string_to_sign = timestamp + "\\n" + secret
    2. sign = base64(hmac_sha256(secret, string_to_sign))

    Args:
        secret: 签名密钥
        timestamp: 时间戳字符串（秒），为 None 时自动生成

    Returns:
        (timestamp, sign) 元组
    """
    if timestamp is None:
        timestamp = str(int(time.time()))
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    sign_value = base64.b64encode(hmac_code).decode("utf-8")
    return timestamp, sign_value


def build_feishu_card(
    form: Form,
    response: FormResponse,
    share_token: str | None = None,
) -> dict[str, Any]:
    """构建飞书 Interactive Card 消息体。

    Args:
        form: 表单 ORM 实例
        response: 回复 ORM 实例
        share_token: 分享 token（可选，用于构建查看链接）

    Returns:
        飞书消息体字典（msg_type=interactive）
    """
    # 从 form.definition 提取字段标签映射
    definition = form.definition or {}
    fields = definition.get("fields", [])
    field_label_map = {f.get("id", ""): f.get("label", f.get("id", "")) for f in fields}

    # 构建回复内容行
    answer_lines: list[str] = []
    for field_id, value in (response.answers or {}).items():
        label = field_label_map.get(field_id, field_id)
        # 格式化值
        if isinstance(value, list):
            display_value = ", ".join(str(v) for v in value)
        elif isinstance(value, dict):
            display_value = json.dumps(value, ensure_ascii=False)
        else:
            display_value = str(value) if value is not None else ""
        if display_value:
            answer_lines.append(f"**{label}**: {display_value}")

    answer_content = "\n".join(answer_lines) if answer_lines else "（无回复内容）"

    # 提交时间
    created_at = ""
    if response.created_at:
        created_at = response.created_at.strftime("%Y-%m-%d %H:%M:%S")

    # 构建卡片元素
    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**表单**: {form.title}\n**提交时间**: {created_at}",
            },
        },
        {"tag": "hr"},
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": answer_content,
            },
        },
    ]

    # 如果有 share_token，添加查看链接
    if share_token:
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "action",
            "actions": [
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "查看详情"},
                    "type": "primary",
                    "url": f"/form/{share_token}",
                }
            ],
        })

    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": "📋 新表单回复"},
                "template": "blue",
            },
            "elements": elements,
        },
    }


async def send_feishu_webhook(
    webhook_url: str,
    message: dict[str, Any],
    secret: str | None = None,
) -> dict[str, Any]:
    """调用飞书 Webhook API 发送消息。

    Args:
        webhook_url: 飞书 Webhook 完整 URL
        message: 消息体字典
        secret: 可选签名密钥

    Returns:
        {"ok": True, "status_code": 200} 或 {"ok": False, "error": "..."}
    """
    payload: dict[str, Any] = dict(message)

    # 如果有 secret，添加签名
    if secret:
        timestamp, sign_value = sign(secret)
        payload["timestamp"] = timestamp
        payload["sign"] = sign_value

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                webhook_url,
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            result = resp.json() if resp.status_code == 200 else {}
            if resp.status_code == 200 and result.get("code") == 0:
                return {"ok": True, "status_code": resp.status_code}
            else:
                error_msg = result.get("msg", f"HTTP {resp.status_code}")
                logger.warning("飞书推送失败: %s", error_msg)
                return {"ok": False, "error": error_msg}
    except Exception as e:
        logger.exception("飞书推送异常: %s", e)
        return {"ok": False, "error": str(e)}
