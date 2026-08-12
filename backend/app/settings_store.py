"""应用级运行时设置（Run22-B）：DB 键值表存储，未设置时回落到 config/env 默认。

config.py 是 pydantic-settings env 只读（进程启动即定格），因此需要运行时
可改的配置必须走 DB 键值表（app_settings）。数据保留策略三项统一由本模块读写：

- runs_retention_days        flow_runs 保留天数，未设置默认 0（不清理，保持既有行为）
- notifications_retention_days  notifications 保留天数，未设置默认 0（不清理）
- audit_retention_days       audit_logs 保留天数，未设置回落到 config.audit_retention_days
                            （env DATASAIL_AUDIT_RETENTION_DAYS 可覆盖，默认 90）
- webhook_deliveries_retention_days  webhook_deliveries 投递记录保留天数，未设置默认 0
                            （不清理；Run40-F 新增，覆盖 T2 的 env 只读配置——调度器清理
                            统一读本键值表，设置页可运行时调整）

0 = 不清理（与 scheduler 各 *_cleanup 语义一致）。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .config import settings
from .models import AppSetting

# 数据保留策略键（唯一来源：前端 /api/settings/retention 与 scheduler 清理共用）
RETENTION_KEYS: tuple[str, ...] = (
    "runs_retention_days",
    "notifications_retention_days",
    "audit_retention_days",
    # Run40-F：webhook 投递记录保留（默认 0 = 不清理，与 runs/notifications 同口径）
    "webhook_deliveries_retention_days",
)

# runs/notifications 未设置时的默认（0 = 不清理，与引入本功能前的行为一致）
_DEFAULT_RETENTION_DAYS = 0

# Run28-D：登录会话时长（JWT 有效分钟数）键与值域白名单。
# 白名单 [15, 60, 480, 1440, 10080] = 15min / 1h / 8h / 24h / 7d；
# 未设置/非法值回落到 config.jwt_expire_minutes（env DATASAIL_JWT_EXPIRE_MINUTES 可覆盖，
# 默认 1440 = 24h）；config 值本身不在白名单时终保 1440（非法回退默认）。
SESSION_TTL_KEY = "session_ttl_minutes"
SESSION_TTL_WHITELIST: tuple[int, ...] = (15, 60, 480, 1440, 10080)
DEFAULT_SESSION_TTL_MINUTES = 1440


def get_session_ttl_minutes(db: Session) -> int:
    """当前生效的登录会话时长（分钟）：DB 覆盖 → config/env 兜底 → 1440 终保。

    security.create_access_token 签发 JWT 时读取（AppSetting 优先、config 兜底），
    改动只影响之后签发的 token（exp 自然过期，不做踢人）。
    """
    row = db.get(AppSetting, SESSION_TTL_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if value in SESSION_TTL_WHITELIST:
            return value
    # 未设置或 DB 值非法：回落 config/env；config 不在白名单时终保 1440
    if settings.jwt_expire_minutes in SESSION_TTL_WHITELIST:
        return settings.jwt_expire_minutes
    return DEFAULT_SESSION_TTL_MINUTES


def set_session_ttl_minutes(db: Session, value: int) -> int:
    """写入登录会话时长（白名单校验：非法值不落库，回退当前生效值）。

    调用方负责事务提交与审计日志；返回值即持久化后的生效值（供路由回显）。
    """
    if value not in SESSION_TTL_WHITELIST:
        return get_session_ttl_minutes(db)
    row = db.get(AppSetting, SESSION_TTL_KEY)
    if row is None:
        db.add(AppSetting(key=SESSION_TTL_KEY, value=str(value)))
    else:
        row.value = str(value)
    db.flush()
    return value


# Run29-A：登录失败锁定阈值（DB 键值表运行时覆盖，未设置回落默认）。
# - login_fail_limit    连续失败锁定阈值（默认 5 次），白名单 [3,5,8,10]
# - login_lock_minutes  锁定分钟数（默认 10 分钟），白名单 [1,5,10,15,30,60]
# 白名单只放整数档位，避免任意值造成 UI 下拉与 DB 值对不上；非法值不落库、
# 读回退默认（与 session_ttl 同一语义）。
LOGIN_FAIL_LIMIT_KEY = "login_fail_limit"
LOGIN_LOCK_MINUTES_KEY = "login_lock_minutes"
LOGIN_FAIL_LIMIT_WHITELIST: tuple[int, ...] = (3, 5, 8, 10)
LOGIN_LOCK_MINUTES_WHITELIST: tuple[int, ...] = (1, 5, 10, 15, 30, 60)
DEFAULT_LOGIN_FAIL_LIMIT = 5
DEFAULT_LOGIN_LOCK_MINUTES = 10


def get_login_fail_limit(db: Session) -> int:
    """当前生效的连续失败锁定阈值（次）：DB 覆盖 → 默认 5。"""
    row = db.get(AppSetting, LOGIN_FAIL_LIMIT_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if value in LOGIN_FAIL_LIMIT_WHITELIST:
            return value
    return DEFAULT_LOGIN_FAIL_LIMIT


def get_login_lock_minutes(db: Session) -> int:
    """当前生效的锁定分钟数：DB 覆盖 → 默认 10。"""
    row = db.get(AppSetting, LOGIN_LOCK_MINUTES_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if value in LOGIN_LOCK_MINUTES_WHITELIST:
            return value
    return DEFAULT_LOGIN_LOCK_MINUTES


def get_login_lock_settings(db: Session) -> dict:
    """全量登录安全配置（GET /api/settings/security 与登录校验共用）。

    Run45-D：除失败锁定阈值外，含强制 2FA 策略开关（require_2fa，默认 False）。
    """
    return {
        LOGIN_FAIL_LIMIT_KEY: get_login_fail_limit(db),
        LOGIN_LOCK_MINUTES_KEY: get_login_lock_minutes(db),
        REQUIRE_2FA_KEY: get_require_2fa(db),
    }


def set_login_lock_settings(db: Session, values: dict) -> dict:
    """写入登录失败锁定阈值（key 白名单 + 值域白名单过滤），返回全量最新值。

    非法值跳过不落库（保持当前生效值）；调用方负责事务提交与审计日志。
    """
    whitelists = {
        LOGIN_FAIL_LIMIT_KEY: LOGIN_FAIL_LIMIT_WHITELIST,
        LOGIN_LOCK_MINUTES_KEY: LOGIN_LOCK_MINUTES_WHITELIST,
    }
    for key, whitelist in whitelists.items():
        if key not in values:
            continue
        value = values[key]
        if value not in whitelist:
            continue
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=str(value)))
        else:
            row.value = str(value)
    # Run45-D：强制 2FA 策略开关（布尔值无白名单——只接受 bool，其余类型忽略不落库）
    if REQUIRE_2FA_KEY in values and isinstance(values[REQUIRE_2FA_KEY], bool):
        _set_require_2fa_row(db, values[REQUIRE_2FA_KEY])
    # autoflush=False 的 session 下，pending 写入需 flush 后同事务内才能读到
    db.flush()
    return get_login_lock_settings(db)


# Run45-D：强制 2FA 安全策略开关（DB 键值表运行时覆盖，未设置默认 False）。
# - require_2fa  True = 全员必须开启两步验证：未绑定用户登录被拦截（403
#   detail=2fa_required + 5 分钟绑定临时票据，仅可完成 2fa/setup + 2fa/enable
#   绑定），绑定后登录恢复正常；管理员可在设置页安全 tab 开关（仅管理员可写）。
REQUIRE_2FA_KEY = "require_2fa"


def get_require_2fa(db: Session) -> bool:
    """当前生效的强制 2FA 策略开关：DB 覆盖 → 默认 False（行为与未引入一致）。"""
    row = db.get(AppSetting, REQUIRE_2FA_KEY)
    if row is not None and row.value:
        return row.value.strip().lower() in ("true", "1", "yes")
    return False


def _set_require_2fa_row(db: Session, value: bool) -> None:
    """落库强制 2FA 开关（统一 "true"/"false"，不落布尔对象）。"""
    row = db.get(AppSetting, REQUIRE_2FA_KEY)
    if row is None:
        db.add(AppSetting(key=REQUIRE_2FA_KEY, value="true" if value else "false"))
    else:
        row.value = "true" if value else "false"


def set_require_2fa(db: Session, value: bool) -> bool:
    """写入强制 2FA 策略开关（只接受 bool；非法类型不落库，返回当前生效值）。

    调用方负责事务提交与审计日志；返回值即持久化后的生效值（供路由回显）。
    """
    if not isinstance(value, bool):
        return get_require_2fa(db)
    _set_require_2fa_row(db, value)
    db.flush()
    return value


def _parse(value: str, fallback: int) -> int:
    """字符串 → int，非法值回落（DB 值只经 PUT 校验写入，防御脏数据）。"""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return fallback


# Run30-F：调度连续失败自动暂停阈值（DB 键值表运行时覆盖，未设置回落默认）。
# - schedule_auto_pause_threshold  连续最终失败 N 次自动 enabled=False（默认 5）
# 白名单只放整数档位，避免任意值造成 UI 下拉与 DB 值对不上；非法值不落库、
# 读回退默认（与 session_ttl / login 锁定同一语义）。
SCHEDULE_AUTO_PAUSE_KEY = "schedule_auto_pause_threshold"
SCHEDULE_AUTO_PAUSE_WHITELIST: tuple[int, ...] = (3, 5, 8, 10)
DEFAULT_SCHEDULE_AUTO_PAUSE = 5


def get_schedule_auto_pause_threshold(db: Session) -> int:
    """当前生效的调度连续失败自动暂停阈值（次）：DB 覆盖 → 默认 5。"""
    row = db.get(AppSetting, SCHEDULE_AUTO_PAUSE_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if value in SCHEDULE_AUTO_PAUSE_WHITELIST:
            return value
    return DEFAULT_SCHEDULE_AUTO_PAUSE


def set_schedule_auto_pause_threshold(db: Session, value: int) -> int:
    """写入调度自动暂停阈值（白名单校验：非法值不落库，回退当前生效值）。

    调用方负责事务提交与审计日志；返回值即持久化后的生效值（供路由回显）。
    """
    if value not in SCHEDULE_AUTO_PAUSE_WHITELIST:
        return get_schedule_auto_pause_threshold(db)
    row = db.get(AppSetting, SCHEDULE_AUTO_PAUSE_KEY)
    if row is None:
        db.add(AppSetting(key=SCHEDULE_AUTO_PAUSE_KEY, value=str(value)))
    else:
        row.value = str(value)
    db.flush()
    return value


# ============ Run41-E：调度运行行数差异告警阈值（本卡新增区段；与 Run41-C 的
# 开放端口限流阈值键各自独立，纯插入不重叠）============
# - row_change_threshold_percent  调度运行行数与同一流程上一次成功运行相比，
#   相对差异 ≥ 该百分比（%）时站内通知「行数异常」（数据对账场景）。默认 50；
#   0 = 关闭差异告警（不通知）；负数/非数字等脏值读回退默认（与其它键值同语义）。
ROW_CHANGE_THRESHOLD_KEY = "row_change_threshold_percent"
DEFAULT_ROW_CHANGE_THRESHOLD_PERCENT = 50


def get_row_change_threshold_percent(db: Session) -> int:
    """当前生效的行数差异告警阈值（%）：DB 覆盖 → 默认 50。

    0 = 关闭差异告警；负数 / 非数字等脏值回落默认（与 session_ttl / login
    锁定同一语义，防御绕过 API 直接写库的脏数据）。
    """
    row = db.get(AppSetting, ROW_CHANGE_THRESHOLD_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = -1
        if value >= 0:
            return value
    return DEFAULT_ROW_CHANGE_THRESHOLD_PERCENT


def set_row_change_threshold_percent(db: Session, value: int) -> int:
    """写入行数差异告警阈值（0 = 关闭；负数视为非法不落库，回退当前生效值）。

    调用方负责事务提交与审计日志；返回值即持久化后的生效值（供路由回显）。
    """
    if value < 0:
        return get_row_change_threshold_percent(db)
    row = db.get(AppSetting, ROW_CHANGE_THRESHOLD_KEY)
    if row is None:
        db.add(AppSetting(key=ROW_CHANGE_THRESHOLD_KEY, value=str(value)))
    else:
        row.value = str(value)
    db.flush()
    return value


def get_retention_days(db: Session, key: str) -> int:
    """单项保留天数：DB 覆盖 → 否则 audit 回落 config/env，其余（runs/notifications/
    webhook_deliveries）默认 0（不清理）。"""
    row = db.get(AppSetting, key)
    if row is not None and row.value != "":
        return _parse(row.value, _DEFAULT_RETENTION_DAYS)
    if key == "audit_retention_days":
        return settings.audit_retention_days
    return _DEFAULT_RETENTION_DAYS


def get_retention_settings(db: Session) -> dict:
    """全量保留策略（GET /api/settings/retention 与前端展示）。"""
    return {key: get_retention_days(db, key) for key in RETENTION_KEYS}


def set_retention_settings(db: Session, values: dict) -> dict:
    """写入保留策略覆盖值（key 白名单过滤 + int 归一化），返回全量最新值。

    调用方负责事务提交与审计日志；只写入出现在 values 里的键（支持部分更新）。
    """
    for key, raw in values.items():
        if key not in RETENTION_KEYS:
            continue
        value = int(raw)  # 非法值由调用方 schema 校验拦截（ge=0）
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=str(value)))
        else:
            row.value = str(value)
    # autoflush=False 的 session 下，pending 写入需 flush 后同事务内才能读到
    db.flush()
    return get_retention_settings(db)


# Run41-C：开放端口用户维度限流阈值（DB 键值表运行时覆盖，未设置回落默认）。
# - user_rate_limit_per_minute  登录态（JWT）调开放端口的限流阈值（次/分钟，默认 60）
# 与 API Key 维度（ApiKey.rate_limit_per_minute）互不干扰：Key 走各自 Key 级配置，
# 用户维度是本表全局键。范围 [1, 10000]（正整数）：0/-1/10001 等非法值由 schema
# ge/le 校验拦截（422），写路径防御脏数据不落库、读回退默认（与 retention 同语义）。
USER_RATE_LIMIT_KEY = "user_rate_limit_per_minute"
USER_RATE_LIMIT_MIN = 1
USER_RATE_LIMIT_MAX = 10000
DEFAULT_USER_RATE_LIMIT = 60


def get_user_rate_limit_per_minute(db: Session) -> int:
    """当前生效的开放端口用户维度限流阈值（次/分钟）：DB 覆盖 → 默认 60。

    open.py 每次调用授权时读取（本地查询可接受），改设置即时生效无需重启。
    """
    row = db.get(AppSetting, USER_RATE_LIMIT_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if USER_RATE_LIMIT_MIN <= value <= USER_RATE_LIMIT_MAX:
            return value
    return DEFAULT_USER_RATE_LIMIT


def set_user_rate_limit_per_minute(db: Session, value: int) -> int:
    """写入开放端口用户维度限流阈值（范围 [1,10000] 校验：非法值不落库，回退当前生效值）。

    调用方负责事务提交与审计日志；返回值即持久化后的生效值（供路由回显）。
    """
    if not (USER_RATE_LIMIT_MIN <= value <= USER_RATE_LIMIT_MAX):
        return get_user_rate_limit_per_minute(db)
    row = db.get(AppSetting, USER_RATE_LIMIT_KEY)
    if row is None:
        db.add(AppSetting(key=USER_RATE_LIMIT_KEY, value=str(value)))
    else:
        row.value = str(value)
    db.flush()
    return value
