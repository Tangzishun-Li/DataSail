"""管理端全局配置（Q1 告警推送通道）：GET/PATCH /api/admin/alert-config。

设计取舍（任务约定「由你定并写明」）：
- 告警推送是全局配置，归管理端（require_admin），普通用户 403；不做资源归属。
- 持久化到 app_settings KV 表（DB 值 > env 默认值），管理端保存免重启生效；
  env（DATASAIL_ALERT_*）仍是最小部署路径（docker-compose 注入即用）。
- GET 只回「脱敏」URL（掩盖 query 参数——企微 key / 钉钉 access_token 都在
  query 里），不回显明文 token：管理端能看到配置了哪个通道、指向哪个主机，
  但页面/日志/审计都不会暴露完整凭据。要改/清空就重新输入（与密码框同理）。
- PATCH 字段全可选：缺省 = 不改；非空 = 写入；空串 = 删除行（恢复 env 值，
  未设 env 即关闭该通道）。审计只记通道名 + 脱敏值，明文 URL 不落审计。
"""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import RESOURCE_ALERT_CONFIG, client_ip, write_audit
from ..db import get_db
from ..models import AppSetting, User
from ..notify import ALERT_CHANNELS, effective_alert_urls
from .deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])


class AlertConfigIn(BaseModel):
    """PATCH 入参：各通道 URL 全可选。缺省不改；空串 = 清除（恢复 env 值）。"""

    alert_webhook_url: str | None = Field(default=None, max_length=1024)
    alert_wecom_webhook_url: str | None = Field(default=None, max_length=1024)
    alert_dingtalk_webhook_url: str | None = Field(default=None, max_length=1024)
    alert_feishu_webhook_url: str | None = Field(default=None, max_length=1024)


def _mask_url(url: str) -> str:
    """脱敏 Webhook URL：保留 scheme://host/path，掩盖 query（token 所在）。"""
    url = (url or "").strip()
    if not url:
        return ""
    try:
        u = urlsplit(url)
        head = f"{u.scheme}://{u.netloc}{u.path}" if u.scheme else url.split("?")[0]
    except ValueError:
        return "已配置"
    if u.query:
        return f"{head}?****"
    # 无 query 时路径尾部也可能带 token：保留目录，掩盖最后一段
    parts = head.rsplit("/", 1)
    return f"{parts[0]}/****" if len(parts) == 2 else f"{head}/****"


def _config_out(db: Session) -> dict:
    """GET/PATCH 统一响应：每通道 {configured, masked}。"""
    urls = effective_alert_urls(db)
    return {
        key: {"configured": bool(urls[key].strip()), "masked": _mask_url(urls[key])}
        for key in ALERT_CHANNELS
    }


@router.get("/alert-config")
def get_alert_config(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """读取告警推送通道配置（脱敏）。仅管理员。"""
    return _config_out(db)


@router.patch("/alert-config")
def patch_alert_config(
    body: AlertConfigIn,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """保存告警推送通道配置。仅管理员；写审计（通道名 + 脱敏值，不含明文）。"""
    changed: dict[str, str] = {}
    for key in ALERT_CHANNELS:
        value = getattr(body, key)
        if value is None:
            continue  # 未提交该字段 = 不改
        value = value.strip()
        row = db.get(AppSetting, key)
        if not value:
            # 清空 = 删除行 → 回落 env（未设 env 即关闭）
            if row is not None:
                db.delete(row)
                changed[key] = ""
        else:
            if not (value.startswith("http://") or value.startswith("https://")):
                raise HTTPException(status_code=422, detail=f"{ALERT_CHANNELS[key]} URL 需以 http(s):// 开头")
            if row is None:
                db.add(AppSetting(key=key, value=value))
            else:
                row.value = value
            changed[key] = value
    if changed:
        write_audit(
            db, admin, "update", RESOURCE_ALERT_CONFIG, None,
            {"channels": {k: _mask_url(v) for k, v in changed.items()}},
            ip=client_ip(request),
        )
        db.commit()
    return _config_out(db)
