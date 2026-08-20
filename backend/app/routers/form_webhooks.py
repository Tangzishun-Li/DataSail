"""表单 Webhook 回调 CRUD 路由（P5-4）。

- POST   /api/forms/{id}/webhooks          — 创建 webhook 配置
- GET    /api/forms/{id}/webhooks           — 列出该表单所有 webhook
- PUT    /api/forms/{id}/webhooks/{wh_id}   — 更新
- DELETE /api/forms/{id}/webhooks/{wh_id}   — 删除
- POST   /api/forms/{id}/webhooks/{wh_id}/test — 测试发送
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, User, WebhookConfig
from ..security import encrypt_secret
from .deps import get_current_user, get_owned_or_404
from ..services.webhook_service import fire_webhook

router = APIRouter(tags=["form-webhooks"])
logger = logging.getLogger(__name__)

# ── 请求模型 ──


class WebhookConfigCreate(BaseModel):
    url: str
    method: str = "POST"
    headers: dict[str, str] | None = None
    secret: str | None = None  # 明文，落库前加密
    enabled: bool = True
    retry_count: int = 3


class WebhookConfigUpdate(BaseModel):
    url: str | None = None
    method: str | None = None
    headers: dict[str, str] | None = None
    secret: str | None = None
    enabled: bool | None = None
    retry_count: int | None = None


# ── 辅助函数 ──


def _row(w: WebhookConfig) -> dict[str, Any]:
    return {
        "id": w.id,
        "form_id": w.form_id,
        "url": w.url,
        "method": w.method,
        "headers": w.headers or {},
        "secret_configured": w.secret_enc is not None,
        "secret_prefix": w.secret_prefix,
        "enabled": w.enabled,
        "retry_count": w.retry_count,
        "created_at": w.created_at.isoformat() if w.created_at else None,
        "updated_at": w.updated_at.isoformat() if w.updated_at else None,
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── CRUD 端点 ──


@router.post("/api/forms/{form_id}/webhooks", status_code=201)
def create_webhook(
    form_id: int,
    body: WebhookConfigCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """创建表单 webhook 回调配置。"""
    form = get_owned_or_404(db, Form, form_id, user)

    # URL 基础校验
    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="URL 必须以 http:// 或 https:// 开头")
    if len(url) > 1024:
        raise HTTPException(status_code=422, detail="URL 过长（最多 1024 字符）")

    # method 校验
    method = body.method.upper()
    if method not in ("POST", "PUT", "PATCH"):
        raise HTTPException(status_code=422, detail="method 只支持 POST/PUT/PATCH")

    # retry_count 校验
    if not (0 <= body.retry_count <= 10):
        raise HTTPException(status_code=422, detail="retry_count 范围 0~10")

    secret_enc = None
    secret_prefix = None
    if body.secret:
        secret_enc = encrypt_secret(body.secret)
        secret_prefix = body.secret[:6]

    wh = WebhookConfig(
        form_id=form.id,
        url=url,
        method=method,
        headers=body.headers or {},
        secret_enc=secret_enc,
        secret_prefix=secret_prefix,
        enabled=body.enabled,
        retry_count=body.retry_count,
    )
    db.add(wh)
    db.commit()
    db.refresh(wh)

    resp = _row(wh)
    if body.secret:
        resp["secret"] = body.secret  # 明文仅返回一次
    return resp


@router.get("/api/forms/{form_id}/webhooks")
def list_webhooks(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列出该表单所有 webhook 配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    items = (
        db.query(WebhookConfig)
        .filter(WebhookConfig.form_id == form.id)
        .order_by(WebhookConfig.created_at.desc())
        .all()
    )
    return {"items": [_row(w) for w in items]}


@router.put("/api/forms/{form_id}/webhooks/{wh_id}")
def update_webhook(
    form_id: int,
    wh_id: int,
    body: WebhookConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """更新表单 webhook 配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    wh = db.query(WebhookConfig).filter(
        WebhookConfig.id == wh_id, WebhookConfig.form_id == form.id
    ).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Webhook 配置不存在")

    if body.url is not None:
        url = body.url.strip()
        if not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="URL 必须以 http:// 或 https:// 开头")
        if len(url) > 1024:
            raise HTTPException(status_code=422, detail="URL 过长（最多 1024 字符）")
        wh.url = url

    if body.method is not None:
        method = body.method.upper()
        if method not in ("POST", "PUT", "PATCH"):
            raise HTTPException(status_code=422, detail="method 只支持 POST/PUT/PATCH")
        wh.method = method

    if body.headers is not None:
        wh.headers = body.headers

    if body.secret is not None:
        if body.secret:
            wh.secret_enc = encrypt_secret(body.secret)
            wh.secret_prefix = body.secret[:6]
        else:
            wh.secret_enc = None
            wh.secret_prefix = None

    if body.enabled is not None:
        wh.enabled = body.enabled

    if body.retry_count is not None:
        if not (0 <= body.retry_count <= 10):
            raise HTTPException(status_code=422, detail="retry_count 范围 0~10")
        wh.retry_count = body.retry_count

    wh.updated_at = _now()
    db.commit()
    db.refresh(wh)
    return _row(wh)


@router.delete("/api/forms/{form_id}/webhooks/{wh_id}", status_code=204)
def delete_webhook(
    form_id: int,
    wh_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """删除表单 webhook 配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    wh = db.query(WebhookConfig).filter(
        WebhookConfig.id == wh_id, WebhookConfig.form_id == form.id
    ).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Webhook 配置不存在")
    db.delete(wh)
    db.commit()


@router.post("/api/forms/{form_id}/webhooks/{wh_id}/test")
def test_webhook(
    form_id: int,
    wh_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """测试发送一个测试 payload 到 webhook URL。"""
    form = get_owned_or_404(db, Form, form_id, user)
    wh = db.query(WebhookConfig).filter(
        WebhookConfig.id == wh_id, WebhookConfig.form_id == form.id
    ).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Webhook 配置不存在")

    test_payload = {
        "event": "form.webhook.test",
        "form_id": form.id,
        "form_title": form.title,
        "timestamp": _now().isoformat(),
        "data": {"message": "这是一条测试消息，来自 DataSail 表单 Webhook"},
    }

    # 同步执行测试（用户需要看到结果）
    result = fire_webhook(
        config_url=wh.url,
        config_method=wh.method,
        config_headers=wh.headers,
        config_secret_enc=wh.secret_enc,
        config_retry_count=0,  # 测试不重试
        payload=test_payload,
    )
    return result
