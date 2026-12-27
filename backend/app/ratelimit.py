"""限流器：优先 Redis，无 Redis 时降级为进程内滑动窗口。"""
from __future__ import annotations

import math
import time
from collections import defaultdict, deque

import redis

from .config import settings

_redis_client: redis.Redis | None = None


def _get_redis() -> redis.Redis | None:
    global _redis_client
    if not settings.redis_url:
        return None  # 本地预览和测试可明确使用进程内计数，无需每次请求都探测 Redis。
    if _redis_client is not None:
        return _redis_client
    try:
        _redis_client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1)
        _redis_client.ping()
        return _redis_client
    except Exception:  # noqa: BLE001
        _redis_client = None
        return None


# 内存降级：key -> deque[timestamp]
_mem: dict[str, deque[float]] = defaultdict(deque)
_mem_lock_holder: dict[str, float] = {}


def check_rate_limit(key: str, limit_per_minute: int) -> tuple[bool, int]:
    """检查是否超限。返回 (允许?, 剩余额度)。兼容包装，见 check_rate_limit_full。"""
    allowed, remaining, _ = check_rate_limit_full(key, limit_per_minute)
    return allowed, remaining


def check_rate_limit_full(key: str, limit_per_minute: int) -> tuple[bool, int, int]:
    """检查是否超限。返回 (允许?, 剩余额度, 窗口剩余秒数)。

    retry_after：当前限流窗口剩余的秒数（≥1），供 429 响应头 Retry-After 使用
    （调用方应在 allowed=False 时读取；allowed=True 时无意义，返回 0）。
    - Redis 通道：计数按分钟桶（now//60），桶在下一分钟边界重置，
      retry_after = 60 - (now % 60)（范围 1..60）。
    - 内存滑动窗口：超限时最早一次计数在 dq[0]+60 过期腾出位置，
      retry_after = ceil(dq[0] + 60 - now)，至少 1 秒。
    """
    if limit_per_minute <= 0:
        return True, -1, 0
    rc = _get_redis()
    if rc is not None:
        try:
            pipe = rc.pipeline()
            now = int(time.time())
            bucket = f"ds:rl:{key}:{now // 60}"
            pipe.incr(bucket)
            pipe.expire(bucket, 120)
            count = pipe.execute()[0]
            retry_after = 60 - (now % 60) or 1
            return (count <= limit_per_minute, max(0, limit_per_minute - count), retry_after)
        except Exception:  # noqa: BLE001
            pass  # Redis 抖动时降级内存
    # 内存滑动窗口
    now = time.time()
    dq = _mem[key]
    while dq and now - dq[0] > 60:
        dq.popleft()
    if len(dq) >= limit_per_minute:
        return False, 0, max(1, math.ceil(dq[0] + 60 - now))
    dq.append(now)
    return True, limit_per_minute - len(dq), 0


def peek_rate_limit(key: str, limit_per_minute: int) -> int:
    """查看当前剩余额度（不消耗计数）。

    供拒绝路径回显 X-RateLimit-Remaining 使用（如来源 IP 白名单拒绝——
    拒绝发生在限流计数前，不能为回显而消耗额度）。limit<=0 返回 -1（不限流）。
    """
    if limit_per_minute <= 0:
        return -1
    rc = _get_redis()
    if rc is not None:
        try:
            bucket = f"ds:rl:{key}:{int(time.time()) // 60}"
            count = rc.get(bucket)
            return max(0, limit_per_minute - int(count or 0))
        except Exception:  # noqa: BLE001
            pass  # Redis 抖动时降级内存
    now = time.time()
    dq = _mem[key]
    while dq and now - dq[0] > 60:
        dq.popleft()
    return max(0, limit_per_minute - len(dq))


def reset_rate_limits() -> None:
    """清空内存限流/节流计数（测试隔离用；生产不调用）。

    内存通道的滑动窗口跨测试累积会污染断言（如审计节流同 key+flow 每分钟
    1 条的上限语义），各测试间清理一次。Redis 计数器带 120s TTL 自过期，
    无需（也不应）在生产清理。
    """
    _mem.clear()
    _mem_lock_holder.clear()
