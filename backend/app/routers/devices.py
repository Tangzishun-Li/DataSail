"""我的设备（orgspace P3-I）：GET/DELETE /api/me/devices。

契约依据 docs/iterations/orgspace/00-完整架构设计.md §6：
「/api/me/devices | GET/DELETE | 登录 | 现有 sessions 接口扩展 device 标签」——
即设备 = 登录会话（UserSession 行），本路由是 auth.py 会话端点的设备视角薄封装：
解析 user_agent 出「iPhone · Chrome」式人话标签直接展示，支持单独下线某台设备
（DELETE 删会话行，token 立即失效；当前设备自下线沿用 /sessions/{id}/revoke 语义）。

org_id 语义说明：个人空间改动 org_id=NULL，设备管理属用户级数据、不挂组织，
故本端点不受 X-Org-Id 影响。鉴权/审计与 auth.py 会话端点同口径。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import RESOURCE_AUTH, client_ip, write_audit
from ..db import get_db
from ..models import User, UserSession
from .auth import _current_session_id  # 当前请求 token 的 sid（与活跃会话列表同口径）
from .deps import get_current_user

router = APIRouter(prefix="/api/me", tags=["me"])

# 已知浏览器 UA 关键字 → 展示名（顺序敏感：Edg 必须先于 Chrome 判断，Cronologia 无关但 Edge UA 同时含两者）
_BROWSER_RULES: list[tuple[str, str]] = [
    ("Edg", "Edge"),
    ("OPR", "Opera"),
    ("Firefox", "Firefox"),
    ("Chrome", "Chrome"),
    ("Safari", "Safari"),
]

# 已知客户端 UA 关键字 → 展示名（DataSail 自有端优先）
_APP_RULES: list[tuple[str, str]] = [
    ("DataSail-Tauri", "DataSail 桌面"),
    ("DataSail-RN", "DataSail App"),
]


def parse_device_label(user_agent: str) -> tuple[str, str]:
    """UA → (device_type, browser) 人话标签。

    device_type ∈ {手机/平板/桌面/未知设备}；browser 取已知关键字，未识别给「未知浏览器」。
    解析失败不抛错（历史会话行可能存空串）——返回「未知设备」，展示层兜底。
    """
    ua = (user_agent or "").strip()
    if not ua:
        return "未知设备", "未知应用"
    low = ua.lower()
    if "iphone" in low or "android" in low and "mobile" in low:
        device = "手机"
    elif "ipad" in low or "tablet" in low or "android" in low:
        device = "平板"
    else:
        device = "桌面"
    for key, name in _APP_RULES:
        if key.lower() in low:
            return device, name
    for key, name in _BROWSER_RULES:
        if key.lower() in low:
            return device, name
    return device, "未知浏览器"


def _device_out(row: UserSession, current_sid: int | None) -> dict:
    device_type, browser = parse_device_label(row.user_agent)
    return {
        "id": row.id,
        "ip": row.ip,
        "user_agent": row.user_agent,
        "device_type": device_type,
        "browser": browser,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        "current": (row.id == current_sid),
    }


@router.get("/devices")
def list_my_devices(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """我的在线设备：全部登录会话 + UA 解析出的设备标签（§8 特色 4：「iPhone · 上海」式标签）。"""
    current_sid = _current_session_id(request)
    rows = (
        db.query(UserSession)
        .filter(UserSession.user_id == user.id)
        .order_by(UserSession.last_seen_at.desc())
        .all()
    )
    return {"devices": [_device_out(r, current_sid) for r in rows]}


@router.delete("/devices/{session_id}")
def take_my_device_offline(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """单独下线一台设备：删对应会话行，该设备 token 立即失效。

    只能下线自己的设备（越权/不存在统一 404）；含当前设备自下线场景（前端由 401 兜底跳登录）；
    审计 action=device_offline 与 session_revoke 区分来源。
    """
    row = (
        db.query(UserSession)
        .filter(UserSession.id == session_id, UserSession.user_id == user.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="设备不存在")
    device_type, browser = parse_device_label(row.user_agent)
    db.delete(row)
    write_audit(
        db, user, "device_offline", RESOURCE_AUTH,
        resource_id=session_id,
        detail={"username": user.username, "session_id": session_id, "device": f"{device_type} · {browser}"},
        ip=client_ip(request),
    )
    db.commit()
    return {"ok": True}
