"""定时任务核心：cron 校验 / 下次触发计算 / 参数占位符渲染 / 到期扫描执行。

时间口径：
- cron 表达式按任务自身时区（FlowSchedule.tz，IANA 名，默认 Asia/Shanghai）解释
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
from sqlalchemy.orm import load_only

from .runner import build_engine, build_flow_model, record_run, row_count

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc

# Run40-C：调度默认时区（存量数据 / 未指定时统一回落此值）
DEFAULT_TZ = "Asia/Shanghai"


def validate_tz(tz: str | None) -> str:
    """校验 IANA 时区名（zoneinfo 可加载），返回规范化后的值。

    空 / None 回落默认 Asia/Shanghai；非法抛 ValueError（带中文信息）。
    """
    tz = (tz or "").strip() or DEFAULT_TZ
    try:
        ZoneInfo(tz)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"时区无效: {tz}（{exc}）") from exc
    return tz


def _sh_now() -> datetime:
    """当前时间（Asia/Shanghai，带 tz）。"""
    return datetime.now(TZ)


def _snapshots(params: dict | None, result) -> tuple[dict | None, Any, dict | None, dict | None]:
    """S2：脱敏入参快照 + 输出预览 + M4 节点级输出摘要 + Run32-B 节点最终 SQL 回显
    （延迟 import，避免与 models 循环依赖）。"""
    from .run_snapshot import node_outputs_snapshot as build_node_outputs_snapshot
    from .run_snapshot import output_preview as build_output_preview
    from .run_snapshot import request_params_snapshot

    return (
        request_params_snapshot(params),
        build_output_preview(result.output),
        build_node_outputs_snapshot(result),
        getattr(result, "node_sqls", None) or None,
    )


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


def next_run(cron_expr: str, after: datetime, tz: str = DEFAULT_TZ) -> datetime:
    """after 之后的下一个触发点（返回带指定时区 tz 的 datetime）。

    croniter 6.x 不支持 tzinfo 构造参数，但 aware base datetime 会按
    其自身时区解释 cron（naive 则按 UTC）——因此这里先把 after 转换到
    目标时区再计算，返回值即为该时区的 aware datetime。
    """
    zone = ZoneInfo(tz)
    if after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    it = croniter(cron_expr, after.astimezone(zone))
    return it.get_next(datetime)


def next_run_utc(cron_expr: str, after_utc: datetime, tz: str = DEFAULT_TZ) -> datetime:
    """UTC 版：after_utc（naive 视为 UTC）之后的下一个触发点，按 tz 解释 cron，返回 naive UTC。"""
    if after_utc.tzinfo is None:
        after_utc = after_utc.replace(tzinfo=UTC)
    nxt = next_run(cron_expr, after_utc, tz=tz)
    return nxt.astimezone(UTC).replace(tzinfo=None)


def next_runs_preview(cron_expr: str, count: int = 3, tz: str = DEFAULT_TZ) -> list[str]:
    """未来 count 次触发时间预览（按 tz 时区，ISO 字符串）。

    Run20-D：供 GET /api/schedules/next_runs 使用——编辑弹窗输入合法 cron 后
    展示「下次运行」预告。调用方需先过 validate_cron 保证表达式合法。
    """
    it = croniter(cron_expr, datetime.now(ZoneInfo(tz)))
    out: list[str] = []
    for _ in range(count):
        out.append(it.get_next(datetime).isoformat())
    return out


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


def _schedule_tz(schedule) -> str:
    """调度生效时区：tz 字段为空（存量数据 / 旧库）回落默认 Asia/Shanghai。"""
    return (getattr(schedule, "tz", None) or "").strip() or DEFAULT_TZ


class _RecordedScheduleError(RuntimeError):
    """执行器异常已写回本次运行，轮询层无需另建失败记录。"""


def _run_schedule_engine(db, run_id, flow, params):
    """主任务和下游任务共用取消登记，异常也交回原运行行结算。"""
    from . import cancellation
    from .engine.dsl import RunResult
    from .runner import build_cancel_check

    cancellation.register(run_id)
    try:
        engine = build_engine(db, cancel_check=build_cancel_check(run_id, background=True))
        return engine.run(flow, params), None
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.error("schedule engine failed run_id=%s error=%s", run_id, str(exc)[:300])
        return RunResult(error=str(exc) or type(exc).__name__), exc
    finally:
        cancellation.finish(run_id)


def _settle_schedule_result(db, run, result) -> None:
    """与取消端点竞争同一行。终态和随后 record_run 的详情在同一事务提交。"""
    from .runner import settle_run

    if settle_run(db, run, error=bool(result.error), cancelled=result.cancelled) and not result.cancelled:
        result.cancelled = True
        result.error = "运行已取消"


def _current_schedule(db, schedule_id, updated_at, *, lock=False) -> bool:
    """按执行前保存的修订时间核对，包括参数、版本、下游或开关的修改。"""
    from .models import FlowSchedule

    query = db.query(FlowSchedule.id).filter(
        FlowSchedule.id == schedule_id, FlowSchedule.updated_at == updated_at
    )
    if lock:
        query = query.with_for_update()
    return query.first() is not None


def _advance_after_run(db, schedule, *, may_retry: bool) -> bool:
    """按结束时刻推进或重试。长任务执行期间被改动的排程由新配置决定。"""
    now = datetime.now(UTC).replace(tzinfo=None)
    retrying = may_retry and schedule.retries_used < (schedule.max_retries or 0)
    retries = schedule.retries_used + 1 if retrying else 0
    next_at = (
        now + timedelta(minutes=schedule.retry_delay_minutes) if retrying
        else next_run_utc(schedule.cron, now, tz=_schedule_tz(schedule))
    )
    schedule.next_run_at = next_at
    schedule.retries_used = retries
    return retrying


def execute_schedule(db, schedule) -> dict:
    """执行一次定时任务：加载版本 → 校验 → 引擎执行 → 写运行历史 → 推进 next_run_at。

    返回 {status, duration_ms, row_count, error}。自动触发先由 tick 认领，
    完成后再按结束时间计算下一次，手动执行仍可直接调用。
    Run 13 失败重试：max_retries > 0 且执行失败时，不推进到下一周期，
    而是延迟 retry_delay_minutes 后重试（retries_used 递增）；重试耗尽或成功后
    恢复常规推进。
    """
    from .models import Flow as FlowORM, FlowVersion

    # 引擎异常回滚会使 Session 中的对象过期，不能等运行结束才读出旧版本。
    schedule_id, started_revision = schedule.id, schedule.updated_at
    flow = db.get(FlowORM, schedule.flow_id, options=[
        load_only(FlowORM.name, FlowORM.deleted_at, FlowORM.archived, FlowORM.owner_id)
    ])
    # H6：软删除流程的定时任务不执行（与「流程不存在」同一语义，恢复后原样可跑）
    if flow is None or flow.deleted_at is not None:
        raise ValueError("流程不存在或已删除")
    # N1：归档流程防御性跳过——即使有遗漏的 enabled 调度（历史遗留或手动
    # 重新启用）也不触发运行；推进 next_run_at 避免每次 tick 反复命中。
    if flow.archived:
        logger.warning(
            "schedule skipped (flow archived) schedule_id=%s flow_id=%s version=%s",
            schedule.id,
            schedule.flow_id,
            schedule.version,
        )
        if _current_schedule(db, schedule_id, started_revision, lock=True):
            _advance_after_run(db, schedule, may_retry=False)
        db.commit()
        return {"status": "skipped", "reason": "archived"}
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
    # Run40-C：占位符渲染与 cron 同口径——按任务时区取当天日期
    params = render_params(schedule.params or {}, now=datetime.now(ZoneInfo(_schedule_tz(schedule))))
    # U2：同流程并发互斥——占用中跳过本次调度并记日志（不阻断 tick 循环、不重试）。
    # 跳过时照常推进到下一周期并清零重试计数（与成功路径一致），避免下个 tick
    # 立即重扫同一到期任务造成空转；「手动立即运行」同样返回 skipped 状态。
    from .runner import acquire_flow_run, release_flow_run

    flow_id = schedule.flow_id
    if not acquire_flow_run(flow_id):
        logger.warning(
            "schedule run skipped flow busy schedule_id=%s flow_id=%s version=%s",
            schedule.id,
            schedule.flow_id,
            schedule.version,
        )
        if _current_schedule(db, schedule_id, started_revision, lock=True):
            _advance_after_run(db, schedule, may_retry=False)
        db.commit()
        return {
            "status": "skipped",
            "reason": "flow_busy",
            "schedule_id": schedule.id,
            "flow_id": schedule.flow_id,
        }
    try:
        # L2：先落 running 行（拿 run_id 供监控页取消），执行结束复用该行写终态
        from .runner import start_run

        run = start_run(
            db,
            flow_id=schedule.flow_id,
            version=schedule.version,
            source="schedule",
            schedule_id=schedule.id,
            params_keys=list(params.keys()),
            params=params,
        )
        result, engine_error = _run_schedule_engine(db, run.id, f, params)
    finally:
        release_flow_run(flow_id)

    # 先生成快照，再更新状态，避免持写锁处理大型结果。
    _masked_params, _preview, _node_outputs, _node_sqls = _snapshots(params, result)
    _settle_schedule_result(db, run, result)
    # L2：被取消不算执行失败——不触发失败重试与失败通知
    failed = bool(result.error) and not result.cancelled
    current = _current_schedule(db, schedule_id, started_revision, lock=True)
    retrying = current and _advance_after_run(db, schedule, may_retry=failed and engine_error is None)

    record_run(
        db,
        run=run,
        flow_id=flow_id,
        version=run.version,
        source="schedule",
        schedule_id=schedule_id,
        status="cancelled" if result.cancelled else ("ok" if not result.error else "error"),
        duration_ms=result.duration_ms,
        error=result.error or "",
        row_count=row_count(result.output),
        params_keys=list(params.keys()),
        params=params,
        node_outputs=_node_outputs,
        node_sqls=_node_sqls,
        node_durations=result.node_durations,
        request_params_masked=_masked_params,
        output_preview=_preview,
    )
    # F7：失败且重试耗尽（或未配置重试）→ 站内通知（同任务 1 小时内去重）；取消不通知。
    # Run35-F：按 schedule.notify_on_failure 短路——false 时跳过外部告警推送
    # （企微/钉钉/Webhook），站内通知保留；true（默认）沿用全局通道现状。
    # record_run 已提交运行历史和本轮排程。只对仍属于本次配置的任务更新失败计数。
    if current and (failed or schedule.consecutive_failures):
        current = _current_schedule(db, schedule_id, schedule.updated_at, lock=True)
    if current and failed and not retrying:
        from .notify import notify_schedule_failed

        notify_schedule_failed(
            db, schedule, result.error or "执行失败",
            push_external=bool(schedule.notify_on_failure),
        )
        # Run30-F：最终失败计 1 次连续失败；达阈值自动暂停（熔断）
        _count_failure_and_maybe_pause(db, schedule)
    elif current and not result.error and not result.cancelled:
        # 成功（status=ok）→ 连续失败计数清零；重试中（failed 但 retrying）与
        # 取消均不动计数（不增不清）
        schedule.consecutive_failures = 0
        # Run41-E：行数差异告警（数据对账通知）——成功路径一行调用，独立函数见下。
        # 与 Run41-B 的下游触发函数分区：B 管调度链触发，E 管差异告警，互不调用。
        _maybe_notify_row_change(
            db,
            flow_id=schedule.flow_id,
            run_id=run.id,
            new_count=row_count(result.output),
            user_id=schedule.owner_id,
        )
    db.commit()
    if failed and engine_error is not None:
        # 保留手动运行的异常响应，并让轮询层复用已写入的失败记录。
        raise _RecordedScheduleError(result.error) from engine_error
    # Run41-B：调度链——「调度记录推进后」触发下游（与 Run41-E 在「运行完成记录处」
    # 的差异检测分区，互不调用对方代码）。仅成功触发：失败/取消/重试中不触发下游，
    # 符合数据链「上游没产出、下游没得消费」语义（设计决策见卡 comment）。
    if (current and not result.error and not result.cancelled and schedule.downstream_flow_id
            and _current_schedule(db, schedule_id, schedule.updated_at)):
        trigger_downstream_flow(db, schedule, params, depth=0)
    if result.error:
        logger.warning(
            "schedule run failed schedule_id=%s flow_id=%s version=%s status=error duration_ms=%s error=%s retrying=%s consecutive_failures=%s",
            schedule.id,
            schedule.flow_id,
            schedule.version,
            result.duration_ms,
            result.error[:300],
            retrying,
            schedule.consecutive_failures,
        )
    else:
        logger.info(
            "schedule run end schedule_id=%s flow_id=%s version=%s status=ok duration_ms=%s rows=%s consecutive_failures=%s",
            schedule.id,
            schedule.flow_id,
            schedule.version,
            result.duration_ms,
            row_count(result.output),
            schedule.consecutive_failures,
        )
    return {
        "status": "cancelled" if result.cancelled else ("ok" if not result.error else "error"),
        "duration_ms": result.duration_ms,
        "row_count": row_count(result.output),
        "error": result.error,
        "retrying": retrying,
        "retries_used": schedule.retries_used,
        "consecutive_failures": schedule.consecutive_failures,
        "auto_paused": not schedule.enabled,
    }


def _count_failure_and_maybe_pause(db, schedule) -> None:
    """Run30-F：连续失败计数 + 达到阈值自动暂停（熔断）。

    每次「最终失败」（重试耗尽 / 未配置重试 / tick 执行异常）计数 +1——
    单次触发内的多次重试只算 1 次最终失败（计数点在重试分支之外）。
    计数 ≥ 阈值（settings_store 可配 `schedule_auto_pause_threshold`，默认 5）
    → 自动 enabled=False + next_run_at 置空 + 站内通知（文案注明次数与阈值）
    + 审计（system 行为）+ 日志。手动 PATCH enabled=true 时计数清零（routers）。
    与调用方同一事务，不自行 commit。
    """
    from .audit import write_audit
    from .notify import notify_schedule_auto_paused
    from .settings_store import get_schedule_auto_pause_threshold

    schedule.consecutive_failures = (schedule.consecutive_failures or 0) + 1
    threshold = get_schedule_auto_pause_threshold(db)
    if schedule.consecutive_failures < threshold:
        return
    # 熔断：停用 + 清空下次触发，杜绝每周期反复失败刷通知
    schedule.enabled = False
    schedule.next_run_at = None
    notify_schedule_auto_paused(db, schedule, schedule.consecutive_failures, threshold)
    write_audit(
        db,
        None,
        action="auto_pause",
        resource_type="schedule",
        resource_id=schedule.id,
        detail={
            "username": "system",
            "reason": "auto_pause",
            "consecutive_failures": schedule.consecutive_failures,
            "threshold": threshold,
        },
    )
    logger.warning(
        "schedule auto-paused schedule_id=%s flow_id=%s consecutive_failures=%s threshold=%s",
        schedule.id,
        schedule.flow_id,
        schedule.consecutive_failures,
        threshold,
    )


# ============ Run41-E：调度运行行数差异告警（本卡新增区段；与 Run41-B 的下游触发
# 独立函数分区：B 管调度链，E 管差异告警，各自独立不互相调用）============
# 数据对账场景：ETL 后行数骤变（如上游表被清空/全量重灌）目前只能人肉盯监控页。
# 每次调度运行成功记录后，与同一流程上一次成功运行对比行数，相对差异超过
# 全局阈值（settings_store row_change_threshold_percent，默认 50%，0 = 关闭）
# → 站内通知（kind=row_change，title/body 带两次行数与 run_id 跳转语义），
# 按既有 owner 归属（schedule.owner_id，缺失则跳过）。
KIND_ROW_CHANGE = "row_change"


def _maybe_notify_row_change(
    db,
    *,
    flow_id: int,
    run_id: int,
    new_count: int,
    user_id: int | None,
) -> None:
    """Run41-E：行数差异告警（数据对账通知）——独立函数，不修改 notify.py 既有函数。

    - 阈值：settings_store `row_change_threshold_percent`（默认 50；0 = 关闭）；
    - 对比基准：同一流程最近一次（非当前 run 的）成功运行（status=ok）的
      row_count，按 id 倒序取最新一条——首次运行（无基准）不告警；
    - 相对差异百分比 = |new - old| / max(old, 1) × 100，> 阈值才告警；
    - 只写站内通知（复用 notify.create_notification 仅 import 不修改；row_change
      不在外部告警 kind 集合，不走企微/钉钉/Webhook 推送）；
    - 与调用方同一事务，不自行 commit（create_notification 只 flush）。
    """
    if user_id is None:
        return
    from .models import Flow, FlowRun
    from .notify import create_notification
    from .settings_store import get_row_change_threshold_percent

    threshold = get_row_change_threshold_percent(db)
    if threshold <= 0:
        return  # 0 = 关闭差异告警
    old = (
        db.query(FlowRun.row_count)
        .filter(
            FlowRun.flow_id == flow_id,
            FlowRun.id != run_id,
            FlowRun.status == "ok",
        )
        .order_by(FlowRun.id.desc())
        .first()
    )
    if old is None:
        return  # 首次运行（无上一次成功运行基准）不告警
    old_count = old[0] or 0
    diff_pct = abs(new_count - old_count) / max(old_count, 1) * 100
    if diff_pct <= threshold:
        return  # 差异 ≤ 阈值不告警
    flow = db.get(Flow, flow_id, options=[load_only(Flow.name)])
    flow_name = flow.name if flow else f"流程 #{flow_id}"
    create_notification(
        db,
        user_id=user_id,
        kind=KIND_ROW_CHANGE,
        title=f"行数异常：流程「{flow_name}」本次 {new_count} 行，上次 {old_count} 行",
        body=f"行数变化 {diff_pct:.0f}%（阈值 {threshold}%），请检查数据源或流程逻辑。"
        f"运行 #{run_id} 详情见运行监控。",
        flow_id=flow_id,
    )
    logger.warning(
        "row_change alert flow_id=%s run_id=%s new_count=%s old_count=%s diff_pct=%.1f%% threshold=%s%% user_id=%s",
        flow_id,
        run_id,
        new_count,
        old_count,
        diff_pct,
        threshold,
        user_id,
    )


def _cleanup_by_days(
    db,
    *,
    model,
    resource_type: str,
    days: int,
    trigger: str,
    status_filter=None,
) -> dict:
    """保留清理通用骨架：按保留天数删旧记录（0 = 不清理）。

    - status_filter：可选状态白名单（如 flow_runs 只删终态，避免与在飞运行互斥）；
    - 幂等：无过期记录时 deleted=0，不写自审——避免空清理每 30s 刷一条审计，
      反而把 audit_logs 越清越多；
    - 自审：实际删除 > 0 时写一条 audit_logs.cleanup 记录（谁触发 / 删了多少 /
      保留天数 / 截止时间），user_id 为空 + detail.username=system 标识系统行为；
    - 异常不阻断：任何异常仅记录日志并返回 error 字段，不影响 tick 其余任务。
    """
    from .audit import write_audit

    if not days or days <= 0:
        return {"deleted": 0, "retention_days": days, "skipped": True}
    try:
        cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
        q = db.query(model).filter(model.created_at < cutoff)
        if status_filter is not None:
            q = q.filter(status_filter)
        deleted = q.delete(synchronize_session=False)
        if deleted > 0:
            write_audit(
                db,
                None,
                action="cleanup",
                resource_type=resource_type,
                detail={
                    "username": "system",
                    "trigger": trigger,
                    "deleted": deleted,
                    "retention_days": days,
                    "cutoff": cutoff.isoformat(),
                },
            )
        return {"deleted": deleted, "retention_days": days}
    except Exception as exc:  # noqa: BLE001
        logger.error("cleanup %s failed error=%s", resource_type, str(exc)[:300], exc_info=True)
        return {"deleted": 0, "retention_days": days, "error": str(exc)}


def audit_cleanup(db, trigger: str = "scheduler") -> dict:
    """U1：审计日志保留清理——删除 audit_retention_days 天前的记录（0 = 不清理）。

    Run22-B：保留天数改为读 DB 键值表覆盖值（未设置回落 config/env 默认），
    并支持手动触发（设置页「立即清理」，trigger=manual）。
    """
    from .models import AuditLog
    from .settings_store import get_retention_days

    days = get_retention_days(db, "audit_retention_days")
    return _cleanup_by_days(
        db, model=AuditLog, resource_type="audit_log", days=days, trigger=trigger
    )


def runs_cleanup(db, trigger: str = "scheduler") -> dict:
    """Run22-B：运行历史保留清理——删除 runs_retention_days 天前的记录（0 = 不清理）。

    只删终态（ok/error/rate_limited/cancelled），保留 running——避免与在飞运行互斥。
    """
    from .models import FlowRun
    from .settings_store import get_retention_days

    days = get_retention_days(db, "runs_retention_days")
    return _cleanup_by_days(
        db,
        model=FlowRun,
        resource_type="flow_run",
        days=days,
        trigger=trigger,
        status_filter=FlowRun.status != "running",
    )


def notifications_cleanup(db, trigger: str = "scheduler") -> dict:
    """Run22-B：站内通知保留清理——删除 notifications_retention_days 天前的记录（0 = 不清理）。

    通知是不可变事件（无在飞状态），直接按创建时间删除。
    """
    from .models import Notification
    from .settings_store import get_retention_days

    days = get_retention_days(db, "notifications_retention_days")
    return _cleanup_by_days(
        db, model=Notification, resource_type="notification", days=days, trigger=trigger
    )


def sessions_cleanup(db, trigger: str = "scheduler") -> dict:
    """Run48-A：登录会话行保留清理——删除 sessions_retention_days 天前且对应 JWT 已过
    TTL 的 user_sessions 行（0 = 不清理）。

    背景：user_sessions 行只在这三处被删——登出（auth.logout 删当前行）、本人撤销
    （auth.revoke_session）、管理员强制下线（users.revoke_user_sessions 清空该用户
    全部行）；session TTL 只在 get_current_user 校验时判过期，过期行永远留在表里。
    本函数补齐定时回收一环（与 audit/runs/notifications/webhook 四类同骨架）：

    - 过期口径双条件：created_at < 保留窗口 cutoff（行龄超保留天数）且
      created_at < now - session_ttl_minutes（该行对应 JWT 已自然过期——签发时
      exp = created_at + TTL，TTL 内仍活跃的会话即使行龄超窗口也不删）；
    - 复用 _cleanup_by_days 骨架（status_filter 承载 TTL 条件），自审
      action=cleanup resource_type=user_session，空清理不写自审；
    - 与调用方同一事务，不自行 commit。
    """
    from .models import UserSession
    from .settings_store import get_retention_days, get_session_ttl_minutes

    days = get_retention_days(db, "sessions_retention_days")
    ttl_cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(
        minutes=get_session_ttl_minutes(db)
    )
    return _cleanup_by_days(
        db,
        model=UserSession,
        resource_type="user_session",
        days=days,
        trigger=trigger,
        status_filter=UserSession.created_at < ttl_cutoff,
    )


def datasource_test_log_cleanup(db, trigger: str = "scheduler") -> dict:
    """Run48-B：数据源测试日志保留清理——删除 datasource_test_log_retention_days 天前的
    记录（0 = 不清理）。

    测试连接历史（Run42-D 起每次测试成功/失败都落行、只增不删）随活跃数据源长期
    累积无界膨胀——本函数按 created_at 早于保留窗口即删（tested_at 与 created_at
    同写入时刻，统一按 created_at 口径，与 _cleanup_by_days 骨架一致）。日志行无
    在飞状态，直接删除；实际删除时由骨架写 action=cleanup 自审（空清理不刷审计）。
    """
    from .models import DataSourceTestLog
    from .settings_store import get_retention_days

    days = get_retention_days(db, "datasource_test_log_retention_days")
    return _cleanup_by_days(
        db,
        model=DataSourceTestLog,
        resource_type="datasource_test_log",
        days=days,
        trigger=trigger,
    )


def tick_form_sync() -> dict:
    """扫描并执行所有到期的表单同步任务。

    查询所有 enabled=1 的 FormSyncConfig，检查是否到达下次同步时间
    （last_synced_at + sync_interval_minutes <= now），是则执行同步。
    由 Celery beat 定期调用（每 60s）。
    """
    from .db import SessionLocal
    from .models.form_sync import FormSyncConfig

    executed: list[dict] = []
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    with SessionLocal() as db:
        configs = db.query(FormSyncConfig).filter(FormSyncConfig.enabled.is_(True)).all()
        for cfg in configs:
            if cfg.last_synced_at is None:
                # 从未同步：立即执行
                due = True
            else:
                # 计算下次同步时间
                from datetime import timedelta
                next_sync = cfg.last_synced_at + timedelta(minutes=cfg.sync_interval_minutes)
                due = next_sync.replace(tzinfo=None) <= now_utc.replace(tzinfo=None)
            if not due:
                continue
            try:
                from .services.form_sync_service import sync_form_responses
                result = sync_form_responses(cfg.form_id, db)
                executed.append({
                    "form_id": cfg.form_id,
                    "platform": cfg.platform,
                    "status": "success" if result.success else "failed",
                    "count": result.record_count,
                })
            except Exception as e:
                executed.append({
                    "form_id": cfg.form_id,
                    "status": "error",
                    "error": str(e)[:300],
                })
    return {"executed": executed}


def _claim_due_schedule(db, candidate):
    """同一触发点只允许一个轮询者推进。未提交前可连同跳过标记、审计一起回滚。"""
    from .models import FlowSchedule

    next_at = next_run_utc(candidate.cron, datetime.now(UTC), tz=_schedule_tz(candidate))
    claimed = (
        db.query(FlowSchedule)
        .filter(
            FlowSchedule.id == candidate.id,
            FlowSchedule.enabled.is_(True),
            FlowSchedule.next_run_at == candidate.next_run_at,
            FlowSchedule.updated_at == candidate.updated_at,
        )
        .update({FlowSchedule.next_run_at: next_at}, synchronize_session=False)
    )
    if not claimed:
        # 已被另一轮认领，或等待期间用户改了配置。下一轮按最新配置判定。
        db.rollback()
        return None
    # 只有认领成功的任务才加载参数。此时写事务仍持有当前任务，读取本次执行配置。
    return db.get(FlowSchedule, candidate.id, populate_existing=True)


def tick_due_schedules() -> dict:
    """扫描并执行所有到期任务。Celery beat 每 30s 调用一次；测试可直接调用。"""
    from .db import SessionLocal
    from .models import FlowSchedule

    executed: list[dict] = []
    with SessionLocal() as db:
        now_utc = datetime.now(UTC).replace(tzinfo=None)
        due = (
            db.query(
                FlowSchedule.id, FlowSchedule.flow_id, FlowSchedule.next_run_at, FlowSchedule.updated_at,
                FlowSchedule.cron, FlowSchedule.tz,
            )
            .filter(FlowSchedule.enabled.is_(True), FlowSchedule.next_run_at <= now_utc)
            .order_by(FlowSchedule.next_run_at, FlowSchedule.id)
            .all()
        )
        for candidate in due:
            try:
                s = _claim_due_schedule(db, candidate)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                logger.exception("schedule claim failed schedule_id=%s", candidate.id)
                executed.append({
                    "schedule_id": candidate.id, "flow_id": candidate.flow_id,
                    "status": "error", "error": str(exc),
                })
                continue
            if s is None:
                continue
            # Run44-B：跳过下一次运行——维护窗口/节假日单次跳过。
            # 标记由「下次 cron 触发」消费（手动立即运行不消费）：跳过本次执行 +
            # 自动清除标记 + 推进到下一周期（跳过后续正常排程）+ 审计 + 站内通知。
            # 只清标记不动重试/熔断计数：跳过不是失败，也不消耗重试额度。
            if getattr(s, "skip_next_run", False):
                from .audit import write_audit
                from .notify import KIND_SCHEDULE_SKIPPED, create_notification

                s.skip_next_run = False
                write_audit(
                    db, None, "schedule_skip_consumed", "schedule", s.id,
                    {"name": s.name, "username": "system"},
                )
                if s.owner_id:
                    create_notification(
                        db,
                        user_id=s.owner_id,
                        kind=KIND_SCHEDULE_SKIPPED,
                        title=f"已跳过：「{s.name}」本次运行",
                        body=f"定时任务「{s.name}」本次触发已跳过（已恢复，下次运行按正常排程触发）。",
                        flow_id=s.flow_id,
                        schedule_id=s.id,
                        push_external=False,
                    )
                db.commit()
                executed.append(
                    {"schedule_id": s.id, "flow_id": s.flow_id, "status": "skipped", "reason": "skip_next_run"}
                )
                logger.info(
                    "schedule run skipped (skip_next_run) schedule_id=%s flow_id=%s version=%s",
                    s.id, s.flow_id, s.version,
                )
                continue
            # 执行前释放写锁，避免长流程阻塞其他调度或独立连接的流程互斥锁。
            db.commit()
            claimed_at = s.updated_at
            try:
                r = execute_schedule(db, s)
                r["schedule_id"] = s.id
                r["flow_id"] = s.flow_id
                executed.append(r)
            except _RecordedScheduleError as exc:
                executed.append({"schedule_id": s.id, "flow_id": s.flow_id, "status": "error", "error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                # 执行异常也推进时间，并记录失败（不阻断其它任务）
                from .notify import notify_schedule_failed

                db.rollback()
                logger.error(
                    "schedule tick exception schedule_id=%s flow_id=%s error=%s",
                    s.id,
                    s.flow_id,
                    str(exc)[:300],
                )
                current = _current_schedule(db, candidate.id, claimed_at, lock=True)
                if current and s.enabled and s.next_run_at and s.next_run_at <= datetime.now(UTC).replace(tzinfo=None):
                    _advance_after_run(db, s, may_retry=False)
                record_run(
                    db,
                    flow_id=s.flow_id,
                    version=s.version,
                    source="schedule",
                    schedule_id=s.id,
                    status="error",
                    error=str(exc),
                )
                # F7：异常同样视为失败（无重试机会）→ 站内通知；
                # Run30-F：同样计 1 次连续失败，达阈值自动暂停（流程被删/改坏等
                # 场景正是反复失败刷屏的主要来源，熔断同样适用）
                # Run35-F：按 s.notify_on_failure 短路外部推送（站内通知保留）
                if current:
                    notify_schedule_failed(
                        db, s, str(exc), push_external=bool(s.notify_on_failure)
                    )
                    _count_failure_and_maybe_pause(db, s)
                db.commit()
                executed.append({"schedule_id": s.id, "flow_id": s.flow_id, "status": "error", "error": str(exc)})
        # F7：API Key 预警扫描（即将过期 / 已过期 / 用量接近上限）→ 站内通知。
        # 挂在 tick 里复用既有 Celery beat 触发，不新增触发器。
        from .notify import scan_key_warnings

        scan_key_warnings(db)
        # U1：审计日志保留清理（audit_retention_days 天前的记录；0 = 不清理）。
        # Run22-B：运行历史 / 站内通知保留清理同挂此处（保留天数均读 DB 键值表，
        # 未设置回落默认）；Run48-A：登录会话行保留清理同挂此处（与 audit/runs/
        # notifications 并列，四类清理按表分区、互不干扰）；异常内部兜底不外抛。
        audit_cleanup(db)
        runs_cleanup(db)
        notifications_cleanup(db)
        sessions_cleanup(db)
        # Run48-B：数据源测试日志保留清理（datasource_test_log_retention_days 天前的
        # 记录；0 = 不清理）——与上述四类并列挂在主 tick 清理序列（30s 一次 tick，
        # 幂等：空清理不刷审计；异常内部兜底不外抛）。
        datasource_test_log_cleanup(db)
        db.commit()
    # Q2 数据保留：每日一次自动清理（运行历史 / 过期分享）。独立 try/except——
    # 清理异常只记日志，不阻断本 tick 的其它任务（与 per-schedule 模式一致）。
    # 幂等：同一天第二次 tick 由 maybe_run_retention 的 audit 判重直接跳过。
    try:
        with SessionLocal() as db:
            maybe_run_retention(db)
    except Exception as exc:  # noqa: BLE001
        logger.error("retention cleanup exception error=%s", str(exc)[:300])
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


# ============ T2 Webhook 投递日志保留：每日一次自动清理（本卡新增区段，与 Q2 flow_run/flow_share 保留逻辑分区）============
#
# 方案 A（与 Q2 同构）：调度器每日清理 webhook_deliveries 中 created_at 早于
# 保留窗口的行，删除量落 audit（action="retention"，resource_type="webhook_delivery"）。
# 与 Q2 的判重差异：本卡的「今天已跑」判定额外过滤 resource_type，避免被 Q2
# 的 flow_run/flow_share 保留记录误判；反向干扰（Q2 判重只看 action）由
# tick 内的叠加顺序保证（本块在 Q2 块之后执行）。
#
# Run40-F：保留天数改为读 DB 键值表 webhook_deliveries_retention_days（设置页
# 可运行时调整，未设置回落 config.webhook_delivery_retention_days 默认 30，
# 0 = 不清理——Run47-C 对齐 audit 口径；env DATASAIL_WEBHOOK_DELIVERY_RETENTION_DAYS
# 可覆盖部署默认）。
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
    from .models import WebhookDelivery
    from .settings_store import get_retention_days

    # Run40-F：读 DB 键值表（未设置回落 config 默认 30，0 = 不清理），设置页可运行时调整
    days = get_retention_days(db, "webhook_deliveries_retention_days")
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
    from .settings_store import get_retention_days

    # Run40-F：保留天数读 DB 键值表（未设置回落 config 默认 30，0 = 不清理）
    if get_retention_days(db, "webhook_deliveries_retention_days") <= 0:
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


# ============ Run41-B 调度链：运行成功后自动触发下游流程（本卡新增区段）============
#
# 数据链场景（A 流程产出 → B 流程消费）的自动化：调度运行成功后可自动触发下游
# 流程一次，无需人工/外部编排。与 Run41-E 的分区约定：E 在「运行完成记录处」
# 新增差异检测独立函数，本卡在「调度记录推进后」新增下游触发独立函数，两者
# 互不调用对方代码、各自新增函数不改动对方行。
#
# 语义（设计决策，见卡 comment）：
# - 仅成功触发：失败 / 取消 / 重试中不触发下游——上游没产出，下游没得消费；
# - 下游以 source='schedule' 跑其最新已发布版本（schedule_id 不落——链触发运行
#   不属于任何调度的周期，避免污染各调度的「上次运行」精确关联）；
# - 参数：下游无入参 → 空参；有入参 → 同名透传；缺参用默认值（与试运行同语义）；
# - 防环：链深度上限 CHAIN_MAX_DEPTH（连续触发计数，超限拒绝 + 警告日志）；
#   自指 / 成环（A→B→A）在创建/更新接口 DFS 校验拒绝，此处深度计数为兜底；
# - 并发互斥：复用 acquire_flow_run 非阻塞认领——下游被占用则本次跳过 + 日志，
#   不阻塞、不排队；
# - 链续接：下游运行成功后，若该流程自身有声明 downstream 的调度，以 depth+1
#   继续触发（A→B→C 由 SA.downstream=B 与 SB.downstream=C 两级声明组成）。
# - 异常兜底：单跳内任何异常记日志并中断本跳（下游未触发），不抛给 execute_schedule。

CHAIN_MAX_DEPTH = 5  # 链深度上限：连续下游触发计数（0 起算，depth>=5 拒绝下一跳）


def _chain_schedule_of(db, flow_id: int):
    """流程的「链续接调度」：flow_id 对应调度中带 downstream_flow_id 的第一条（按 id 升序）。

    Run41-B：下游流程运行成功后，若它自身有调度声明了下游，则链继续往下走。
    调度 enabled 状态不影响链续接——downstream_flow_id 是链配置声明，不是 cron 启停。
    """
    from .models import FlowSchedule

    return (
        db.query(FlowSchedule)
        .filter(FlowSchedule.flow_id == flow_id, FlowSchedule.downstream_flow_id.isnot(None))
        .order_by(FlowSchedule.id.asc())
        .first()
    )


def _start_param_names(dsl: dict) -> set[str]:
    """DSL 开始节点声明的参数名集合（空 = 流程无入参）。"""
    for n in dsl.get("nodes", []):
        if n.get("type") == "start":
            return {p.get("name") for p in n.get("config", {}).get("params", []) if p.get("name")}
    return set()


def trigger_downstream_flow(db, schedule, upstream_params: dict, depth: int = 0) -> dict:
    """Run41-B：调度链——本调度运行成功后，自动触发下游流程一次（source='schedule'）。

    返回 {triggered: bool, reason/status, downstream_flow_id}；所有异常内部兜底，
    不抛给调用方（execute_schedule / tick 不受单跳失败影响）。
    """
    from .models import Flow as FlowORM, FlowVersion

    downstream_flow_id = getattr(schedule, "downstream_flow_id", None)
    if not downstream_flow_id:
        return {"triggered": False, "reason": "no_downstream"}
    if depth >= CHAIN_MAX_DEPTH:
        logger.warning(
            "schedule chain depth limit reached schedule_id=%s flow_id=%s downstream_flow_id=%s depth=%s max=%s",
            schedule.id, schedule.flow_id, downstream_flow_id, depth, CHAIN_MAX_DEPTH,
        )
        return {"triggered": False, "reason": "depth_limit"}
    flow = db.get(FlowORM, downstream_flow_id, options=[
        load_only(FlowORM.name, FlowORM.deleted_at, FlowORM.archived, FlowORM.current_version, FlowORM.owner_id)
    ])
    if flow is None or flow.deleted_at is not None or flow.archived:
        logger.warning(
            "schedule chain downstream unavailable schedule_id=%s downstream_flow_id=%s",
            schedule.id, downstream_flow_id,
        )
        return {"triggered": False, "reason": "downstream_unavailable"}
    if not flow.current_version:
        logger.warning(
            "schedule chain downstream not published schedule_id=%s downstream_flow_id=%s",
            schedule.id, downstream_flow_id,
        )
        return {"triggered": False, "reason": "not_published"}
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == downstream_flow_id, FlowVersion.version == flow.current_version)
        .first()
    )
    if version_row is None:
        return {"triggered": False, "reason": "not_published"}

    # 参数：下游无入参 → 空参；有入参 → 同名透传（缺参用默认值，与试运行同语义）
    declared = _start_param_names(version_row.dsl)
    downstream_params = (
        {k: v for k, v in (upstream_params or {}).items() if k in declared} if declared else {}
    )

    # 并发互斥：复用 acquire_flow_run 非阻塞认领——下游被占用则本次跳过+日志，不阻塞
    from .runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(downstream_flow_id):
        logger.warning(
            "schedule chain downstream busy schedule_id=%s downstream_flow_id=%s depth=%s",
            schedule.id, downstream_flow_id, depth,
        )
        return {"triggered": False, "reason": "downstream_busy"}

    logger.info(
        "schedule chain trigger schedule_id=%s flow_id=%s downstream_flow_id=%s version=%s depth=%s",
        schedule.id, schedule.flow_id, downstream_flow_id, flow.current_version, depth,
    )
    try:
        # L2：先落 running 行（拿 run_id 供监控页取消），执行结束复用该行写终态——
        # 与 execute_schedule 同源的引擎调用链（start_run → engine.run → record_run）
        from .runner import start_run

        f = build_flow_model(flow.id, flow.name, version_row.dsl)
        run = start_run(
            db,
            flow_id=downstream_flow_id,
            version=flow.current_version,
            source="schedule",
            params_keys=list(downstream_params.keys()),
            params=downstream_params,
        )
        result, _ = _run_schedule_engine(db, run.id, f, downstream_params)
    finally:
        release_flow_run(downstream_flow_id)

    _masked_params, _preview, _node_outputs, _node_sqls = _snapshots(downstream_params, result)
    _settle_schedule_result(db, run, result)
    record_run(
        db,
        run=run,
        flow_id=downstream_flow_id,
        version=run.version,
        source="schedule",
        status="cancelled" if result.cancelled else ("ok" if not result.error else "error"),
        duration_ms=result.duration_ms,
        error=result.error or "",
        row_count=row_count(result.output),
        params_keys=list(downstream_params.keys()),
        params=downstream_params,
        node_outputs=_node_outputs,
        node_sqls=_node_sqls,
        node_durations=result.node_durations,
        request_params_masked=_masked_params,
        output_preview=_preview,
    )
    db.commit()
    if result.cancelled:
        return {"triggered": True, "status": "cancelled", "downstream_flow_id": downstream_flow_id}
    if result.error:
        logger.warning(
            "schedule chain downstream failed schedule_id=%s downstream_flow_id=%s depth=%s error=%s",
            schedule.id, downstream_flow_id, depth, result.error[:300],
        )
        return {"triggered": True, "status": "error", "downstream_flow_id": downstream_flow_id}

    # 链续接：下游运行成功后，若该流程自身有声明 downstream 的调度 → depth+1 继续
    logger.info(
        "schedule chain downstream ok schedule_id=%s downstream_flow_id=%s depth=%s rows=%s",
        schedule.id, downstream_flow_id, depth, row_count(result.output),
    )
    nxt = _chain_schedule_of(db, downstream_flow_id)
    if nxt is not None:
        return {
            "triggered": True,
            "status": "ok",
            "downstream_flow_id": downstream_flow_id,
            "next": trigger_downstream_flow(db, nxt, downstream_params, depth=depth + 1),
        }
    return {"triggered": True, "status": "ok", "downstream_flow_id": downstream_flow_id}
