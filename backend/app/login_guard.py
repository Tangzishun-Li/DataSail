"""登录失败锁定（W9 安全加固 → Run29-A 升级为 DB 持久化）：暴力破解防护。

双维度独立计数，任一维度达到阈值即锁定：
- 同账号 N 次失败（默认 5 次，users.failed_login_count 落库）→ 锁定 X 分钟
  （默认 10 分钟，users.locked_until）。成功登录清零；锁定期满后下一次尝试
  自动解除并清零（解除动作由调用方写 login_unlocked 审计）。DB 持久化，
  进程重启不丢。
- 同 IP 20 次失败（IP 维度，Redis 优先 / 进程内字典兜底）——防止同源换号
  继续爆破，不因单账号成功而清零（缓存维度，窗口过期自动恢复）。

账号维度（DB）与 IP 维度（缓存）相互独立：任一方命中即锁定。调用方不区分
维度，统一返回 423 Locked + retry_after_seconds（剩余秒数），避免暴露
限速策略细节。锁定期间即使密码正确也拒绝（拦截在凭据校验之前）。

账号维度只对已存在的用户生效（计数落 users 行）；不存在的用户名无法在
DB 计数，但 IP 维度仍然累计（防同源换号爆破）。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .models import User
from .ratelimit import _get_redis
from .settings_store import get_login_fail_limit, get_login_lock_minutes

# IP 维度锁定参数（账号维度阈值/时长由 /api/settings/security 动态配置）
IP_MAX_FAILS = 20       # 同 IP 失败上限
IP_LOCK_SECONDS = 15 * 60  # IP 维度锁定窗口（15 分钟）

# 内存降级：key -> [失败次数, 窗口起点时间戳]（仅 IP 维度；账号维度走 DB）
_mem: dict[str, list[float]] = {}
_MEM_MAX_ENTRIES = 10_000  # 容量上限：超限时先清过期条目再写入，防内存泄漏


def _key_ip(ip: str) -> str:
    return f"ds:login:ip:{ip}"


def _mem_cleanup(now: float) -> None:
    """容量超限时全量清理过期条目；单 key 的过期在读写路径上惰性处理。"""
    if len(_mem) < _MEM_MAX_ENTRIES:
        return
    expired = [k for k, (_, start) in _mem.items() if now - start >= IP_LOCK_SECONDS]
    for k in expired:
        del _mem[k]


def _mem_ip_count(key: str, now: float) -> int:
    """内存路径读取 IP 失败计数；窗口过期视为 0 并移除条目。"""
    entry = _mem.get(key)
    if not entry:
        return 0
    if now - entry[1] >= IP_LOCK_SECONDS:
        _mem.pop(key, None)
        return 0
    return int(entry[0])


def _ip_remaining(ip: str) -> int:
    """IP 维度剩余锁定秒数（0 = 未锁定）。Redis 优先（TTL），内存兜底（窗口计算）。"""
    now = time.time()
    key = _key_ip(ip)
    rc = _get_redis()
    if rc is not None:
        try:
            val = rc.get(key)
            if val is not None and int(val) >= IP_MAX_FAILS:
                ttl = rc.ttl(key)
                if isinstance(ttl, int) and ttl > 0:
                    return ttl
                return IP_LOCK_SECONDS
        except Exception:  # noqa: BLE001  Redis 抖动时降级内存
            pass
    entry = _mem.get(key)
    if entry and int(entry[0]) >= IP_MAX_FAILS and now - entry[1] < IP_LOCK_SECONDS:
        return max(1, int(IP_LOCK_SECONDS - (now - entry[1])))
    return 0


def check_locked(db: Session, username: str, ip: str) -> tuple[int, bool]:
    """锁定检查（登录前置拦截）：返回 (剩余锁定秒数, 是否刚到期自动解锁)。

    - retry_after_seconds > 0：账号或 IP 维度处于锁定期，调用方应拒绝
      （423 Locked + 该秒数），不再执行凭据查询/校验；
    - unlocked=True：账号维度锁定刚好到期，本次已清除计数与锁定标记
      （调用方应写 login_unlocked 审计后继续正常校验）；
    - 两者皆无：返回 (0, False)，正常放行。
    """
    unlocked = False
    user = db.query(User).filter(User.username == username).first()
    if user is not None and user.locked_until is not None:
        locked_until = user.locked_until
        # SQLite 读回为 naive UTC（列无 timezone 标志），统一转 aware 再比较
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if locked_until > now:
            return max(1, int((locked_until - now).total_seconds())), False
        # 到期自动解锁：计数清零 + 清除锁定（解锁动作由调用方留审计）
        user.failed_login_count = 0
        user.locked_until = None
        db.flush()
        unlocked = True
    # IP 维度（账号维度放行/到期后才检查；锁定优先返回账号剩余秒数）
    remaining = _ip_remaining(ip)
    if remaining > 0:
        return remaining, False
    return 0, unlocked


def record_failure(db: Session, username: str, ip: str) -> bool:
    """记录一次失败登录：账号维度 DB 计数 + IP 维度缓存计数。

    返回 True = 本次失败触发了账号锁定（调用方写 login_locked 审计）。
    账号维度仅对已存在的用户计数（不存在则无法落库，IP 维度照常累计）。
    """
    now = time.time()
    locked_now = False
    user = db.query(User).filter(User.username == username).first()
    if user is not None:
        limit = get_login_fail_limit(db)
        user.failed_login_count = (user.failed_login_count or 0) + 1
        if user.failed_login_count >= limit:
            user.locked_until = datetime.now(timezone.utc) + timedelta(
                minutes=get_login_lock_minutes(db)
            )
            locked_now = True
        db.flush()
    # IP 维度（缓存）：不区分账号是否存在，防同源换号爆破
    rc = _get_redis()
    if rc is not None:
        try:
            n = rc.incr(_key_ip(ip))
            if n == 1:  # 首次失败起算窗口
                rc.expire(_key_ip(ip), IP_LOCK_SECONDS)
            return locked_now
        except Exception:  # noqa: BLE001
            pass
    _mem_cleanup(now)
    key = _key_ip(ip)
    entry = _mem.get(key)
    if entry and now - entry[1] < IP_LOCK_SECONDS:
        entry[0] = entry[0] + 1
    else:
        _mem[key] = [1, now]
    return locked_now


def clear_username(db: Session, username: str) -> None:
    """登录成功后清零账号维度计数与锁定（IP 维度保留：防同源换号爆破）。"""
    user = db.query(User).filter(User.username == username).first()
    if user is not None and (user.failed_login_count or user.locked_until is not None):
        user.failed_login_count = 0
        user.locked_until = None
        db.flush()


def reset() -> None:
    """清空全部缓存计数状态（测试隔离用；生产不调用）。

    账号维度在 DB（各测试用独立临时库，天然隔离），此处只管缓存维度。
    """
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
