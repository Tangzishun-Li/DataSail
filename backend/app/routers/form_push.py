"""表单推送配置 CRUD 端点（Run65 Phase 9 P9-1 + P9-2）。

支持渠道: wecom（企微）| feishu（飞书）
端点:
  POST   /api/forms/{id}/push-configs           — 创建推送配置
  GET    /api/forms/{id}/push-configs           — 列出推送配置
  PUT    /api/forms/{id}/push-configs/{cid}     — 更新
  DELETE /api/forms/{id}/push-configs/{cid}     — 删除
  POST   /api/forms/{id}/push-configs/{cid}/test — 发送测试消息
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..models.forms import Form
from ..models.form_push_config import FormPushConfig
from .deps import get_current_user, get_owned_or_404

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/forms", tags=["form-push"])

VALID_CHANNEL_TYPES = {"wecom", "feishu"}


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class PushConfigCreate(BaseModel):
    channel_type: str = Field(..., min_length=1, max_length=16)
    webhook_url: str = Field(..., min_length=1, max_length=512)
    secret: str | None = None


class PushConfigUpdate(BaseModel):
    webhook_url: str | None = Field(default=None, max_length=512)
    secret: str | None = None
    is_active: int | None = Field(default=None, ge=0, le=1)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/{form_id}/push-configs", status_code=201)
def create_push_config(
    form_id: int,
    body: PushConfigCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/push-configs — 创建推送配置。"""
    form = get_owned_or_404(db, Form, form_id, user)

    if body.channel_type not in VALID_CHANNEL_TYPES:
        raise HTTPException(
            422, f"不支持的 channel_type: {body.channel_type}，可选: {', '.join(VALID_CHANNEL_TYPES)}"
        )

    config = FormPushConfig(
        form_id=form.id,
        channel_type=body.channel_type,
        webhook_url=body.webhook_url,
        secret=body.secret,
        is_active=1,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return {
        "id": config.id,
        "form_id": config.form_id,
        "channel_type": config.channel_type,
        "webhook_url": config.webhook_url,
        "is_active": bool(config.is_active),
        "created_at": config.created_at.isoformat() if config.created_at else None,
    }


@router.get("/{form_id}/push-configs")
def list_push_configs(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/push-configs — 列出推送配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    configs = (
        db.query(FormPushConfig)
        .filter(FormPushConfig.form_id == form.id)
        .order_by(FormPushConfig.id)
        .all()
    )
    return {
        "items": [
            {
                "id": c.id,
                "channel_type": c.channel_type,
                "webhook_url": c.webhook_url,
                "is_active": bool(c.is_active),
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in configs
        ]
    }


@router.put("/{form_id}/push-configs/{config_id}")
def update_push_config(
    form_id: int,
    config_id: int,
    body: PushConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """PUT /api/forms/{id}/push-configs/{cid} — 更新推送配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    config = db.query(FormPushConfig).filter(
        FormPushConfig.id == config_id, FormPushConfig.form_id == form.id
    ).first()
    if not config:
        raise HTTPException(404, "推送配置不存在")

    if body.webhook_url is not None:
        config.webhook_url = body.webhook_url
    if body.secret is not None:
        config.secret = body.secret
    if body.is_active is not None:
        config.is_active = body.is_active
    config.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    db.refresh(config)
    return {
        "id": config.id,
        "channel_type": config.channel_type,
        "webhook_url": config.webhook_url,
        "is_active": bool(config.is_active),
    }


@router.delete("/{form_id}/push-configs/{config_id}", status_code=204)
def delete_push_config(
    form_id: int,
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/forms/{id}/push-configs/{cid} — 删除推送配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    config = db.query(FormPushConfig).filter(
        FormPushConfig.id == config_id, FormPushConfig.form_id == form.id
    ).first()
    if not config:
        raise HTTPException(404, "推送配置不存在")
    db.delete(config)
    db.commit()


@router.post("/{form_id}/push-configs/{config_id}/test")
async def test_push_config(
    form_id: int,
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/push-configs/{cid}/test — 发送测试消息。"""
    form = get_owned_or_404(db, Form, form_id, user)
    config = db.query(FormPushConfig).filter(
        FormPushConfig.id == config_id, FormPushConfig.form_id == form.id
    ).first()
    if not config:
        raise HTTPException(404, "推送配置不存在")

    if config.channel_type == "feishu":
        from ..services.feishu_push_service import build_feishu_card, send_feishu_webhook

        # 构造测试回复
        test_response = type("TestResponse", (), {
            "answers": {"name": "测试用户", "phone": "13800138000"},
            "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
            "id": 0,
        })()
        message = build_feishu_card(form, test_response)
        result = await send_feishu_webhook(config.webhook_url, message, config.secret)
    elif config.channel_type == "wecom":
        from ..services.wecom_push_service import build_form_response_card, send_wecom_webhook

        test_response = type("TestResponse", (), {
            "answers": {"name": "测试用户", "phone": "13800138000"},
            "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
            "id": 0,
        })()
        message = build_form_response_card(form, test_response)
        result = await send_wecom_webhook(config.webhook_url, message, config.secret)
    else:
        raise HTTPException(422, f"不支持的渠道: {config.channel_type}")

    return {
        "channel_type": config.channel_type,
        "ok": result.get("ok", False),
        "error": result.get("error"),
    }
