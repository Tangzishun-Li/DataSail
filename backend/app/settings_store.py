"""应用级运行时设置（Run22-B）：DB 键值表存储，未设置时回落到 config/env 默认。

config.py 是 pydantic-settings env 只读（进程启动即定格），因此需要运行时
可改的配置必须走 DB 键值表（app_settings）。数据保留策略三项统一由本模块读写：

- runs_retention_days        flow_runs 保留天数，未设置默认 0（不清理，保持既有行为）
- notifications_retention_days  notifications 保留天数，未设置默认 0（不清理）
- audit_retention_days       audit_logs 保留天数，未设置回落到 config.audit_retention_days
                            （env DATASAIL_AUDIT_RETENTION_DAYS 可覆盖，默认 90）
- webhook_deliveries_retention_days  webhook_deliveries 投递记录保留天数，未设置回落
                            config.webhook_delivery_retention_days（默认 30；Run47-C 对齐
                            audit 口径——未设置即按部署默认 30 天清理，0 = 不清理；
                            Run40-F 引入键，调度器清理统一读本键值表，设置页可运行时调整）
- sessions_retention_days   user_sessions 登录会话行保留天数，未设置默认 30（0 = 不清理；
                            Run48-A 引入——过期会话行（行龄超保留窗口且对应 JWT 已过
                            TTL）由调度器定时回收，登录/登出残留不再无界膨胀）
- datasource_test_log_retention_days  datasource_test_log 数据源测试日志保留天数，未设置
                            回落 config.datasource_test_log_retention_days（默认 90；
                            Run48-B 对齐 audit 口径——测试连接历史只增不删，未设置即按
                            部署默认 90 天清理，0 = 不清理）

0 = 不清理（与 scheduler 各 *_cleanup 语义一致）。
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from .config import settings
from .models import AppSetting

# Run48-A：user_sessions 登录会话行保留天数键与默认值
SESSIONS_RETENTION_KEY = "sessions_retention_days"
DEFAULT_SESSIONS_RETENTION_DAYS = 30

# 数据保留策略键（唯一来源：前端 /api/settings/retention 与 scheduler 清理共用）
RETENTION_KEYS: tuple[str, ...] = (
    "runs_retention_days",
    "notifications_retention_days",
    "audit_retention_days",
    # Run40-F：webhook 投递记录保留（未设置回落 config 默认 30，0 = 不清理；Run47-C 对齐 audit 口径）
    "webhook_deliveries_retention_days",
    # Run48-A：登录会话行保留（未设置默认 30，0 = 不清理）
    SESSIONS_RETENTION_KEY,
    # Run48-B：数据源测试日志保留（未设置回落 config 默认 90，0 = 不清理；对齐 audit 口径）
    "datasource_test_log_retention_days",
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
    Run46-D：含密码复杂度策略（password_min_length / password_require_complex）。
    """
    return {
        LOGIN_FAIL_LIMIT_KEY: get_login_fail_limit(db),
        LOGIN_LOCK_MINUTES_KEY: get_login_lock_minutes(db),
        REQUIRE_2FA_KEY: get_require_2fa(db),
        PASSWORD_MIN_LENGTH_KEY: get_password_min_length(db),
        PASSWORD_REQUIRE_COMPLEX_KEY: get_password_require_complex(db),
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
    # Run46-D：密码复杂度策略（最小长度/复杂要求，与登录锁定同走 /api/settings/security）
    set_password_policy(db, values)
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
    """单项保留天数：DB 覆盖 → 否则 audit/webhook/sessions 回落各自默认，runs/notifications
    默认 0（不清理）。

    - audit_retention_days          回落 config.audit_retention_days（默认 90）
    - webhook_deliveries_retention_days  回落 config.webhook_delivery_retention_days
      （默认 30；Run47-C 对齐 audit 口径——未设置即按部署默认 30 天清理，0 = 不清理）
    - sessions_retention_days       回落默认 30（Run48-A：user_sessions 登录会话行，
      0 = 不清理）
    - datasource_test_log_retention_days  回落 config.datasource_test_log_retention_days
      （默认 90；Run48-B 对齐 audit 口径——未设置即按部署默认 90 天清理，0 = 不清理）
    - runs/notifications            未设置默认 0（不清理，保持既有行为）
    """
    row = db.get(AppSetting, key)
    if row is not None and row.value != "":
        return _parse(row.value, _DEFAULT_RETENTION_DAYS)
    if key == "audit_retention_days":
        return settings.audit_retention_days
    if key == "webhook_deliveries_retention_days":
        return settings.webhook_delivery_retention_days
    if key == SESSIONS_RETENTION_KEY:
        return DEFAULT_SESSIONS_RETENTION_DAYS
    if key == "datasource_test_log_retention_days":
        return settings.datasource_test_log_retention_days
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


# ============ Run46-D：密码复杂度策略（企业密码治理闭环，本卡新增区段）============
# - password_min_length       最小长度（默认 8，范围 6~64；未设置/脏值回落默认）
# - password_require_complex  复杂要求开关（默认 False = 兼容存量环境；True 时要求
#   密码至少包含 大写字母/小写字母/数字/符号 四类中的 3 类）
# 与登录失败锁定 / 强制 2FA 同走 GET/PUT /api/settings/security（安全区可配），
# 各密码入口（新建用户 / 改密 / 管理员重置 / 批量导入）统一经 validate_password 校验。
PASSWORD_MIN_LENGTH_KEY = "password_min_length"
PASSWORD_REQUIRE_COMPLEX_KEY = "password_require_complex"
PASSWORD_MIN_LENGTH_MIN = 6
PASSWORD_MIN_LENGTH_MAX = 64
DEFAULT_PASSWORD_MIN_LENGTH = 8

# 字符类别判定（复杂度「四类选三」）：
# 大写 [A-Z] / 小写 [a-z] / 数字 [0-9] / 符号（非字母数字即符号，含中文等 Unicode）
_PW_UPPER = re.compile(r"[A-Z]")
_PW_LOWER = re.compile(r"[a-z]")
_PW_DIGIT = re.compile(r"\d")
_PW_SYMBOL = re.compile(r"[^A-Za-z0-9]")

COMPLEXITY_CLASS_COUNT = 3  # 四类字符中至少出现 3 类


def get_password_min_length(db: Session) -> int:
    """当前生效的最小密码长度：DB 覆盖 → 默认 8（范围 [6,64]，脏值回落默认）。"""
    row = db.get(AppSetting, PASSWORD_MIN_LENGTH_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if PASSWORD_MIN_LENGTH_MIN <= value <= PASSWORD_MIN_LENGTH_MAX:
            return value
    return DEFAULT_PASSWORD_MIN_LENGTH


def get_password_require_complex(db: Session) -> bool:
    """当前生效的密码复杂要求开关：DB 覆盖 → 默认 False（行为与引入前一致）。"""
    row = db.get(AppSetting, PASSWORD_REQUIRE_COMPLEX_KEY)
    if row is not None and row.value:
        return row.value.strip().lower() in ("true", "1", "yes")
    return False


def get_password_policy(db: Session) -> dict:
    """全量密码策略（GET /api/settings/security 回显与各入口校验共用）。"""
    return {
        PASSWORD_MIN_LENGTH_KEY: get_password_min_length(db),
        PASSWORD_REQUIRE_COMPLEX_KEY: get_password_require_complex(db),
    }


def _set_app_setting_row(db: Session, key: str, value: str) -> None:
    """落库 AppSetting 键值（统一 upsert 语义，不落布尔对象）。"""
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def set_password_policy(db: Session, values: dict) -> dict:
    """写入密码策略覆盖值（key + 值域校验：非法值不落库回退当前生效值），返回全量最新值。

    调用方负责事务提交与审计日志；只写入出现在 values 里的键（支持部分更新）。
    """
    if PASSWORD_MIN_LENGTH_KEY in values:
        value = values[PASSWORD_MIN_LENGTH_KEY]
        # bool 是 int 子类：先排除（True 会被当成 1 越过范围校验）
        if not isinstance(value, bool) and isinstance(value, int) \
                and PASSWORD_MIN_LENGTH_MIN <= value <= PASSWORD_MIN_LENGTH_MAX:
            _set_app_setting_row(db, PASSWORD_MIN_LENGTH_KEY, str(value))
    if PASSWORD_REQUIRE_COMPLEX_KEY in values \
            and isinstance(values[PASSWORD_REQUIRE_COMPLEX_KEY], bool):
        _set_app_setting_row(
            db, PASSWORD_REQUIRE_COMPLEX_KEY,
            "true" if values[PASSWORD_REQUIRE_COMPLEX_KEY] else "false",
        )
    db.flush()
    return get_password_policy(db)


def validate_password(db: Session, password: str, *, exempt_complexity: bool = False) -> str | None:
    """统一密码策略校验入口（Run46-D）：None = 通过，否则返回中文错误文案。

    新建用户（create_user）/ 改密（POST /api/me/password）/ 管理员重置密码
    （PATCH /api/users/{id}）/ 用户批量导入（batch-import 显式密码行）必须全部
    走本函数，保证「最小长度 + 复杂度」策略对每个入口一致生效；批量导入的
    服务端生成一次性密码可豁免复杂度（exempt_complexity=True，仅满足最小长度——
    token_urlsafe 生成的串天然达标，豁免语义对齐 O4 首登强制改密）。
    返回文案直接作为 422 detail 或批量导入行错误 reason，不落任何密码值。
    """
    min_length = get_password_min_length(db)
    if len(password) < min_length:
        return f"密码至少 {min_length} 位"
    if len(password) > 128:
        return "密码最长 128 位"
    if not exempt_complexity and get_password_require_complex(db):
        classes = sum(
            (
                bool(_PW_UPPER.search(password)),
                bool(_PW_LOWER.search(password)),
                bool(_PW_DIGIT.search(password)),
                bool(_PW_SYMBOL.search(password)),
            )
        )
        if classes < COMPLEXITY_CLASS_COUNT:
            return "密码需包含大写字母、小写字母、数字、符号中的至少 3 类"
    return None
# ============ Run47-D：流程版本保留数（版本表无界膨胀治理，本卡新增区段）============
# - flow_version_keep_count  每流程最多保留的已发布版本行数（flow_versions）。
#   默认 50（发布历史弹窗实际用到的不过几十条），最小 10（防手滑把历史全删）。
#   超限在下次发布/回滚发布（_publish_version）时同步删除最旧版本行；存量库超限
#   流程在下次发布时自动收敛到上限内（懒性治理，无迁移脚本）；当前版本永不删除
#   （最新行必在保留集内）。低于 10 视为非法不落库，读回退默认（与 retention 同语义）。
FLOW_VERSION_KEEP_KEY = "flow_version_keep_count"
FLOW_VERSION_KEEP_MIN = 10
DEFAULT_FLOW_VERSION_KEEP = 50


def get_flow_version_keep_count(db: Session) -> int:
    """当前生效的流程版本保留数（条）：DB 覆盖 → 默认 50（最小 10，脏值回落默认）。

    flows.py _publish_version 每次发布/回滚发布后读取并裁剪版本表。
    """
    row = db.get(AppSetting, FLOW_VERSION_KEEP_KEY)
    if row is not None and row.value != "":
        try:
            value = int(row.value)
        except (TypeError, ValueError):
            value = 0
        if value >= FLOW_VERSION_KEEP_MIN:
            return value
    return DEFAULT_FLOW_VERSION_KEEP


def set_flow_version_keep_count(db: Session, value: int) -> int:
    """写入流程版本保留数（低于 10 视为非法不落库，回退当前生效值）。

    调用方负责事务提交与审计日志；返回值即持久化后的生效值（供路由回显）。
    """
    if value < FLOW_VERSION_KEEP_MIN:
        return get_flow_version_keep_count(db)
    row = db.get(AppSetting, FLOW_VERSION_KEEP_KEY)
    if row is None:
        db.add(AppSetting(key=FLOW_VERSION_KEEP_KEY, value=str(value)))
    else:
        row.value = str(value)
    db.flush()
    return value
