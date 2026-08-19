"""SSE 事件总线（I1）：运行完成/失败 + 站内通知的实时推送通道。

设计要点：
- 全局内存环形缓冲（最近 100 条，带全局自增 seq）——客户端断线重连后
  按 last-event-id 从缓冲增量补发，不依赖任何外部存储；
- 订阅者模型：每个 SSE 连接注册一个 asyncio.Queue，publish 在锁内
  同时写缓冲 + 用 loop.call_soon_threadsafe 投递（publish 可能来自
  任意线程：同步端点线程池 / scheduler 独立线程）；
- subscribe 在锁内返回「缓冲截止 seq」：<= cutoff 的事件走 replay 补发，
  > cutoff 的事件走队列，两者原子衔接，保证事件不重不漏；
- publish 任何异常都不外抛——事件总线故障不得影响业务主流程。

事件类型：
- run.started：start_run 落库后发布（status=running，监控页即时显示「运行中」行）
- run.completed / run.failed / run.cancelled：record_run 写终态后发布
  （status=ok → completed；cancelled → cancelled；其余含 rate_limited → failed）
- notification.created：notify.create_notification 写入后发布

可见性：事件按 user_id 投递；管理员额外可见全部运行事件（与 /api/runs
全量可见口径一致），通知仍仅本人（管理员也不例外，与 /api/notifications 一致）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any

from .models import Flow, FlowRun, Notification

logger = logging.getLogger(__name__)

# 环形缓冲容量：断线重连增量补发的回溯窗口
BUFFER_MAX = 100

_lock = threading.Lock()
_buffer: deque[dict[str, Any]] = deque(maxlen=BUFFER_MAX)
_next_seq = 1
_next_sub_id = 1
_subscribers: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = {}


def reset() -> None:
    """清空缓冲与订阅者（测试隔离用；生产不调用）。"""
    global _next_seq, _next_sub_id
    with _lock:
        _buffer.clear()
        _next_seq = 1
        _next_sub_id = 1
        _subscribers.clear()


def publish(event_type: str, *, user_id: int | None, data: dict) -> int | None:
    """发布一条事件：写环形缓冲 + 投递到所有订阅队列。线程安全，从不抛异常。

    返回事件 seq（供测试断言）；失败返回 None。
    """
    global _next_seq
    event = {
        "seq": None,
        "type": event_type,
        "user_id": user_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    try:
        with _lock:
            event["seq"] = _next_seq
            _next_seq += 1
            _buffer.append(event)
            for loop, queue in list(_subscribers.values()):
                try:
                    loop.call_soon_threadsafe(queue.put_nowait, event)
                except RuntimeError:
                    pass  # 事件循环已关闭（进程退出中），事件仍留在缓冲
        return event["seq"]
    except Exception:  # noqa: BLE001
        logger.exception("sse publish failed type=%s", event_type)
        return None


def subscribe(loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> tuple[int, int]:
    """注册订阅者，返回 (订阅 id, 缓冲截止 seq)。

    截止 seq 与订阅在同一把锁内原子确定：<= cutoff 的事件由 replay 补发、
    > cutoff 的事件走队列投递，publish 同样持锁，因此任意事件要么被 replay
    覆盖要么被队列投递，且不会两者兼得。
    """
    global _next_sub_id
    with _lock:
        sub_id = _next_sub_id
        _next_sub_id += 1
        _subscribers[sub_id] = (loop, queue)
        cutoff = _next_seq - 1
    return sub_id, cutoff


def unsubscribe(sub_id: int) -> None:
    """注销订阅者（流结束 / 客户端断开时由生成器 finally 调用）。"""
    with _lock:
        _subscribers.pop(sub_id, None)


def _visible(event: dict, user_id: int, is_admin: bool) -> bool:
    """事件对当前用户是否可见：本人事件全可见；管理员额外可见全部运行事件和表单回复事件。"""
    if event["user_id"] == user_id:
        return True
    if is_admin:
        # 管理员可见全部运行事件 + 全部表单回复事件
        return event["type"].startswith("run.") or event["type"].startswith("form_response.")
    return False


def replay_after(
    last_id: int | None, *, cutoff: int, user_id: int, is_admin: bool
) -> list[dict]:
    """从环形缓冲取 last_id 之后（<= cutoff）的可见事件，按 seq 升序。"""
    with _lock:
        events = [
            e for e in _buffer if e["seq"] > (last_id or 0) and e["seq"] <= cutoff
        ]
    return [e for e in events if _visible(e, user_id, is_admin)]


def format_sse(event: dict) -> str:
    """SSE 文本块：id + data（data 为 JSON，中文不转义）。

    注意：不发送 `event:` 行——命名事件在浏览器端派发为自定义事件，
    EventSource.onmessage 只收默认 message 类型；类型信息已在 payload.type
    里，统一走 onmessage 最省事且不会被漏收。
    """
    payload = {
        "seq": event["seq"],
        "type": event["type"],
        "created_at": event["created_at"],
        "data": event["data"],
    }
    return f"id: {event['seq']}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def publish_run(db, run: FlowRun) -> int | None:
    """运行历史落库后发布事件（L2 起含运行中/已取消）：

    - status='running'  → run.started（start_run 落库后发布，监控页即时显示「运行中」行）
    - status='ok'       → run.completed
    - status='cancelled'→ run.cancelled（用户主动取消，与执行失败区分）
    - 其余（error/rate_limited 等）→ run.failed

    事件归属 = 流程 owner（管理员在订阅端额外可见全部运行事件）；
    流程已删除 / 未关联时 owner 为 None，仅管理员可见。
    """
    owner_id = None
    flow_name = ""
    if run.flow_id is not None:
        flow = db.get(Flow, run.flow_id)
        if flow is not None:
            owner_id = flow.owner_id
            flow_name = flow.name
    data = {
        "run_id": run.id,
        "flow_id": run.flow_id,
        "flow_name": flow_name,
        "version": run.version,
        "source": run.source,
        "status": run.status,
        "duration_ms": run.duration_ms,
        "error": (run.error or "")[:500],
        "row_count": run.row_count,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
    if run.status == "ok":
        etype = "run.completed"
    elif run.status == "cancelled":
        etype = "run.cancelled"
    elif run.status == "running":
        etype = "run.started"
    else:
        etype = "run.failed"
    return publish(etype, user_id=owner_id, data=data)


def publish_notification(n: Notification) -> int | None:
    """通知写入后发布 notification.created（payload 与 /api/notifications 行同构）。"""
    data = {
        "id": n.id,
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "flow_id": n.flow_id,
        "schedule_id": n.schedule_id,
        "read": n.read_at is not None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }
    return publish("notification.created", user_id=n.user_id, data=data)


def publish_form_response(form_id: int, form_owner_id: int | None, response) -> int | None:
    """表单回复提交后发布 form_response.created（管理端实时推送）。

    事件归属 = 表单 owner_id（管理员在订阅端额外可见全部事件）。
    response 是 FormResponse ORM 实例。
    """
    from .models.forms import FormResponse  # noqa: F811 — avoid circular at module level
    data = {
        "response_id": response.id,
        "form_id": form_id,
        "answers": response.answers if isinstance(response.answers, dict) else {},
        "status": response.status,
        "created_at": response.created_at.isoformat() if hasattr(response, 'created_at') and response.created_at else None,
    }
    return publish("form_response.created", user_id=form_owner_id, data=data)
