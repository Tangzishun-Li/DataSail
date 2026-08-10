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
    # T2 Webhook 投递日志保留：每日一次自动清理（created_at 早于保留窗口即删）。
    # 独立 try/except——清理异常只记日志，不阻断本 tick 的其它任务（与 per-schedule
    # 模式一致）。幂等：同一天第二次 tick 由 _webhook_delivery_retention_ran_today
    # 的 audit 判重直接跳过。
    # 注意（INTEG 叠加顺序）：本块须置于 Q2 的 maybe_run_retention 块之后——
    # Q2 判重仅按 action="retention" 不过滤 resource_type，若本块先跑会使其
    # 当日误判「已跑」而跳过 flow_run/flow_share 清理。
    try:
        with SessionLocal() as db:
            maybe_run_webhook_delivery_cleanup(db)
    except Exception as exc:  # noqa: BLE001
        logger.error("webhook delivery retention cleanup exception error=%s", str(exc)[:300])
    return {"executed": executed, "count": len(executed)}


# ============ T2 Webhook 投递日志保留：每日一次自动清理（本卡新增区段，与 Q2 flow_run/flow_share 保留逻辑分区）============
#
# 方案 A（与 Q2 同构）：调度器每日清理 webhook_deliveries 中 created_at 早于
# 保留窗口的行，删除量落 audit（action="retention"，resource_type="webhook_delivery"）。
# 与 Q2 的判重差异：本卡的「今天已跑」判定额外过滤 resource_type，避免被 Q2
# 的 flow_run/flow_share 保留记录误判；反向干扰（Q2 判重只看 action）由
# tick 内的叠加顺序保证（本块在 Q2 块之后执行）。
WEBHOOK_DELIVERY_AUDIT_ACTION = "retention"
WEBHOOK_DELIVERY_AUDIT_RESOURCE = "webhook_delivery"


def _webhook_delivery_retention_ran_today(db) -> bool:
    """今天（Asia/Shanghai 自然日）是否已跑过投递日志保留清理：查 audit 记录判重。"""
    from .models import AuditLog

    now_sh = _sh_now()
    day_start_sh = now_sh.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = day_start_sh.astimezone(UTC).replace(tzinfo=None)
    end_utc = start_utc + timedelta(days=1)
    return (
        db.query(AuditLog.id)
        .filter(
            AuditLog.action == WEBHOOK_DELIVERY_AUDIT_ACTION,
            AuditLog.resource_type == WEBHOOK_DELIVERY_AUDIT_RESOURCE,
            AuditLog.created_at >= start_utc,
            AuditLog.created_at < end_utc,
        )
        .first()
        is not None
    )


def run_webhook_delivery_cleanup(db) -> dict:
    """执行一次投递日志保留清理，删除均落 audit，自行 commit。

    返回 {"webhook_deliveries_deleted": N}。retention_days ≤ 0 时直接返回全 0
    （由 maybe_run_webhook_delivery_cleanup 拦截，此处防御性兜底）。
    """
    from .audit import write_audit
    from .config import settings
    from .models import WebhookDelivery

    days = settings.webhook_delivery_retention_days
    if days <= 0:
        return {"webhook_deliveries_deleted": 0}
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    cutoff = now_utc - timedelta(days=days)

    q = db.query(WebhookDelivery).filter(WebhookDelivery.created_at < cutoff)
    count = q.count()
    q.delete(synchronize_session=False)
    write_audit(
        db,
        None,
        WEBHOOK_DELIVERY_AUDIT_ACTION,
        WEBHOOK_DELIVERY_AUDIT_RESOURCE,
        None,
        {"count": count, "retention_days": days, "cutoff": cutoff.isoformat()},
    )
    db.commit()
    logger.info(
        "webhook delivery retention cleanup days=%s cutoff=%s deleted=%s",
        days, cutoff, count,
    )
    return {"webhook_deliveries_deleted": count}


def maybe_run_webhook_delivery_cleanup(db) -> dict:
    """每日一次入口：未跑过今天则执行清理，否则跳过（幂等，供 tick 与测试调用）。"""
    from .config import settings

    if settings.webhook_delivery_retention_days <= 0:
        return {"skipped": "disabled"}
    if _webhook_delivery_retention_ran_today(db):
        return {"skipped": "already_ran_today"}
    return run_webhook_delivery_cleanup(db)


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
