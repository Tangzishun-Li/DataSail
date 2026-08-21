"""企业微信推送服务（Run65 Phase 9 P9-1）。

- sign(secret, timestamp) → HMAC-SHA256 签名
- send_wecom_webhook(webhook_url, secret, message) → 调用企微 API
- build_form_response_card(form, response, share_token) → 构建 markdown 消息体
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from typing import Any
from urllib import request as urllib_request

logger = logging.getLogger(__name__)

WECOM_WEBHOOK_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"


def sign(secret: str, timestamp: int) -> str:
    """HMAC-SHA256 签名：secret + "\\n" + timestamp，Base64 编码。

    企微机器人签名算法：将 secret + "\\n" + timestamp 用 HMAC-SHA256
    签名后 Base64 编码。
    """
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def send_wecom_webhook(
    webhook_url: str,
    message: dict[str, Any],
    secret: str | None = None,
) -> dict[str, Any]:
    """发送消息到企业微信 Webhook。

    Args:
        webhook_url: Webhook 地址（可含 query 参数 key=...）。
        message: 消息体（如 {"msgtype": "markdown", "markdown": {"content": "..."}}）。
        secret: 可选签名密钥。

    Returns:
        企微 API 响应 JSON。

    Raises:
        Exception: 网络/HTTP 错误。
    """
    url = webhook_url
    if secret:
        ts = int(time.time())
        sig = sign(secret, ts)
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts}&sign={sig}"

    payload = message

    import json as _json
    data = _json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib_request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib_request.urlopen(req, timeout=10) as resp:
        import json as _json2
        return _json2.loads(resp.read().decode("utf-8"))


def build_form_response_card(
    form: Any,
    response: Any,
    share_token: str | None = None,
) -> dict[str, Any]:
    """构建企业微信 markdown 消息体。

    消息格式（参考任务 spec）：
        📋 **新表单回复**
        > 表单: {form.title}
        > 提交时间: {created_at}
        ---
        {field_label}: {answer_value}
        ...
        > 回复ID: {response.id}
    """
    fields = (form.definition or {}).get("fields") or []
    # field_id → label 映射
    label_map = {f["id"]: f.get("label", f["id"]) for f in fields if f.get("id")}

    answers = response.answers if isinstance(response.answers, dict) else {}

    lines = [
        "📋 **新表单回复**",
        f"> 表单: {form.title}",
        f"> 提交时间: {response.created_at.strftime('%Y-%m-%d %H:%M:%S') if response.created_at else '未知'}",
        "---",
    ]

    for field_id, value in answers.items():
        label = label_map.get(field_id, field_id)
        # 列表值用逗号连接
        if isinstance(value, list):
            display = ", ".join(str(v) for v in value)
        elif isinstance(value, dict):
            # address 等复合类型
            display = ", ".join(f"{k}: {v}" for k, v in value.items() if v)
        else:
            display = str(value) if value is not None else ""
        lines.append(f"**{label}**: {display}")

    lines.append("---")
    lines.append(f"> 回复ID: {response.id}")

    content = "\n".join(lines)
    return {
        "msgtype": "markdown",
        "markdown": {"content": content},
    }


def _notify_push_configs(
    form_id: int,
    response: Any,
    share_token: str | None,
    db: Any,
) -> None:
    """内部函数：遍历表单的活跃推送配置，异步发送通知。

    在 form_public.py 的 submit_response 保存回复成功后调用。
    仅处理 channel_type='wecom'（P9-1），后续 P9-2 加 feishu。
    发送失败只记日志，不影响回复提交。
    """
    from ..models.form_push_config import FormPushConfig  # noqa: F811

    configs = (
        db.query(FormPushConfig)
        .filter(
            FormPushConfig.form_id == form_id,
            FormPushConfig.is_active == True,  # noqa: E712
            FormPushConfig.channel_type == "wecom",
        )
        .all()
    )

    if not configs:
        return

    from ..models.forms import Form
    form = db.get(Form, form_id)
    if not form:
        return

    for cfg in configs:
        try:
            msg = build_form_response_card(form, response, share_token)
            send_wecom_webhook(cfg.webhook_url, msg, cfg.secret)
            logger.info(
                "wecom push sent: form_id=%d response_id=%d config_id=%d",
                form_id, response.id, cfg.id,
            )
        except Exception:
            logger.exception(
                "wecom push failed: form_id=%d response_id=%d config_id=%d",
                form_id, response.id, cfg.id,
            )
