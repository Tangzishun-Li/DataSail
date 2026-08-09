"""SSE 实时事件流（I1）：GET /api/events。

登录态鉴权（EventSource 无法自定义请求头，token 支持查询参数 ?token= 兜底）；
连接建立后先按 Last-Event-ID 从环形缓冲增量补发，再进入实时推送；
每 25s 无事件时发一条 `: ping` 注释心跳保活（穿透代理/负载均衡的空闲超时）。
"""
from __future__ import annotations

import asyncio
from typing import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..events import _visible, format_sse, replay_after, subscribe, unsubscribe
from ..models import User
from ..security import decode_token

router = APIRouter(prefix="/api/events", tags=["events"])

# 心跳间隔：25s 无事件发 `: ping` 注释保持连接存活
HEARTBEAT_SECONDS = 25


def get_sse_user(request: Request, db: Session = Depends(get_db)) -> User:
    """SSE 端点鉴权：Authorization 头或 ?token= 查询参数（EventSource 场景）。"""
    authorization = request.headers.get("authorization", "")
    token = (
        authorization[7:]
        if authorization.startswith("Bearer ")
        else request.query_params.get("token", "")
    )
    if not token:
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    payload = decode_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    user = db.get(User, int(payload["sub"]))
    if not user:
        raise HTTPException(status_code=401, detail="用户不存在")
    if not user.is_active:
        raise HTTPException(status_code=401, detail="账号已被禁用")
    return user


@router.get("")
async def stream_events(request: Request, user: User = Depends(get_sse_user)):
    """SSE 事件流：run.completed / run.failed / notification.created。

    - id: 全局自增 seq（last-event-id 续传语义，断线重连按增量补发）
    - 事件归属：本人可见；管理员额外可见全部运行事件（与 /api/runs 口径一致）
    """
    last_id: int | None = None
    raw = request.headers.get("last-event-id") or request.query_params.get(
        "last_event_id"
    )
    if raw and raw.isdigit():
        last_id = int(raw)

    async def gen() -> AsyncGenerator[str, None]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue()
        sub_id, cutoff = subscribe(loop, queue)
        try:
            # 增量补发：last-event-id 之后（订阅截止 seq 内）的可见事件
            for ev in replay_after(
                last_id, cutoff=cutoff, user_id=user.id, is_admin=user.is_admin
            ):
                yield format_sse(ev)
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"  # 心跳注释：不触发事件，仅保活
                    continue
                # 实时投递同样按可见性过滤（与补发口径一致，防他人事件漏进队列）
                if not _visible(ev, user.id, user.is_admin):
                    continue
                yield format_sse(ev)
        finally:
            unsubscribe(sub_id)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # 关掉 nginx 等反向代理的响应缓冲，保证事件即时到达浏览器
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
