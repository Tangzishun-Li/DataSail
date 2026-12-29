"""定时任务：CRUD + 立即运行 + 最近运行。

- 任务绑定「已发布流程版本」（与开放端口同一套版本体系）
- cron 按 Asia/Shanghai 时区解释，next_run_at 由 scheduler 维护
- 立即运行同步执行（不依赖 Celery）；周期触发依赖 Celery beat（docker compose 已内置）
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, load_only

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import Flow, FlowRun, FlowSchedule, FlowVersion, User
from ..scheduler import (
    DEFAULT_TZ,
    _schedule_tz,
    execute_schedule,
    next_run_utc,
    next_runs_preview,
    validate_cron,
    validate_tz,
)
from ..schemas import ScheduleCreate, ScheduleOut, SchedulePatch, ScheduleSkipPatch
from ..services.change_log import record_change
from ..services.run_queries import run_window
from ..settings_store import get_schedule_auto_pause_threshold
from .deps import (
    get_current_user,
    get_owned_or_404,
    org_ids_of,
    resolve_org_id,
)

router = APIRouter(prefix="/api/schedules", tags=["schedules"])


# P2-E：调度改动记录统一记到所属流程的 change_log 行上（org_id 取流程归属）——
# 调度是流程的附属资产，组织时间线上挂在 flow 实体下更可读。
def _record_schedule_change(
    db: Session, *, actor: User, schedule, action: str,
    summary: str | None = None, diff: dict | None = None,
) -> None:
    flow = db.get(Flow, schedule.flow_id, options=[load_only(Flow.org_id, Flow.name, Flow.current_version)])
    record_change(
        db, actor=actor, entity=schedule, action=action, entity_type="schedule",
        summary=summary, diff=diff,
        org_id=getattr(flow, "org_id", None) if flow is not None else None,
    )


def _row(
    db: Session,
    s: FlowSchedule,
    flow_name: str = "",
    last_run: FlowRun | None = None,
    flow_latest_version: str = "",
    auto_pause_threshold: int | None = None,
    run_stats: tuple[int, int] | None = None,
    downstream_flow_name: str = "",
) -> dict:
    """序列化单条调度。last_run 为该任务最近一次运行（source=schedule 且 schedule_id 匹配），
    None 表示从未运行——last_run_at/last_status/last_duration_s/last_run_id 全为 None。
    flow_latest_version 为流程当前已发布版本（N5：调度绑定版本落后提示用）。
    auto_pause_threshold 为当前生效的连续失败自动暂停阈值（Run30-F，前端 tooltip 用；
    未传时按调用点现读 settings_store，保证单条响应口径一致）。
    run_stats 为累计运行统计 (run_count, success_count)（Run32-F，None 表示从未运行→(0, 0)）。
    downstream_flow_name 为 Run41-B 链下游流程名（列表展示箭头徽标用；未传为空串）。"""
    if auto_pause_threshold is None:
        from ..settings_store import get_schedule_auto_pause_threshold

        auto_pause_threshold = get_schedule_auto_pause_threshold(db)
    run_count, success_count = run_stats if run_stats else (0, 0)
    return {
        "id": s.id,
        "name": s.name,
        "flow_id": s.flow_id,
        "version": s.version,
        "cron": s.cron,
        # Run40-C：调度时区（存量数据无该字段时回落默认 Asia/Shanghai）
        "tz": (s.tz or "").strip() or DEFAULT_TZ,
        # Run46-C：调度备注（可选；导出/导入随包往返）
        "description": s.description or "",
        "params": s.params or {},
        "enabled": s.enabled,
        # Run35-F：失败外部通知开关（false = 该任务失败不推外部渠道，站内通知保留）
        "notify_on_failure": s.notify_on_failure,
        "max_retries": s.max_retries,
        "retry_delay_minutes": s.retry_delay_minutes,
        "retries_used": s.retries_used,
        # Run30-F：连续失败计数（0 = 无失败；前端 enabled=false 且 ≥1 显示「自动暂停」）
        "consecutive_failures": s.consecutive_failures or 0,
        "auto_pause_threshold": auto_pause_threshold,
        # Run32-F：累计运行统计（该调度触发产生的运行数 / 其中成功数，成功 = status=ok，
        # 与 L3 last_status 徽标同口径；0 运行 → 双双为 0，前端显示「—」）
        "run_count": run_count,
        "success_count": success_count,
        # Run44-B：跳过下一次运行（True = 下一次 cron 触发将被跳过，触发后自动清除）
        "skip_next_run": bool(s.skip_next_run),
        "next_run_at": s.next_run_at.isoformat() if s.next_run_at else None,
        # L3：上次运行反馈。duration_ms → 秒（保留 1 位小数）
        "last_run_at": last_run.created_at.isoformat() if last_run and last_run.created_at else None,
        "last_status": last_run.status if last_run else None,
        "last_duration_s": round(last_run.duration_ms / 1000, 1) if last_run else None,
        "last_run_id": last_run.id if last_run else None,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        "flow_name": flow_name,
        # N5：流程当前已发布版本（判断「调度绑定版本是否落后」用）
        "flow_latest_version": flow_latest_version,
        # Run41-B：调度链下游流程（NULL = 不触发；downstream_flow_name 列表展示用）
        "downstream_flow_id": s.downstream_flow_id,
        "downstream_flow_name": downstream_flow_name,
        "owner_id": s.owner_id,
    }


def _run_summary(
    db: Session, schedule_ids: list[int],
) -> tuple[dict[int, FlowRun], dict[int, tuple[int, int]]]:
    """一次分组取最近运行编号、总数和成功数，按主键取最近一次的展示字段。"""
    if not schedule_ids:
        return {}, {}
    totals = (
        select(
            FlowRun.schedule_id,
            func.max(FlowRun.id).label("latest_id"),
            func.count(FlowRun.id).label("total"),
            func.count(case((FlowRun.status == "ok", 1))).label("success"),
        )
        .join(FlowSchedule, and_(FlowSchedule.id == FlowRun.schedule_id, FlowSchedule.flow_id == FlowRun.flow_id))
        .where(
            FlowRun.source == "schedule",
            FlowRun.schedule_id.in_(schedule_ids),
        )
        .group_by(FlowRun.schedule_id)
        .subquery()
    )
    rows = db.execute(
        select(FlowRun, totals.c.total, totals.c.success)
        .join(totals, FlowRun.id == totals.c.latest_id)
        .options(load_only(
            FlowRun.id, FlowRun.schedule_id, FlowRun.created_at, FlowRun.duration_ms, FlowRun.status,
        ))
    )
    latest = {}
    stats = {}
    for run, total, success in rows:
        latest[run.schedule_id] = run
        stats[run.schedule_id] = (total, success)
    return latest, stats


def _bindable_version(db: Session, flow_id: int, version: str) -> bool:
    """任务保存前取得版本读锁，避免在检查后、落库前被并发发布清理。"""
    if db.get_bind().dialect.name == "sqlite":
        # SQLite 没有行级锁，先取得事务写锁再查询。
        db.query(Flow).filter(Flow.id == flow_id).update(
            {Flow.updated_at: Flow.updated_at}, synchronize_session=False,
        )
    return (
        db.query(FlowVersion.id)
        .filter(FlowVersion.flow_id == flow_id, FlowVersion.version == version)
        .with_for_update(read=True)
        .first()
    ) is not None


def _check_flow_version(db: Session, flow_id: int, version: str, user: User) -> Flow:
    """流程必须存在、可见（归属校验）、未归档，且版本必须已发布。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.archived:
        raise HTTPException(status_code=400, detail="已归档的流程不能配置定时任务")
    if not _bindable_version(db, flow_id, version):
        raise HTTPException(
            status_code=400,
            detail=f"版本 {version} 不可用，请重新选择已发布版本",
        )
    return flow


