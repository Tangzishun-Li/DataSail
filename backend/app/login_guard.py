"""登录失败锁定（W9 安全加固）：暴力破解防护。

双维度独立计数，任一维度达到阈值即锁定 15 分钟：
- 同账号 5 次失败（账号维度）——成功登录即清零；
- 同 IP 20 次失败（IP 维度）——防止同源换号继续爆破，不因单账号成功而清零。

存储优先 Redis（复用 ratelimit._get_redis，key 带 TTL 自动过期恢复）；
Redis 不可用时降级为进程内字典（惰性过期 + 容量上限清理，防内存泄漏）。
"""

from __future__ import annotations

import time

from .ratelimit import _get_redis

# 锁定参数
USER_MAX_FAILS = 5      # 同账号失败上限
IP_MAX_FAILS = 20       # 同 IP 失败上限
LOCK_SECONDS = 15 * 60  # 锁定窗口（15 分钟）

# 内存降级：key -> [失败次数, 窗口起点时间戳]
_mem: dict[str, list[float]] = {}
_MEM_MAX_ENTRIES = 10_000  # 容量上限：超限时先清过期条目再写入，防内存泄漏


def _key_user(username: str) -> str:
    return f"ds:login:user:{username}"


def _key_ip(ip: str) -> str:
    return f"ds:login:ip:{ip}"


def _mem_cleanup(now: float) -> None:
    """容量超限时全量清理过期条目；单 key 的过期在读写路径上惰性处理。"""
    if len(_mem) < _MEM_MAX_ENTRIES:
        return
    expired = [k for k, (_, start) in _mem.items() if now - start >= LOCK_SECONDS]
    for k in expired:
        del _mem[k]


def _mem_get(key: str, now: float) -> int:
    """内存路径读取失败计数；窗口过期视为 0 并移除条目。"""
    entry = _mem.get(key)
    if not entry:
        return 0
    if now - entry[1] >= LOCK_SECONDS:
        _mem.pop(key, None)
        return 0
    return int(entry[0])


def is_locked(username: str, ip: str) -> bool:
    """检查账号/IP 维度是否处于锁定期（任一维度锁定即拦截）。

    调用方不区分具体维度，统一返回 429，避免暴露限速策略细节。
    """
    now = time.time()
    _mem_cleanup(now)
    rc = _get_redis()
    if rc is not None:
        try:
            for key, limit in (
                (_key_user(username), USER_MAX_FAILS),
                (_key_ip(ip), IP_MAX_FAILS),
            ):
                val = rc.get(key)
                if val is not None and int(val) >= limit:
                    return True
            return False
        except Exception:  # noqa: BLE001  Redis 抖动时降级内存
            pass
    for key, limit in (
        (_key_user(username), USER_MAX_FAILS),
        (_key_ip(ip), IP_MAX_FAILS),
    ):
        if _mem_get(key, now) >= limit:
            return True
    return False


def record_failure(username: str, ip: str) -> None:
    """记录一次失败登录（账号、IP 两个维度同时计数）。"""
    now = time.time()
    rc = _get_redis()
    if rc is not None:
        try:
            for key in (_key_user(username), _key_ip(ip)):
                n = rc.incr(key)
                if n == 1:  # 首次失败起算窗口
                    rc.expire(key, LOCK_SECONDS)
            return
        except Exception:  # noqa: BLE001
            pass
    _mem_cleanup(now)
    for key in (_key_user(username), _key_ip(ip)):
        entry = _mem.get(key)
        if entry and now - entry[1] < LOCK_SECONDS:
            entry[0] = entry[0] + 1
        else:
            _mem[key] = [1, now]


def clear_username(username: str) -> None:
    """登录成功后清零账号维度计数（IP 维度保留：防同源换号爆破）。"""
    rc = _get_redis()
    if rc is not None:
        try:
            rc.delete(_key_user(username))
            return
        except Exception:  # noqa: BLE001
            pass
    _mem.pop(_key_user(username), None)


def reset() -> None:
    """清空全部计数状态（测试隔离用；生产不调用）。"""
    global _mem
    _mem = {}
    rc = _get_redis()
    if rc is not None:
        try:
            keys = list(rc.scan_iter("ds:login:*"))
            if keys:
                rc.delete(*keys)
        except Exception:  # noqa: BLE001
            pass
