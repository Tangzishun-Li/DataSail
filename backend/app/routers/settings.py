"""数据保留策略（Run22-B）：DB 键值表运行时覆盖，未设置回落 config/env 默认。

- GET  /api/settings/retention           → 全量保留天数（含回落默认）
- PUT  /api/settings/retention           → 部分更新（只写提交的键），写审计日志
- POST /api/settings/retention/cleanup   → 立即按当前策略清理三类历史数据

鉴权：仅管理员（系统级数据策略，同 /api/admin/audit-logs 口径）；
普通用户设置页不展示该区块。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import User
from ..schemas import (
    FlowVersionKeepUpdate,
    RetentionSettingsUpdate,
    RowChangeThresholdUpdate,
    ScheduleAutoPauseUpdate,
    SecuritySettingsUpdate,
    SessionSettingsUpdate,
    UserRateLimitUpdate,
)
from ..scheduler import audit_cleanup, notifications_cleanup, runs_cleanup, sessions_cleanup
from ..settings_store import (
    FLOW_VERSION_KEEP_KEY,
    LOGIN_FAIL_LIMIT_KEY,
    LOGIN_LOCK_MINUTES_KEY,
    PASSWORD_MIN_LENGTH_KEY,
    PASSWORD_REQUIRE_COMPLEX_KEY,
    REQUIRE_2FA_KEY,
    RETENTION_KEYS,
    ROW_CHANGE_THRESHOLD_KEY,
    SCHEDULE_AUTO_PAUSE_KEY,
    SESSION_TTL_KEY,
    USER_RATE_LIMIT_KEY,
    get_flow_version_keep_count,
    get_login_lock_settings,
    get_retention_settings,
    get_row_change_threshold_percent,
    get_schedule_auto_pause_threshold,
    get_session_ttl_minutes,
    get_user_rate_limit_per_minute,
    set_flow_version_keep_count,
    set_login_lock_settings,
    set_retention_settings,
    set_row_change_threshold_percent,
    set_schedule_auto_pause_threshold,
    set_session_ttl_minutes,
    set_user_rate_limit_per_minute,
)
from .deps import get_current_user, require_admin

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/retention")
def get_retention(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    """当前生效的保留策略：DB 覆盖值，未设置回落到 config/env 默认。"""
    return get_retention_settings(db)


@router.put("/retention")
def update_retention(
    body: RetentionSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """更新保留策略（部分更新），写审计日志后返回全量最新值。"""
    values = body.model_dump(exclude_none=True)
    if not values:
        return get_retention_settings(db)
    current = set_retention_settings(db, values)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": "retention",
            "values": {k: current[k] for k in RETENTION_KEYS},
        },
        ip=client_ip(request),
    )
    db.commit()
    return current


@router.post("/retention/cleanup")
def cleanup_retention(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """立即按当前保留策略清理四类历史数据（跳过 0 = 不清理的项）。

    与 scheduler tick 共用同一批清理函数；实际删除时各自写 self-audit
    （trigger=manual，标识设置页手动触发）。Run48-A：登录会话行并入
    （sessions 键，手动 trigger 与 tick 复用同一 sessions_cleanup）。
    """
    result = {
        "runs": runs_cleanup(db, trigger="manual"),
        "notifications": notifications_cleanup(db, trigger="manual"),
        "audit": audit_cleanup(db, trigger="manual"),
        "sessions": sessions_cleanup(db, trigger="manual"),
    }
    # 空清理不写自审（scheduler 约定），此处补一条「手动清理已执行」审计，
    # 便于管理员在审计日志中确认动作发生（含各项清理结果）
    write_audit(
        db,
        admin,
        action="cleanup",
        resource_type="setting",
        detail={
            "key": "retention",
            "trigger": "manual",
            "result": result,
        },
        ip=client_ip(request),
    )
    db.commit()
    return result


# ---------- Run28-D：登录会话时长（JWT 有效分钟数） ----------

@router.get("/session")
def get_session_ttl(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    """当前生效的登录会话时长（分钟）：DB 覆盖值，未设置回落到 config/env 默认。"""
    return {SESSION_TTL_KEY: get_session_ttl_minutes(db)}


@router.put("/session")
def update_session_ttl(
    body: SessionSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """更新登录会话时长（白名单校验：非法值回退当前生效值，不落库）。

    只影响之后签发的 token（exp 按签发时定格自然过期），不强制现有会话失效
    （不做踢人）。写审计日志后返回最新生效值。
    """
    if body.session_ttl_minutes is None:
        return {SESSION_TTL_KEY: get_session_ttl_minutes(db)}
    current = set_session_ttl_minutes(db, body.session_ttl_minutes)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": SESSION_TTL_KEY,
            "value": current,
            "requested": body.session_ttl_minutes,
        },
        ip=client_ip(request),
    )
    db.commit()
    return {SESSION_TTL_KEY: current}


# ---------- Run29-A：登录失败锁定阈值（连续失败 N 次锁定 X 分钟） ----------

def _require_admin_hidden(user: User = Depends(get_current_user)) -> User:
    """仅管理员可见；普通用户 404（不暴露安全策略端点存在性，区别于 403 语义）。"""
    if not user.is_admin:
        raise HTTPException(status_code=404, detail="资源不存在")
    return user


@router.get("/security")
def get_security_settings(
    db: Session = Depends(get_db),
    _: User = Depends(_require_admin_hidden),
) -> dict:
    """当前生效的登录安全策略：失败锁定阈值 + 强制 2FA 开关（仅管理员可见）。

    Run45-D：GET 返回体含 require_2fa（DB 覆盖值，未设置回落默认 False——
    默认行为与引入前逐字符一致）。
    """
    return get_login_lock_settings(db)


@router.put("/security")
def update_security_settings(
    body: SecuritySettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(_require_admin_hidden),
) -> dict:
    """更新登录安全策略（部分更新 + 白名单校验：非法值回退当前生效值不落库）。

    Run45-D：require_2fa 为布尔策略开关（False = 不强制，行为与引入前一致）；
    改后立即生效（下一次登录校验即按新策略判定）。写审计日志后返回全量最新值。
    """
    values = body.model_dump(exclude_none=True)
    if not values:
        return get_login_lock_settings(db)
    current = set_login_lock_settings(db, values)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": "security",
            "values": {
                LOGIN_FAIL_LIMIT_KEY: current[LOGIN_FAIL_LIMIT_KEY],
                LOGIN_LOCK_MINUTES_KEY: current[LOGIN_LOCK_MINUTES_KEY],
                REQUIRE_2FA_KEY: current[REQUIRE_2FA_KEY],
                # Run46-D：密码复杂度策略（最小长度 + 复杂要求）随安全策略同路审计
                PASSWORD_MIN_LENGTH_KEY: current[PASSWORD_MIN_LENGTH_KEY],
                PASSWORD_REQUIRE_COMPLEX_KEY: current[PASSWORD_REQUIRE_COMPLEX_KEY],
            },
            "requested": values,
        },
        ip=client_ip(request),
    )
    db.commit()
    return current




# ---------- Run41-C：开放端口用户维度限流阈值 ----------

@router.get("/user-rate-limit")
def get_user_rate_limit(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    """当前生效的开放端口用户限流阈值（次/分钟）：DB 覆盖值，未设置回落默认 60。"""
    return {USER_RATE_LIMIT_KEY: get_user_rate_limit_per_minute(db)}


@router.put("/user-rate-limit")
def update_user_rate_limit(
    body: UserRateLimitUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """更新开放端口用户限流阈值（值域 [1,10000]：非法值 422 由 schema 拦截不落库）。

    立即生效（下一次用户维度调用授权即按新阈值判定，无需重启）。写审计日志后返回最新生效值。
    """
    if body.user_rate_limit_per_minute is None:
        return {USER_RATE_LIMIT_KEY: get_user_rate_limit_per_minute(db)}
    current = set_user_rate_limit_per_minute(db, body.user_rate_limit_per_minute)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": USER_RATE_LIMIT_KEY,
            "value": current,
            "requested": body.user_rate_limit_per_minute,
        },
        ip=client_ip(request),
    )
    db.commit()
    return {USER_RATE_LIMIT_KEY: current}


# ---------- Run41-E：调度运行行数差异告警阈值（%）（通知/告警区；与 Run41-C 的
# 开放端口限流区各自新增区块，互不重叠）----------

@router.get("/row-change-threshold")
def get_row_change_threshold(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    """当前生效的行数差异告警阈值（%）：DB 覆盖值，未设置回落默认 50（0 = 关闭）。"""
    return {ROW_CHANGE_THRESHOLD_KEY: get_row_change_threshold_percent(db)}


@router.put("/row-change-threshold")
def update_row_change_threshold(
    body: RowChangeThresholdUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """更新行数差异告警阈值（0 = 关闭差异告警；负数 422 不落库）。

    立即生效（下一次调度运行完成即按新阈值判定差异）。写审计日志后返回最新生效值。
    """
    if body.row_change_threshold_percent is None:
        return {ROW_CHANGE_THRESHOLD_KEY: get_row_change_threshold_percent(db)}
    current = set_row_change_threshold_percent(db, body.row_change_threshold_percent)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": ROW_CHANGE_THRESHOLD_KEY,
            "value": current,
            "requested": body.row_change_threshold_percent,
        },
        ip=client_ip(request),
    )
    db.commit()
    return {ROW_CHANGE_THRESHOLD_KEY: current}


# ---------- Run47-D：流程版本保留数（版本表无界膨胀治理） ----------

@router.get("/flow-version-keep")
def get_flow_version_keep(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    """当前生效的流程版本保留数（条）：DB 覆盖值，未设置回落默认 50（最小 10）。"""
    return {FLOW_VERSION_KEEP_KEY: get_flow_version_keep_count(db)}


@router.put("/flow-version-keep")
def update_flow_version_keep(
    body: FlowVersionKeepUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """更新流程版本保留数（低于 10 由 schema ge=10 拦截 422 不落库）。

    立即生效（下一次发布/回滚发布即按新上限裁剪版本表，含存量超限流程懒性收敛）。
    写审计日志后返回最新生效值。
    """
    if body.flow_version_keep_count is None:
        return {FLOW_VERSION_KEEP_KEY: get_flow_version_keep_count(db)}
    current = set_flow_version_keep_count(db, body.flow_version_keep_count)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": FLOW_VERSION_KEEP_KEY,
            "value": current,
            "requested": body.flow_version_keep_count,
        },
        ip=client_ip(request),
    )
    db.commit()
    return {FLOW_VERSION_KEEP_KEY: current}



# ---------- Run30-F：调度连续失败自动暂停阈值 ----------

@router.get("/schedule-auto-pause")
def get_schedule_auto_pause(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    """当前生效的调度连续失败自动暂停阈值（次）：DB 覆盖值，未设置回落默认 5。"""
    return {SCHEDULE_AUTO_PAUSE_KEY: get_schedule_auto_pause_threshold(db)}


@router.put("/schedule-auto-pause")
def update_schedule_auto_pause(
    body: ScheduleAutoPauseUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    """更新调度自动暂停阈值（白名单校验：非法值回退当前生效值不落库）。

    立即生效（下一次最终失败判定即按新阈值）；已自动暂停的任务不受改动影响
    （需手动启用，启用时计数清零）。写审计日志后返回最新生效值。
    """
    if body.schedule_auto_pause_threshold is None:
        return {SCHEDULE_AUTO_PAUSE_KEY: get_schedule_auto_pause_threshold(db)}
    current = set_schedule_auto_pause_threshold(db, body.schedule_auto_pause_threshold)
    write_audit(
        db,
        admin,
        action="update",
        resource_type="setting",
        detail={
            "key": SCHEDULE_AUTO_PAUSE_KEY,
            "value": current,
            "requested": body.schedule_auto_pause_threshold,
        },
        ip=client_ip(request),
    )
    db.commit()
    return {SCHEDULE_AUTO_PAUSE_KEY: current}