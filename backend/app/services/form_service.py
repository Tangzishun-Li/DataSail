"""表单推送服务（Run65 Phase 9 P9-1 + P9-2）。

_notify_push_configs: 表单回复保存后异步触发推送通知。
支持渠道: wecom（企微）| feishu（飞书），各走各的服务。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from ..models.forms import Form, FormResponse
    from ..models.form_push_config import FormPushConfig

logger = logging.getLogger(__name__)


async def _notify_push_configs(
    form_id: int,
    response: "FormResponse",
    db: Session,
    share_token: str | None = None,
) -> None:
    """表单回复保存后异步触发推送通知。

    查询该表单所有 is_active=1 的推送配置，按 channel_type 分发到
    对应的推送服务。任何推送失败不影响回复提交。
    """
    from ..models.forms import Form
    from ..models.form_push_config import FormPushConfig

    configs = (
        db.query(FormPushConfig)
        .filter(
            FormPushConfig.form_id == form_id,
            FormPushConfig.is_active == 1,  # noqa: E712
        )
        .all()
    )

    if not configs:
        return

    form = db.get(Form, form_id)
    if not form:
        logger.warning("推送通知: 表单 %d 不存在", form_id)
        return

    for config in configs:
        try:
            if config.channel_type == "feishu":
                await _send_feishu(form, response, config, share_token)
            elif config.channel_type == "wecom":
                await _send_wecom(form, response, config, share_token)
            else:
                logger.warning("推送通知: 未知渠道 %s (config_id=%d)", config.channel_type, config.id)
        except Exception:
            logger.exception(
                "推送通知失败: form_id=%d, config_id=%d, channel=%s",
                form_id, config.id, config.channel_type,
            )


async def _send_feishu(
    form: "Form",
    response: "FormResponse",
    config: "FormPushConfig",
    share_token: str | None,
) -> None:
    """飞书渠道推送。"""
    from .feishu_push_service import build_feishu_card, send_feishu_webhook

    message = build_feishu_card(form, response, share_token)
    result = await send_feishu_webhook(config.webhook_url, message, config.secret)
    if not result.get("ok"):
        logger.warning(
            "飞书推送失败: form_id=%d, config_id=%d, error=%s",
            form.id, config.id, result.get("error"),
        )


async def _send_wecom(
    form: "Form",
    response: "FormResponse",
    config: "FormPushConfig",
    share_token: str | None,
) -> None:
    """企微渠道推送。"""
    from .wecom_push_service import build_form_response_card, send_wecom_webhook

    message = build_form_response_card(form, response, share_token)
    result = await send_wecom_webhook(config.webhook_url, message, config.secret)
    if not result.get("ok"):
        logger.warning(
            "企微推送失败: form_id=%d, config_id=%d, error=%s",
            form.id, config.id, result.get("error"),
        )