def _validate_cron_or_422(expr: str) -> None:
    """校验 cron，非法抛 HTTPException(422)（FastAPI 不会自动把 ValueError 变 422）。"""
    try:
        validate_cron(expr)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _validate_tz_or_422(tz: str | None) -> str:
    """校验时区（zoneinfo 可加载），非法抛 HTTPException(422)。返回规范化后的值。"""
    try:
        return validate_tz(tz)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _validate_downstream(
    db: Session, flow_id: int, downstream_flow_id: int | None, exclude_schedule_id: int | None = None
) -> None:
    """Run41-B：调度链下游校验——不能指向自身 / 不存在或已归档 / 成环（DFS 沿既有 downstream 链查）。

    exclude_schedule_id：PATCH 场景排除正在编辑的调度自身（其旧下游即将被新值
    替换，不参与环判定）。环检测沿「流程 → 其调度声明的 downstream」链做 DFS，
    任一路径回到 flow_id 即成环（A→B→A 拒绝）；visited 防既有脏数据死循环。
    """
    if downstream_flow_id is None:
        return
    if downstream_flow_id == flow_id:
        raise HTTPException(status_code=400, detail="下游流程不能指向自身（会造成无限循环）")
    target = db.get(Flow, downstream_flow_id)
    if target is None or target.deleted_at is not None or target.archived:
        raise HTTPException(status_code=400, detail="下游流程不存在或已归档")
    q = (
        db.query(FlowSchedule)
        .filter(FlowSchedule.downstream_flow_id.isnot(None))
        .order_by(FlowSchedule.id.asc())
    )
    if exclude_schedule_id is not None:
        q = q.filter(FlowSchedule.id != exclude_schedule_id)
    downstream_map: dict[int, list[int]] = {}
    for s in q.all():
        downstream_map.setdefault(s.flow_id, []).append(s.downstream_flow_id)
    visited: set[int] = set()
    stack = [downstream_flow_id]
    while stack:
        fid = stack.pop()
        if fid == flow_id:
            raise HTTPException(status_code=400, detail="下游链成环（A→B→A），已拒绝")
        if fid in visited:
            continue
        visited.add(fid)
        stack.extend(downstream_map.get(fid, []))


