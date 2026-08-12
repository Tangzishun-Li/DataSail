"""限流器：优先 Redis，无 Redis 时降级为进程内滑动窗口。"""
from __future__ import annotations

import time
from collections import defaultdict, deque

import redis

from .config import settings

_redis_client: redis.Redis | None = None


def _get_redis() -> redis.Redis | None:
    global _redis_client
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
    """检查是否超限。返回 (允许?, 剩余额度)。"""
    if limit_per_minute <= 0:
        return True, -1
    rc = _get_redis()
    if rc is not None:
        try:
            pipe = rc.pipeline()
            now = int(time.time())
            bucket = f"ds:rl:{key}:{now // 60}"
            pipe.incr(bucket)
            pipe.expire(bucket, 120)
            count = pipe.execute()[0]
            return (count <= limit_per_minute, max(0, limit_per_minute - count))
        except Exception:  # noqa: BLE001
            pass  # Redis 抖动时降级内存
    # 内存滑动窗口
    now = time.time()
    dq = _mem[key]
    while dq and now - dq[0] > 60:
        dq.popleft()
    if len(dq) >= limit_per_minute:
        return False, 0
    dq.append(now)
    return True, limit_per_minute - len(dq)


def reset_rate_limits() -> None:
    """清空内存限流/节流计数（测试隔离用；生产不调用）。

    内存通道的滑动窗口跨测试累积会污染断言（如审计节流同 key+flow 每分钟
    1 条的上限语义），各测试间清理一次。Redis 计数器带 120s TTL 自过期，
    无需（也不应）在生产清理。
    """
    _mem.clear()
    _mem_lock_holder.clear()
