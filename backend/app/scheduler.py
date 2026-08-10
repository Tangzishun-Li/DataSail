"""定时任务核心：cron 校验 / 下次触发计算 / 参数占位符渲染 / 到期扫描执行。

时间口径：
- cron 表达式按 Asia/Shanghai 时区解释（与 Celery beat 一致，业务库多为国内时区）
- next_run_at 落库为 UTC（与其它模型一致，SQLite 存 naive 视作 UTC）
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import and_, or_

from .runner import build_engine, build_flow_model, record_run, row_count

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc


def _sh_now() -> datetime:
    """当前时间（Asia/Shanghai，带 tz）。"""
    return datetime.now(TZ)


def _snapshots(params: dict | None, output: Any) -> tuple[dict | None, Any]:
    """S2：脱敏入参快照 + 输出预览（延迟 import，避免与 models 循环依赖）。"""
    from .run_snapshot import output_preview as build_output_preview
    from .run_snapshot import request_params_snapshot

    return request_params_snapshot(params), build_output_preview(output)


def validate_cron(expr: str) -> None:
    """校验 5 段 cron 表达式（分 时 日 月 周），非法抛 ValueError（带中文信息）。"""
    expr = (expr or "").strip()
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"cron 表达式必须为 5 段（分 时 日 月 周），当前 {len(parts)} 段: {expr}")
    try:
        croniter(expr, datetime.now(TZ))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"cron 表达式无效: {expr}（{exc}）") from exc


def next_run(cron_expr: str, after: datetime) -> datetime:
    """after 之后的下一个触发点（返回带 Asia/Shanghai tz 的 datetime）。"""
    it = croniter(cron_expr, after)
    return it.get_next(datetime)


def next_run_utc(cron_expr: str, after_utc: datetime) -> datetime:
    """UTC 版：after_utc（naive 视为 UTC）之后的下一个触发点，返回 naive UTC。"""
    if after_utc.tzinfo is None:
        after_utc = after_utc.replace(tzinfo=UTC)
    nxt = next_run(cron_expr, after_utc.astimezone(TZ))
    return nxt.astimezone(UTC).replace(tzinfo=None)


def render_params(params: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """深遍历渲染字符串值中的日期占位符：

    {{today}}     当天日期 YYYY-MM-DD（Asia/Shanghai）
    {{yesterday}} 前一天日期 YYYY-MM-DD
    {{now}}       当前时间 ISO（YYYY-MM-DDTHH:MM:SS）
    """
    now = now or _sh_now()
    fmt_date = lambda d: d.strftime("%Y-%m-%d")  # noqa: E731
    fmt_now = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S")  # noqa: E731
    mapping = {
        "{{today}}": fmt_date(now),
        "{{yesterday}}": fmt_date(now - timedelta(days=1)),
        "{{now}}": fmt_now(now),
    }

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            out = v
            for k, val in mapping.items():
                out = out.replace(k, val)
            return out
        if isinstance(v, list):
            return [walk(i) for i in v]
        if isinstance(v, dict):
            return {k: walk(val) for k, val in v.items()}
        return v

    return walk(params)


def execute_schedule(db, schedule) -> dict:
    """执行一次定时任务：加载版本 → 校验 → 引擎执行 → 写运行历史 → 推进 next_run_at。

    返回 {status, duration_ms, row_count, error}。推进采用「先推进再执行」：
    tick 并发双跑的风险窗口极小，且执行失败不阻塞后续周期。
    Run 13 失败重试：max_retries > 0 且执行失败时，不推进到下一周期，
    而是延迟 retry_delay_minutes 后重试（retries_used 递增）；重试耗尽或成功后
    恢复常规推进。
    """
    from .models import Flow as FlowORM, FlowVersion

    flow = db.get(FlowORM, schedule.flow_id)
    if flow is None:
        raise ValueError("流程不存在")
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == schedule.flow_id, FlowVersion.version == schedule.version)
        .first()
    )
    if version_row is None:
        raise ValueError(f"版本 {schedule.version} 不存在")

    logger.info(
        "schedule run start schedule_id=%s flow_id=%s version=%s",
        schedule.id,
        schedule.flow_id,
        schedule.version,
    )
    f = build_flow_model(flow.id, flow.name, version_row.dsl)
    params = render_params(schedule.params or {})
    engine = build_engine(db)
    result = engine.run(f, params)

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    failed = bool(result.error)
    retrying = False
    if failed and schedule.max_retries and schedule.max_retries > 0:
        if schedule.retries_used < schedule.max_retries:
            # 失败重试：不推进到下一周期，延迟 retry_delay_minutes 后重试
            schedule.retries_used += 1
            schedule.next_run_at = now_utc + timedelta(minutes=schedule.retry_delay_minutes)
            retrying = True
        else:
            # 重试额度耗尽：推进下一周期，清零计数
            schedule.retries_used = 0
            schedule.next_run_at = next_run_utc(schedule.cron, now_utc)
    else:
        # 成功 / 未配置重试：推进下一周期，清零计数
        schedule.retries_used = 0
        schedule.next_run_at = next_run_utc(schedule.cron, now_utc)

    # S2：定时任务同样打详情快照（脱敏入参 / 输出预览）
    _masked_params, _preview = _snapshots(params, result.output)
    record_run(
        db,
        flow_id=schedule.flow_id,
        version=schedule.version,
        source="schedule",
        status="ok" if not result.error else "error",
        duration_ms=result.duration_ms,
        error=result.error or "",
        row_count=row_count(result.output),
        params_keys=list(params.keys()),
        params=params,
        node_durations=result.node_durations,
        request_params_masked=_masked_params,
        output_preview=_preview,
    )
    # F7：失败且重试耗尽（或未配置重试）→ 站内通知（同任务 1 小时内去重）
    if failed and not retrying:
        from .notify import notify_schedule_failed

        notify_schedule_failed(db, schedule, result.error or "执行失败")
    db.commit()
    if result.error:
        logger.warning(
            "schedule run failed schedule_id=%s flow_id=%s version=%s status=error duration_ms=%s error=%s retrying=%s",
            schedule.id,
            schedule.flow_id,
            schedule.version,
            result.duration_ms,
            result.error[:300],
            retrying,
        )
    else:
        logger.info(
            "schedule run end schedule_id=%s flow_id=%s version=%s status=ok duration_ms=%s rows=%s",
            schedule.id,
            schedule.flow_id,
            schedule.version,
            result.duration_ms,
            row_count(result.output),
        )
    return {
        "status": "ok" if not result.error else "error",
        "duration_ms": result.duration_ms,
        "row_count": row_count(result.output),
        "error": result.error,
        "retrying": retrying,
        "retries_used": schedule.retries_used,
    }


def tick_due_schedules() -> dict:
    """扫描并执行所有到期任务。Celery beat 每 30s 调用一次；测试可直接调用。"""
    from .db import SessionLocal
    from .models import FlowSchedule

    executed: list[dict] = []
    with SessionLocal() as db:
        now_utc = datetime.now(UTC).replace(tzinfo=None)
        due = (
            db.query(FlowSchedule)
            .filter(FlowSchedule.enabled.is_(True), FlowSchedule.next_run_at <= now_utc)
            .all()
        )
        for s in due:
            try:
                r = execute_schedule(db, s)
                r["schedule_id"] = s.id
                r["flow_id"] = s.flow_id
                executed.append(r)
            except Exception as exc:  # noqa: BLE001
                # 执行异常也推进时间，并记录失败（不阻断其它任务）
                from .models import FlowRun
                from .notify import notify_schedule_failed

                logger.error(
                    "schedule tick exception schedule_id=%s flow_id=%s error=%s",
                    s.id,
                    s.flow_id,
                    str(exc)[:300],
                )
                now_utc2 = datetime.now(UTC).replace(tzinfo=None)
                s.next_run_at = next_run_utc(s.cron, now_utc2)
                record_run(
                    db,
                    flow_id=s.flow_id,
                    version=s.version,
                    source="schedule",
                    status="error",
                    error=str(exc),
                )
                # F7：异常同样视为失败（无重试机会）→ 站内通知
                notify_schedule_failed(db, s, str(exc))
                db.commit()
                executed.append({"schedule_id": s.id, "flow_id": s.flow_id, "status": "error", "error": str(exc)})
        # F7：API Key 预警扫描（即将过期 / 已过期 / 用量接近上限）→ 站内通知。
        # 挂在 tick 里复用既有 Celery beat 触发，不新增触发器。
        from .notify import scan_key_warnings

        scan_key_warnings(db)
        db.commit()
    # Q2 数据保留：每日一次自动清理（运行历史 / 过期分享）。独立 try/except——
    # 清理异常只记日志，不阻断本 tick 的其它任务（与 per-schedule 模式一致）。
    # 幂等：同一天第二次 tick 由 maybe_run_retention 的 audit 判重直接跳过。
    try:
        with SessionLocal() as db:
            maybe_run_retention(db)
    except Exception as exc:  # noqa: BLE001
        logger.error("retention cleanup exception error=%s", str(exc)[:300])
    return {"executed": executed, "count": len(executed)}


# ============ Q2 数据保留：每日一次自动清理（本卡新增区段，与 N1 归档逻辑独立，勿混放）============
#
# 方案：以审计记录判重——每次清理都会落一条 action="retention" 的 audit 记录
# （即使 count=0 也落，保证「今天已跑」标记恒存在），下次 tick 按 created_at
# 判断今天（Asia/Shanghai 自然日）是否已跑过。无需新增表/字段，随业务事务提交。
# 清理口径：
# - 运行历史（FlowRun）：created_at 早于保留窗口即删；与手动 cleanup 的
#   keep_recent 语义独立、不叠加（手动「保留最近 N 条」不保护窗口外的旧数据）。
# - 分享（FlowShare）：expires_at < now 过期即可删（访问层本就按 is_expired 过滤，
#   过期行是纯垃圾）；expires_at 为空（无过期时间）的行以 retention_days 为兜底
#   窗口，created_at 超期一并清。
# 失败安全：调用点 try/except 只记日志，不阻断 tick 其它任务。
RETENTION_AUDIT_ACTION = "retention"


def _retention_ran_today(db) -> bool:
    """今天（Asia/Shanghai 自然日）是否已跑过保留清理：查 retention audit 记录判重。"""
    from .models import AuditLog

    now_sh = _sh_now()
    day_start_sh = now_sh.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = day_start_sh.astimezone(UTC).replace(tzinfo=None)
    end_utc = start_utc + timedelta(days=1)
    return (
        db.query(AuditLog.id)
        .filter(
            AuditLog.action == RETENTION_AUDIT_ACTION,
            AuditLog.created_at >= start_utc,
            AuditLog.created_at < end_utc,
        )
        .first()
        is not None
    )


def run_retention_cleanup(db) -> dict:
    """执行一次保留清理（运行历史 + 过期分享），删除均落 audit，自行 commit。

    返回 {"flow_runs_deleted", "flow_shares_deleted"}。retention_days ≤ 0 时直接
    返回全 0（由 maybe_run_retention 拦截，此处防御性兜底）。
    """
    from .audit import write_audit
    from .config import settings
    from .models import FlowRun, FlowShare

    days = settings.data_retention_days
    if days <= 0:
        return {"flow_runs_deleted": 0, "flow_shares_deleted": 0}
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    cutoff = now_utc - timedelta(days=days)

    # 运行历史：早于保留窗口即删（复用 runs.py 手动 cleanup 的「删行即物理删除
    # 快照列」语义；bulk delete，避免逐行 ORM 删除在大表上过慢）
    runs_q = db.query(FlowRun).filter(FlowRun.created_at < cutoff)
    run_count = runs_q.count()
    runs_q.delete(synchronize_session=False)
    write_audit(
        db, None, RETENTION_AUDIT_ACTION, "flow_run", None,
        {"count": run_count, "retention_days": days, "cutoff": cutoff.isoformat()},
    )

    # 分享：过期即可删；无过期时间的以保留窗口兜底
    share_q = db.query(FlowShare).filter(
        or_(
            and_(FlowShare.expires_at.isnot(None), FlowShare.expires_at < now_utc),
            and_(FlowShare.expires_at.is_(None), FlowShare.created_at < cutoff),
        )
    )
    share_count = share_q.count()
    share_q.delete(synchronize_session=False)
    write_audit(
        db, None, RETENTION_AUDIT_ACTION, "flow_share", None,
        {"count": share_count, "retention_days": days},
    )

    db.commit()
    logger.info(
        "retention cleanup days=%s cutoff=%s flow_runs_deleted=%s flow_shares_deleted=%s",
        days, cutoff, run_count, share_count,
    )
    return {"flow_runs_deleted": run_count, "flow_shares_deleted": share_count}


def maybe_run_retention(db) -> dict:
    """每日一次入口：未跑过今天则执行清理，否则跳过（幂等，供 tick 与测试调用）。"""
    from .config import settings

    if settings.data_retention_days <= 0:
        return {"skipped": "disabled"}
    if _retention_ran_today(db):
        return {"skipped": "already_ran_today"}
    return run_retention_cleanup(db)


def params_to_json_text(params: dict) -> str:
    """参数 dict → 可编辑 JSON 文本（UI 编辑用）。"""
    return json.dumps(params or {}, ensure_ascii=False, indent=2)


def params_from_json_text(text: str) -> dict:
    """JSON 文本 → 参数 dict；空文本视为 {}。"""
    text = (text or "").strip()
    if not text:
        return {}
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("参数必须是 JSON 对象")
    return parsed