def _apply_patch(s: FlowSchedule, body: SchedulePatch) -> None:
    """字段级更新；cron / tz / enabled 变化时重算 next_run_at。"""
    was_enabled = s.enabled
    if body.name is not None:
        s.name = body.name.strip() or s.name
    if body.version is not None:
        s.version = body.version
    # Run46-C：备注（显式传空串 = 清空）
    if body.description is not None:
        s.description = body.description.strip()
    if body.cron is not None:
        _validate_cron_or_422(body.cron)
        s.cron = body.cron.strip()
    if body.tz is not None:
        # Run40-C：时区变更（非法 422；存量无值/空串回落默认由 validate_tz 保证）
        s.tz = _validate_tz_or_422(body.tz)
    if body.params is not None:
        s.params = body.params
    if body.enabled is not None:
        s.enabled = body.enabled
        # Run30-F：手动恢复启用（false→true 路径）→ 连续失败计数清零，熔断解除
        if body.enabled is True and not was_enabled:
            s.consecutive_failures = 0
    if body.notify_on_failure is not None:
        s.notify_on_failure = body.notify_on_failure
    if body.max_retries is not None:
        s.max_retries = body.max_retries
        s.retries_used = 0  # 改配置后重置重试计数
    if body.retry_delay_minutes is not None:
        s.retry_delay_minutes = body.retry_delay_minutes
    # Run41-B：调度链下游（显式传 null = 清除链；不传 = 不改；环/自指已在路由层校验）
    if "downstream_flow_id" in body.model_fields_set:
        s.downstream_flow_id = body.downstream_flow_id
    # 时间推进：cron / tz 变化 / 从禁用恢复启用 → 从现在起算；禁用 → 置空
    if body.cron is not None or body.tz is not None or (body.enabled is True and not was_enabled):
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        s.next_run_at = next_run_utc(s.cron, now_utc, tz=_schedule_tz(s))
    if body.enabled is False:
        s.next_run_at = None


def _visible_schedules(db: Session, user: User, x_org_id: str):
    org_id = resolve_org_id(x_org_id, db, user)
    q = db.query(FlowSchedule)
    if not user.is_admin:
        if org_id is not None:
            my_orgs = org_ids_of(db, user)
            q = q.filter(
                or_(
                    FlowSchedule.org_id.in_(my_orgs),
                    and_(FlowSchedule.org_id.is_(None), FlowSchedule.owner_id == user.id),
                )
            )
        else:
            q = q.filter(FlowSchedule.owner_id == user.id)
    return q


@router.get("/summary")
def schedule_summary(
    x_org_id: str = Header(default=""), db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """只返回工作台要展示的五项及总体计数。不加载调度参数、流程定义和运行快照。"""
    visible = _visible_schedules(db, user, x_org_id)
    scope = visible.with_entities(FlowSchedule.id, FlowSchedule.flow_id).subquery()
    latest = (
        select(FlowRun.schedule_id, func.max(FlowRun.id).label("run_id"))
        .join(scope, and_(scope.c.id == FlowRun.schedule_id, scope.c.flow_id == FlowRun.flow_id))
        .where(FlowRun.source == "schedule")
        .group_by(FlowRun.schedule_id)
        .subquery()
    )
    # 先对全部可见任务计算统计，再取启用优先、下次触发时间最近的五项。
    rows = (
        visible.outerjoin(latest, latest.c.schedule_id == FlowSchedule.id)
        .outerjoin(FlowRun, FlowRun.id == latest.c.run_id)
        .outerjoin(Flow, Flow.id == FlowSchedule.flow_id)
        .with_entities(
            FlowSchedule.id, FlowSchedule.name, FlowSchedule.cron, FlowSchedule.enabled,
            FlowSchedule.next_run_at, Flow.name.label("flow_name"),
            FlowRun.status.label("last_status"), FlowRun.created_at.label("last_run_at"),
            func.count(FlowSchedule.id).over().label("total"),
            func.count(case((FlowSchedule.enabled.is_(True), 1))).over().label("active"),
            func.count(case((FlowRun.status == "error", 1))).over().label("failed"),
        )
        .order_by(
            FlowSchedule.enabled.desc(), FlowSchedule.next_run_at.asc().nulls_last(),
            FlowSchedule.updated_at.desc(), FlowSchedule.id.desc(),
        )
        .limit(5)
        .all()
    )
    return {
        "total": rows[0].total if rows else 0,
        "enabled": rows[0].active if rows else 0,
        "failed": rows[0].failed if rows else 0,
        "items": [
            {
                "id": row.id, "name": row.name, "enabled": row.enabled, "cron": row.cron,
                "flow_name": row.flow_name or "", "next_run_at": row.next_run_at,
                "last_status": row.last_status, "last_run_at": row.last_run_at,
            }
            for row in rows
        ],
    }


@router.get("")
def list_schedules(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    keyword: str | None = Query(default=None, max_length=128),
    enabled: bool | None = Query(default=None),
    x_org_id: str = Header(default=""),
):
    """调度列表。可选 keyword（匹配任务名或关联流程名，大小写不敏感）与 enabled（true/false）过滤，
    不传时保持旧行为：管理员全部 / 普通用户本人全部。

    orgspace P2-D：带 X-Org-Id 头时返回「组织资源集 ∪ 个人资源集」（组织内
    交接场景：成员共见彼此的调度）；不带头存量行为不变。伪造/非成员头 404。
    """
    q = _visible_schedules(db, user, x_org_id)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        # 关联流程名走外连接（流程不存在/已删时 flow_name 为空，不参与匹配）
        q = q.outerjoin(Flow, Flow.id == FlowSchedule.flow_id).filter(
            or_(FlowSchedule.name.ilike(kw), Flow.name.ilike(kw))
        )
    if enabled is not None:
        q = q.filter(FlowSchedule.enabled == enabled)
    items = q.order_by(FlowSchedule.id.desc()).all()
    flows = db.query(Flow.id, Flow.name, Flow.current_version).filter(Flow.id.in_({s.flow_id for s in items})).all() if items else []
    flow_names = {f.id: f.name for f in flows}
    flow_latest = {f.id: f.current_version for f in flows}
    # Run41-B：链下游流程名（一次性批量查，列表箭头徽标用）
    downstream_ids = {s.downstream_flow_id for s in items if s.downstream_flow_id}
    downstream_names = (
        {f.id: f.name for f in db.query(Flow.id, Flow.name).filter(Flow.id.in_(downstream_ids)).all()}
        if downstream_ids
        else {}
    )
    last_runs, stats = _run_summary(db, [s.id for s in items])
    threshold = get_schedule_auto_pause_threshold(db)
    return [
        _row(
            db, s, flow_names.get(s.flow_id, ""), last_runs.get(s.id),
            flow_latest.get(s.flow_id, ""), threshold, stats.get(s.id),
            downstream_names.get(s.downstream_flow_id, "") if s.downstream_flow_id else "",
        )
        for s in items
    ]


@router.get("/next_runs")
def schedule_next_runs(
    cron: str = Query(..., min_length=1, max_length=128),
    count: int = Query(default=3, ge=1, le=10),
    tz: str = Query(default=DEFAULT_TZ, max_length=64),
    user: User = Depends(get_current_user),
):
    """给定 cron 表达式的未来 N 次触发时间预览（默认 Asia/Shanghai，可按 tz 指定，默认 3 次）。

    Run20-D：编辑弹窗「下次运行」预告用；非法表达式/时区返回 400（预览口径），
    保存时的既有 422 校验保持不变。返回时间为指定时区的 ISO 串（带偏移）。
    """
    try:
        validate_cron(cron)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        tz = validate_tz(tz)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"cron": cron.strip(), "tz": tz, "next_runs": next_runs_preview(cron, count, tz=tz)}


@router.get("/calendar")
def schedule_calendar(
    month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run43-E 调度日历：按月聚合运行分布 + 该月 next_run 落点（月历视图数据源）。

    - days：该月每天聚合 [{date, runs, success, schedule_ids}]——仅统计 source=schedule
      且 schedule_id 归属当前用户可见（admin 全部 / 普通用户本人）的运行，按 created_at
      的 UTC 日期截断（func.date，SQLite/Postgres 通用；口径与 _run_summary 一致）。
      无运行的日期不出现在结果中（前端按缺省 0 处理）。
    - next_runs：可见调度中 next_run_at 落在该月内的 [{schedule_id, name, flow_name,
      date}]（按 date 升序），供「下次运行」徽标渲染；禁用任务（next_run_at=None）天然排除。
    - 权限与列表一致（owner/admin）；仅做聚合查询，无新表、无写入。
    """
    q = db.query(FlowSchedule)
    if not user.is_admin:
        q = q.filter(FlowSchedule.owner_id == user.id)
    scheds = q.all()
    sched_ids = [s.id for s in scheds]

    y, m = int(month[:4]), int(month[5:7])
    start = datetime(y, m, 1)
    end = datetime(y + 1, 1, 1) if m == 12 else datetime(y, m + 1, 1)

    days: dict[str, dict] = {}
    if sched_ids:
        rows = db.execute(
            select(
                func.date(FlowRun.created_at).label("d"),
                FlowRun.schedule_id,
                func.count(FlowRun.id),
                func.sum(case((FlowRun.status == "ok", 1), else_=0)),
            )
            .where(
                FlowRun.source == "schedule",
                FlowRun.schedule_id.in_(sched_ids),
                FlowRun.created_at >= start,
                FlowRun.created_at < end,
            )
            .group_by(func.date(FlowRun.created_at), FlowRun.schedule_id)
        ).all()
        for d, sid, runs, success in rows:
            agg = days.setdefault(d, {"date": d, "runs": 0, "success": 0, "schedule_ids": []})
            agg["runs"] += runs
            agg["success"] += success or 0
            if sid is not None:
                agg["schedule_ids"].append(sid)

    flow_ids = {s.flow_id for s in scheds}
    flow_names = (
        {f.id: f.name for f in db.query(Flow.id, Flow.name).filter(Flow.id.in_(flow_ids)).all()} if flow_ids else {}
    )
    next_runs = []
    for s in scheds:
        if s.next_run_at is not None and start <= s.next_run_at < end:
            next_runs.append(
                {
                    "schedule_id": s.id,
                    "name": s.name,
                    "flow_name": flow_names.get(s.flow_id, ""),
                    "date": s.next_run_at.date().isoformat(),
                }
            )
    next_runs.sort(key=lambda r: (r["date"], r["schedule_id"]))

    return {
        "month": month,
        "days": [days[k] for k in sorted(days)],
        "next_runs": next_runs,
    }


# ---------- Run46-C：调度配置导出 / 导入（跨实例迁移与备份） ----------

EXPORT_FILENAME = "schedules_export.json"


@router.get("/export")
def export_schedules(
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run46-C：当前用户全部调度 → 可携带 JSON 包（跨实例迁移 / 备份恢复）。

    - 返回 {schema_version: 1, exported_at, schedules: [...]}；schedules 仅含业务
      字段 {name, flow_id, cron, timezone, enabled, params, description}，剥离
      id/version/owner_id/next_run_at/统计等实例态字段——导入方不依赖任何内部编号；
    - timezone 为 IANA 名（存量无该字段回落默认 Asia/Shanghai，与列表口径一致）；
    - 可见范围与列表一致（管理员全部 / 普通用户本人）；Content-Disposition 提示
      下载文件名 schedules_export.json（前端直接下载）；
    - 导出无副作用（不写审计，与 Run45-C testcases 导出同口径）。
    - orgspace P2-D：带 X-Org-Id 头时与列表同口径并入组织资源集；不带头不变。
    """
    org_id = resolve_org_id(x_org_id, db, user)
    q = db.query(FlowSchedule)
    if not user.is_admin:
        if org_id is not None:
            my_orgs = org_ids_of(db, user)
            q = q.filter(
                or_(
                    FlowSchedule.org_id.in_(my_orgs),
                    and_(FlowSchedule.org_id.is_(None), FlowSchedule.owner_id == user.id),
                )
            )
        else:
            q = q.filter(FlowSchedule.owner_id == user.id)
    scheds = q.order_by(FlowSchedule.id.asc()).all()
    payload = {
        "schema_version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "schedules": [
            {
                "name": s.name,
                "flow_id": s.flow_id,
                "cron": s.cron,
                "timezone": (s.tz or "").strip() or DEFAULT_TZ,
                "enabled": s.enabled,
                "params": s.params or {},
                "description": s.description or "",
            }
            for s in scheds
        ],
    }
    return Response(
        content=json.dumps(payload, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{EXPORT_FILENAME}"'},
    )


@router.post("/import")
def import_schedules(
    request: Request,
    body: Any = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run46-C：批量导入调度配置（export 产物恢复 / 跨实例迁移）。

    - 请求体为 export 形状 {schedules: [...]} 或裸数组；逐条导入，单条失败不
      阻断整批（对齐 Run45-C testcases 导入先例）；
    - 每条校验：name 非空（strip 后）、cron 合法、timezone/tz 合法、params 为
      JSON 对象、description ≤512 字；按 flow_id 查流程——不存在/无权访问/
      已归档/无已发布版本 → 该条 failed 并报告原因（版本由导入方绑定流程
      当前已发布版本，跨实例版本号不可移植）；
    - 判重：同 flow_id+name（owner 范围）已存在 → 默认 skipped；传
      overwrite=true 则覆盖更新导出包携带的业务字段（cron/timezone/params/
      enabled/description），其余字段（版本/重试/通知/下游链）保持原样；
    - 成功插入/覆盖的新行 next_run_at 按 cron+tz 从现在起算（enabled 时）；
    - 响应 {imported, skipped, failed, details: [{name, status, reason}]}；
    - 审计 action=schedule_import / resource=schedule，detail 只记三档计数
      （安全约定：params 值不落审计，与 create 同口径）。
    """
    if isinstance(body, list):
        rows = body
    elif isinstance(body, dict):
        rows = body.get("schedules")
        if rows is None:
            raise HTTPException(status_code=422, detail="缺少 schedules 数组")
        if not isinstance(rows, list):
            raise HTTPException(status_code=422, detail="schedules 必须是数组")
    else:
        raise HTTPException(status_code=422, detail="请求体必须是 JSON 对象或数组")

    imported = skipped = failed = 0
    details: list[dict] = []
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    for i, item in enumerate(rows):
        name = ""
        if not isinstance(item, dict):
            failed += 1
            details.append({"name": name, "status": "failed", "reason": "条目必须是 JSON 对象"})
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            failed += 1
            details.append({"name": name, "status": "failed", "reason": "名称不能为空"})
            continue
        # cron：非法 → failed（不阻断整批，与导入整体语义一致）
        cron = str(item.get("cron") or "").strip()
        try:
            validate_cron(cron)
        except ValueError as exc:
            failed += 1
            details.append({"name": name, "status": "failed", "reason": f"cron 无效: {exc}"})
            continue
        # timezone：导出字段名（需求规格）；兼容旧形态 tz；缺省回落默认
        tz_raw = item.get("timezone", item.get("tz"))
        try:
            tz = validate_tz(tz_raw)
        except ValueError as exc:
            failed += 1
            details.append({"name": name, "status": "failed", "reason": str(exc)})
            continue
        # flow_id：必须为整数且流程存在、可见、未归档（管理员任意 / 普通用户本人）
        flow_id = item.get("flow_id")
        if not isinstance(flow_id, int):
            failed += 1
            details.append({"name": name, "status": "failed", "reason": "flow_id 必须是整数"})
            continue
        flow = db.get(Flow, flow_id)
        if (
            flow is None
            or flow.deleted_at is not None
            or flow.archived
            or (not user.is_admin and flow.owner_id != user.id)
        ):
            failed += 1
            details.append({"name": name, "status": "failed", "reason": f"流程不存在或无权访问（flow_id={flow_id}）"})
            continue
        if not flow.current_version:
            failed += 1
            details.append({"name": name, "status": "failed", "reason": f"流程「{flow.name}」未发布版本，无法绑定"})
            continue
        params = item.get("params")
        if params is not None and not isinstance(params, dict):
            failed += 1
            details.append({"name": name, "status": "failed", "reason": "params 必须是 JSON 对象"})
            continue
        description = str(item.get("description") or "").strip()
        if len(description) > 512:
            failed += 1
            details.append({"name": name, "status": "failed", "reason": "描述过长（最多 512 字）"})
            continue

        existing = (
            db.query(FlowSchedule)
            .filter(
                FlowSchedule.flow_id == flow.id,
                FlowSchedule.name == name,
                FlowSchedule.owner_id == user.id,
            )
            .first()
        )
        if existing is not None and not _overwrite(body):
            skipped += 1
            details.append(
                {"name": name, "status": "skipped", "reason": f"同名同流程已存在（flow_id={flow.id}，跳过）"}
            )
            continue
        if existing is None:
            if not _bindable_version(db, flow.id, flow.current_version):
                failed += 1
                details.append({"name": name, "status": "failed", "reason": "流程的当前发布版不可用"})
                continue
            row = FlowSchedule(
                name=name,
                flow_id=flow.id,
                # 版本由导入方绑定流程当前已发布版本（跨实例版本号不可移植）
                version=flow.current_version,
                cron=cron,
                tz=tz,
                params=params or {},
                enabled=bool(item.get("enabled", True)),
                description=description,
                max_retries=0,
                retry_delay_minutes=5,
                notify_on_failure=True,
                downstream_flow_id=None,
                next_run_at=next_run_utc(cron, now_utc, tz=tz) if item.get("enabled", True) else None,
                owner_id=user.id,
            )
            db.add(row)
            db.flush()
        else:
            # overwrite：仅覆盖导出包携带的业务字段，其余字段（版本/重试/通知/下游链）保持原样
            was_enabled = existing.enabled
            existing.cron = cron
            existing.tz = tz
            existing.params = params or {}
            existing.enabled = bool(item.get("enabled", True))
            existing.description = description
            # 手动恢复启用（false→true）→ 连续失败计数清零，熔断解除（与 _apply_patch 同口径）
            if existing.enabled and not was_enabled:
                existing.consecutive_failures = 0
            existing.next_run_at = next_run_utc(cron, now_utc, tz=tz) if existing.enabled else None
        imported += 1
        details.append({"name": name, "status": "imported", "reason": ""})

    write_audit(
        db, user, "schedule_import", "schedule", None,
        {"imported": imported, "skipped": skipped, "failed": failed},
        ip=client_ip(request),
    )
    db.commit()
    return {
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
        "details": details,
    }


def _overwrite(body: dict | list) -> bool:
    """导入请求是否携带 overwrite=true（仅对象形状可携带；裸数组按默认跳过）。"""
    return isinstance(body, dict) and body.get("overwrite") is True


@router.post("", response_model=ScheduleOut, status_code=201)
def create_schedule(
    body: ScheduleCreate,
    request: Request,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # orgspace P2-F：带 X-Org-Id 头创建即落组织归属；不带头 NULL 个人空间存量不变
    org_id = resolve_org_id(x_org_id, db, user)
    from .flows import org_write_role_or_403

    org_write_role_or_403(db, user, org_id)
    flow = _check_flow_version(db, body.flow_id, body.version, user)
    _validate_cron_or_422(body.cron)
    tz = _validate_tz_or_422(body.tz)  # Run40-C：时区（zoneinfo 校验，非法 422）
    # Run41-B：调度链下游校验（自指 / 不存在或归档 / 成环 DFS，非法 400）
    _validate_downstream(db, body.flow_id, body.downstream_flow_id)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    s = FlowSchedule(
        name=body.name,
        flow_id=body.flow_id,
        version=body.version,
        cron=body.cron.strip(),
        tz=tz,
        # Run46-C：调度备注（可选；随导出/导入包往返）
        description=(body.description or "").strip(),
        params=body.params,
        enabled=body.enabled,
        notify_on_failure=body.notify_on_failure,
        max_retries=body.max_retries,
        retry_delay_minutes=body.retry_delay_minutes,
        downstream_flow_id=body.downstream_flow_id,
        next_run_at=next_run_utc(body.cron, now_utc, tz=tz) if body.enabled else None,
        owner_id=user.id,
        org_id=org_id,  # orgspace P2-F：组织上下文落库（不带头 NULL）
    )
    db.add(s)
    db.flush()
    # 参数值不落审计（可能含 {{today}} 之外的敏感占位），只记名称/cron/时区/启停
    # Run41-B：downstream_flow_id 一并落审计（调度链配置留痕）
    write_audit(
        db, user, "create", "schedule", s.id,
        {
            "name": s.name, "flow_id": s.flow_id, "cron": s.cron, "tz": s.tz, "enabled": s.enabled,
            "downstream_flow_id": s.downstream_flow_id,
        },
        ip=client_ip(request),
    )
    _record_schedule_change(db, actor=user, schedule=s, action="create")
    db.commit()
    db.refresh(s)
    last_runs, stats = _run_summary(db, [s.id])
    return _row(
        db, s, flow.name, last_runs.get(s.id),
        flow.current_version, run_stats=stats.get(s.id),
    )


@router.patch("/{schedule_id}", response_model=ScheduleOut)
def patch_schedule(
    schedule_id: int,
    body: SchedulePatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    if body.version is not None and body.version != s.version:
        _check_flow_version(db, s.flow_id, body.version, user)
    # Run41-B：调度链下游变更校验（显式传 null = 清除链；不传 = 不改）。
    # 排除调度自身旧下游参与环判定（将被新值替换）
    if "downstream_flow_id" in body.model_fields_set:
        _validate_downstream(db, s.flow_id, body.downstream_flow_id, exclude_schedule_id=s.id)
    _apply_patch(s, body)
    # 只记变更了哪些字段（params 只记字段名，不记值）
    # Run35-F：notify_on_failure 变化同样进 changed 列表（审计留痕）
    # Run40-C：tz 变化同样进 changed 列表（时区语义变更留痕）
    # Run41-B：downstream_flow_id 显式变更（含清除 null）进 changed + detail 留痕
    changed = [
        k
        for k in ("name", "version", "cron", "tz", "params", "enabled", "notify_on_failure", "description")
        if getattr(body, k) is not None
    ]
    if "downstream_flow_id" in body.model_fields_set:
        changed.append("downstream_flow_id")
    write_audit(
        db, user, "update", "schedule", s.id,
        {
            "name": s.name, "changed": changed, "cron": s.cron, "enabled": s.enabled,
            "downstream_flow_id": s.downstream_flow_id,
        },
        ip=client_ip(request),
    )
    _record_schedule_change(db, actor=user, schedule=s, action="update")
    db.commit()
    db.refresh(s)
    flow = db.get(Flow, s.flow_id, options=[load_only(Flow.name, Flow.current_version)])
    last_runs, stats = _run_summary(db, [s.id])
    return _row(
        db, s, flow.name if flow else "", last_runs.get(s.id),
        flow.current_version if flow else "", run_stats=stats.get(s.id),
    )


@router.patch("/{schedule_id}/skip-next", response_model=ScheduleOut)
def patch_schedule_skip_next(
    schedule_id: int,
    body: ScheduleSkipPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run44-B：设置/取消「跳过下一次运行」（维护窗口/节假日单次跳过）。

    - 幂等：skip 与当前状态一致时直接返回当前状态（不重复落审计）；
    - 权限沿用 owner/admin 隔离（get_owned_or_404，无权/不存在统一 404）；
    - 标记由调度 tick 的下次 cron 触发消费（跳过本次执行并自动清除），
      手动「立即运行」不消费——见 scheduler.tick_due_schedules 的 Run44-B 分支。
    """
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    if bool(s.skip_next_run) != body.skip:
        s.skip_next_run = body.skip
        write_audit(
            db, user, "schedule_skip_next", "schedule", s.id,
            {"name": s.name, "skip": body.skip},
            ip=client_ip(request),
        )
    db.commit()
    db.refresh(s)
    flow = db.get(Flow, s.flow_id, options=[load_only(Flow.name, Flow.current_version)])
    last_runs, stats = _run_summary(db, [s.id])
    return _row(
        db, s, flow.name if flow else "", last_runs.get(s.id),
        flow.current_version if flow else "", run_stats=stats.get(s.id),
    )


@router.post("/{schedule_id}/duplicate", response_model=ScheduleOut, status_code=201)
def duplicate_schedule(
    schedule_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """复制调度：流程/版本/cron/参数/重试配置整体继承，名称追加「（副本）」。

    新副本默认停用（next_run_at=None）避免误触发；归属沿用源任务的
    get_owned_or_404 校验（越权/不存在统一 404，与 flows duplicate 一致）。
    """
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    if not _bindable_version(db, s.flow_id, s.version):
        raise HTTPException(status_code=409, detail="原定时任务的版本不可用，请先修改绑定版本")
    suffix = "（副本）"
    name = s.name[: 128 - len(suffix)] + suffix if len(s.name) > 128 - len(suffix) else s.name + suffix
    copy = FlowSchedule(
        name=name,
        flow_id=s.flow_id,
        version=s.version,
        cron=s.cron,
        # Run40-C：时区随副本继承（与流程/版本/cron 同口径整体继承）
        tz=(s.tz or "").strip() or DEFAULT_TZ,
        params=dict(s.params or {}),  # 参数模板继承（值不落审计，与 create 一致）
        enabled=False,
        max_retries=s.max_retries,
        retry_delay_minutes=s.retry_delay_minutes,
        # Run35-F：副本继承失败推送开关（与重试配置同口径整体继承）
        notify_on_failure=s.notify_on_failure,
        # Run41-B：副本继承调度链下游声明（与流程/版本/cron 同口径整体继承；
        # 与源同 flow_id+downstream 的边不产生新环，无需重新校验）
        downstream_flow_id=s.downstream_flow_id,
        # Run46-C：副本继承调度备注（与 cron/时区同口径整体继承）
        description=s.description or "",
        next_run_at=None,
        owner_id=user.id,
        # orgspace P2-F：副本继承源任务组织归属（组织内复制不逃逸到个人空间）
        org_id=s.org_id,
    )
    db.add(copy)
    db.flush()
    write_audit(
        db, user, "duplicate", "schedule", copy.id,
        {"name": copy.name, "source_id": s.id, "cron": copy.cron, "enabled": False},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(copy)
    flow = db.get(Flow, copy.flow_id)
    return _row(db, copy, flow.name if flow else "", None, flow.current_version if flow else "")


@router.delete("/{schedule_id}", status_code=204)
def delete_schedule(
    schedule_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    name = s.name
    _record_schedule_change(
        db, actor=user, schedule=s, action="delete",
        summary=f"{user.nickname or user.username} 删除了 定时任务《{name}》",
    )
    db.delete(s)
    write_audit(db, user, "delete", "schedule", s.id, {"name": name}, ip=client_ip(request))
    db.commit()


@router.post("/{schedule_id}/run")
def run_schedule_now(
    schedule_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """立即运行一次（同步执行，不等待下次触发）。"""
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    try:
        r = execute_schedule(db, s)
        # P2-E：手动触发也是一次「运行」动作（execute_schedule 已自行提交）
        _record_schedule_change(db, actor=user, schedule=s, action="run")
        db.commit()
        return {"schedule_id": s.id, "ok": r["status"] == "ok", **r}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"运行失败: {exc}") from exc


@router.get("/{schedule_id}/runs")
def schedule_runs(
    schedule_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """该任务最近的历史运行（source=schedule）。"""
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    rows = (
        db.query(
            FlowRun.id, FlowRun.version, FlowRun.status, FlowRun.duration_ms,
            FlowRun.error, FlowRun.row_count, FlowRun.params_keys, FlowRun.created_at,
        )
        .filter(
            FlowRun.flow_id == s.flow_id,
            FlowRun.source == "schedule",
            FlowRun.schedule_id == s.id,
        )
        .order_by(FlowRun.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": r.id,
            "version": r.version,
            "status": r.status,
            "duration_ms": r.duration_ms,
            "error": r.error,
            "row_count": r.row_count,
            "params_keys": r.params_keys or [],
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


# ---------- Run59-D：调度任务成功率统计（per-schedule 聚合） ----------

# 统计窗口白名单：仅 7/30 天（含今天），其余 422（与 stats.ALLOWED_DAYS 分域：调度卡只需近 7/30 两档）
SCHEDULE_STATS_ALLOWED_DAYS = (7, 30)


@router.get("/{schedule_id}/stats")
def schedule_stats(
    schedule_id: int,
    days: int = Query(default=7, ge=1, le=90, description="统计窗口（近 N 天，含今天；仅支持 7/30，其余 422）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run59-D：单个调度的窗口内成功率统计（列表「成功率卡片」数据源）。

    - 归属隔离：get_owned_or_404（普通用户只能查自己流程的调度，管理员全量；
      不存在/无权统一 404，与列表/历史运行同口径）；
    - 计算口径：窗口内 source=schedule 且 schedule_id 精确匹配的 flow_runs；
      status=ok 为成功（与 _run_summary / 上次运行徽标同口径）；
    - 窗口为「上海自然日」口径（与 stats 模块一致）：start = 今天零点（上海）前推
      days-1 天；上下界转为 UTC，在数据库内按左闭右开区间统计；
    - 返回 {total_runs, success, failed, rate_limited, success_rate, avg_duration_ms,
      last_failure_at}。success_rate = success/total（0~1，无运行 0）；
      failed = 非 ok/rate_limited/running 的终态（error/cancelled），running 只计入
      total_runs 不计成败（与监控页同口径）；last_failure_at = 窗口内最近一次
      status=error 的 created_at（无失败 null）。
    """
    if days not in SCHEDULE_STATS_ALLOWED_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"days 仅支持 {'/'.join(map(str, SCHEDULE_STATS_ALLOWED_DAYS))}（收到 {days}）",
        )
    s = get_owned_or_404(db, FlowSchedule, schedule_id, user)
    window_start, today_sh, runs = run_window(
        db.query(FlowRun).filter(
            FlowRun.source == "schedule",
            FlowRun.flow_id == s.flow_id,
            FlowRun.schedule_id == s.id,
        ),
        days,
    )

    # 只取一行汇总，不读取参数、输出或节点快照。运行中只计入总数。
    total_runs, success, rate_limited, running, duration, last_failure = runs.with_entities(
        func.count(FlowRun.id),
        func.count(case((FlowRun.status == "ok", 1))),
        func.count(case((FlowRun.status == "rate_limited", 1))),
        func.count(case((FlowRun.status == "running", 1))),
        func.avg(case((FlowRun.status != "running", func.coalesce(FlowRun.duration_ms, 0)))),
        func.max(case((FlowRun.status == "error", FlowRun.created_at))),
    ).one()

    return {
        "schedule_id": s.id,
        "days": days,
        "window_start": window_start.isoformat(),
        "window_end": today_sh.isoformat(),
        "total_runs": total_runs,
        "success": success,
        "failed": total_runs - success - rate_limited - running,
        "rate_limited": rate_limited,
        "success_rate": round(success / total_runs, 4) if total_runs else 0,
        "avg_duration_ms": round(duration) if duration is not None else 0,
        "last_failure_at": last_failure.isoformat() if last_failure else None,
    }
