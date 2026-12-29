"""流程运行通用逻辑：DSL → FlowModel 构建校验、引擎构造、运行历史落库。

曾被 flows / open / webhooks / scheduler / testcases 五个模块各自复制一份，
这里统一收敛，保证校验口径与落库字段一致：

- build_flow_model：dict DSL → FlowModel + 拓扑/引用校验 + SQL 只读校验
  （抛 DslValidationError / SqlGuardError，HTTP 层自行决定如何包装）
- build_engine：按数据源可见范围构造 Engine（file_provider 一并注入）
- start_run / record_run / row_count：运行历史写入与输出行数统计。
  L2 运行取消：start_run 先落 status='running' 行（拿到 run_id 供取消端点用），
  record_run(run=...) 复用该行写终态；build_cancel_check 生成引擎取消检查闭包。
- acquire_flow_run / release_flow_run / flow_run_guard：U2 同流程并发运行互斥。
  默认进程内（原 U2）；settings.multi_instance_lock=True 时升级为 DB 级认领
  （flow_run_locks 表 + instance_id，覆盖 uvicorn 多 worker / Docker 多副本 /
  backend 与 celery worker 跨进程部署），见 roadmap.md #12。
  试运行 / 定时调度 / 开放端口 / Webhook / 重跑 / 用例运行六条引擎
  执行入口统一接入，保证同一流程同一时刻只有一个执行实例，避免并发触发造成
  重复副作用（重 SQL 双跑、HTTP 节点/写库节点双写双调用）。
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, Callable, Iterator

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm.attributes import set_committed_value

from .config import settings
from .engine.dsl import (
    Edge, ExcelSourceConfig, Flow as FlowModel, FlowGroup, FormSourceConfig, Node, SqlSourceConfig,
)
from .engine.engine import Engine
from .engine.sqlguard import SqlGuardError, validate_readonly_sql
from .engine.validator import (
    DslValidationError, FlowResolver, ScopedFlowResolver, _check_script_node, check_subflow_cycles,
    topological_order, validate, validate_groups, validate_join_node,
    validate_notify_node, validate_sql_source_node, validate_subflow_node,
    validate_transform_node, validate_window_node,
)
from .models import DataSource, FileAsset, Flow, FlowRun, FlowRunLock, FlowVersion, Form, OrgMember, User
from .run_sources import RunSources
from .runlog import build_snapshot

# ---------------------------------------------------------------------------
# U2：同流程并发运行互斥（进程内 + Run27-A DB 级认领）
# ---------------------------------------------------------------------------
# 同一流程同时只允许一个执行实例。六条引擎执行入口共用：
#   flows.debug_run（试运行）→ 占用中 409
#   scheduler.execute_schedule（定时调度 / 手动立即运行）→ 占用中跳过并推进下一周期
#   open._execute（开放端口 API）→ 占用中 429（与 L4 限流语义一致）
#   webhooks.trigger_webhook（公开触发）→ 占用中 429
#   runs.rerun_run（运行重跑）→ 占用中 409
#   testcases._run_case（用例运行）→ 占用中 409
# 非阻塞 try-acquire：占用中立即拒绝，不等待、不死锁；调用方负责 try/finally 释放。
#
# 覆盖范围：
# - settings.multi_instance_lock=False（默认，保持既有行为）：仅进程内互斥
#   （默认 uvicorn 单 worker + 调度线程场景）。
# - settings.multi_instance_lock=True：DB 级认领（flow_run_locks 表，跨进程 /
#   跨容器生效——uvicorn 多 worker、Docker 多副本、backend 与 celery worker
#   分属不同进程时仍互斥）。认领以 instance_id（进程 uuid，可用
#   DATASAIL_INSTANCE_ID 固定）写入 claimed_by + claimed_at；DB 不可用时降级
#   进程内互斥（开关语义：DB 认领优先，可退回）。
#
# 孤儿回收（进程崩溃残留）：进程启动（init_db）时回收本 instance_id 遗留锁 +
# 全部超时锁；认领时 claimed_at 超过 multi_instance_lock_timeout_seconds
# （默认 600s）的锁可被原子强占，不阻塞流程重新触发。
_flow_run_lock = threading.Lock()
_active_flow_runs: set[int] = set()

logger = logging.getLogger(__name__)
UTC = timezone.utc

# 本进程实例标识（认领者）：默认每次启动生成 uuid；部署可用 DATASAIL_INSTANCE_ID
# 固定（如容器名/hostname），便于跨进程识别认领者，启动时回收本实例遗留锁。
instance_id: str = os.environ.get("DATASAIL_INSTANCE_ID") or uuid.uuid4().hex


class FlowRunBusyError(Exception):
    """同一流程已在运行中（进程内/DB 互斥拒绝）。"""


def _now_utc() -> datetime:
    """当前 UTC 时刻（naive，与库内 DateTime 口径一致）。"""
    return datetime.now(UTC).replace(tzinfo=None)


def _lock_cutoff(now: datetime) -> datetime:
    """认领超时阈值：claimed_at 早于该时刻的锁视为孤儿（可回收/可强占）。"""
    return now - timedelta(seconds=settings.multi_instance_lock_timeout_seconds)


def _db_claim(flow_id: int) -> bool:
    """DB 级原子认领（Run27-A）。True=本进程认领成功；False=他方持有（未超时）。

    两步均依赖写事务串行化保证并发安全（SQLite 单写者 / PostgreSQL 行锁）：
    1) INSERT（flow_id 主键冲突即失败）→ 成功即认领，claimed_by/claimed_at 落库；
    2) 冲突时条件 UPDATE——仅 claimed_at 早于超时阈值的孤儿锁可强占，且以
       行数 =1 判定：两个进程同时强占同一过期锁时只有一个能命中（UPDATE 的
       WHERE 在各自串行化的写事务内重估，先提交者赢）。
    """
    now = _now_utc()
    from .db import SessionLocal

    with SessionLocal() as db:
        db.add(FlowRunLock(flow_id=flow_id, claimed_by=instance_id, claimed_at=now))
        try:
            db.commit()
            return True
        except IntegrityError:
            db.rollback()
        res = db.execute(
            update(FlowRunLock)
            .where(FlowRunLock.flow_id == flow_id, FlowRunLock.claimed_at < _lock_cutoff(now))
            .values(claimed_by=instance_id, claimed_at=now)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return res.rowcount == 1


def _db_release(flow_id: int) -> None:
    """释放本进程持有的 DB 锁。只删 claimed_by=本 instance_id 的行：若锁已被
    他方超时强占，不得误删他人锁（强占方运行期未结束）。"""
    from .db import SessionLocal

    with SessionLocal() as db:
        db.execute(
            delete(FlowRunLock).where(
                FlowRunLock.flow_id == flow_id,
                FlowRunLock.claimed_by == instance_id,
            )
        )
        db.commit()


def acquire_flow_run(flow_id: int) -> bool:
    """非阻塞获取「流程运行互斥」。True=获取成功；False=该流程正在运行中。

    multi_instance_lock=True 时 DB 认领优先（跨进程/跨容器互斥）：DB 占用中
    直接拒绝；DB 不可用（表缺失、锁等待超时等）降级进程内互斥并告警。
    """
    if settings.multi_instance_lock:
        try:
            if _db_claim(flow_id):
                return True
        except Exception:  # noqa: BLE001 — DB 认领失败降级进程内互斥（开关「可退回」语义）
            logger.warning(
                "flow lock DB claim unavailable, fallback to in-process flow_id=%s",
                flow_id,
                exc_info=True,
            )
        else:
            return False  # DB 占用中（锁存在且未超时）
    with _flow_run_lock:
        if flow_id in _active_flow_runs:
            return False
        _active_flow_runs.add(flow_id)
        return True


def release_flow_run(flow_id: int) -> None:
    """释放「流程运行互斥」（幂等：未持有也安全）。DB 模式只释放本实例的认领；
    释放失败不影响进程内路径，残留锁由超时回收兜底。"""
    if settings.multi_instance_lock:
        try:
            _db_release(flow_id)
        except Exception:  # noqa: BLE001
            logger.warning(
                "flow lock DB release failed flow_id=%s", flow_id, exc_info=True,
            )
    with _flow_run_lock:
        _active_flow_runs.discard(flow_id)


def reclaim_orphan_locks() -> int:
    """孤儿锁回收（进程启动 / 运维调用）：删除本 instance_id 遗留锁 + 全部超时锁。

    返回删除行数。进程崩溃残留的 running 互斥由此自动清理、流程可被重新触发；
    他方持有的新鲜锁不受影响（在飞运行不会被误杀）。仅操作 flow_run_locks 表，
    不改动 flow_runs 运行历史。
    """
    now = _now_utc()
    from .db import SessionLocal

    with SessionLocal() as db:
        res = db.execute(
            delete(FlowRunLock).where(
                or_(
                    FlowRunLock.claimed_by == instance_id,
                    FlowRunLock.claimed_at < _lock_cutoff(now),
                )
            )
        )
        db.commit()
        return res.rowcount


@contextmanager
def flow_run_guard(flow_id: int) -> Iterator[None]:
    """同流程运行互斥上下文管理器：占用中抛 FlowRunBusyError；正常/异常路径均释放。"""
    if not acquire_flow_run(flow_id):
        raise FlowRunBusyError(f"流程 {flow_id} 正在运行中")
    try:
        yield
    finally:
        release_flow_run(flow_id)


def build_flow_model(
    flow_id: int,
    name: str,
    dsl: dict,
    allow_empty: bool = False,
    flow_resolver: FlowResolver | None = None,
) -> FlowModel:
    """dict DSL → FlowModel，并做与保存口径一致的校验。

    allow_empty=True（新建/保存草稿）：跳过「至少一个节点」结构校验，
    其余校验（节点 id 唯一、拓扑、SQL 只读）保留。
    flow_resolver（B5 子流程）：非空时对 subflow 节点做跨流程校验——
    target_flow_id 必填/为整数（无 resolver 也校验形状）+ 目标存在性 +
    引用链 DFS 防环（自引用/多层环保存即 422）。
    校验失败抛 DslValidationError / SqlGuardError，由调用方包装成 HTTP 错误。
    """
    f = FlowModel(
        id=flow_id,
        name=name,
        nodes=[Node(**n) for n in dsl.get("nodes", [])],
        edges=[Edge(**e) for e in dsl.get("edges", [])],
        groups=[FlowGroup(**g) for g in dsl.get("groups", [])],
    )
    if not allow_empty:
        validate(f)
    else:
        ids = [n.id for n in f.nodes]
        if len(ids) != len(set(ids)):
            raise DslValidationError("节点 id 必须唯一")
        if f.nodes:
            topological_order(f)
        validate_groups(f)
    # 早拦截：所有 sql_source 节点的 SQL 必须是只读 SELECT，timeout/max_rows 配置合法（≥0）；window 节点配置形状必须合法
    # W8：mock 模式（mock_rows > 0）SQL 不参与执行——留空/占位也合法，跳过只读校验
    # Run32-C：禁用节点（disabled=True）跳过——不阻塞保存/发布，重新启用时再校验
    for n in f.nodes:
        if n.disabled:
            continue
        if n.type == "sql_source":
            if not (n.config.get("mock_rows") or 0) > 0:
                validate_readonly_sql(n.config.get("sql", ""))
            validate_sql_source_node(n)
        elif n.type == "window":
            validate_window_node(n, [e for e in f.edges if e.target == n.id])
        elif n.type == "notify":
            validate_notify_node(n)
        elif n.type == "transform":
            # Run57-C：transform 配置形状早拦截（含 sample 的 n/pct/seed 校验）。
            # 注意：新建/保存草稿走 allow_empty=True 不调 validate()，此处循环是
            # 保存路径的唯一校验点（_node_checks 只覆盖发布/试运行的 validate 路径）
            validate_transform_node(n)
        elif n.type == "join":
            # Run60-C：join 配置形状早拦截（join_type 白名单 + max_rows ≥ 0）。
            # 保存路径走 allow_empty=True 不调 validate()，此处是保存路径唯一校验点
            validate_join_node(n)
        elif n.type == "script":
            # Run40-A：脚本节点 code 非空 + 长度上限（保存即 422，与发布/试运行口径一致）
            _check_script_node(n)
    # B5 子流程：配置形状必查（target_flow_id 必填/为整数）；提供 resolver 时
    # 追加目标存在性 + 引用链防环（自引用/多层环保存即 422）
    subflow_nodes = [n for n in f.nodes if n.type == "subflow"]
    if subflow_nodes and flow_resolver is not None and f.id is not None:
        check_subflow_cycles(f, flow_resolver)
    else:
        for n in subflow_nodes:
            validate_subflow_node(n, flow_resolver)
    return f


def _pinned_sources_allowed(db: Session, flow: FlowModel, owner_id: int | None) -> bool:
    """在后台读取文件、表单或命中 SQL 缓存前，一次核对本层启用节点的资产归属。"""
    required: dict[type, set[int]] = {DataSource: set(), FileAsset: set(), Form: set()}
    for node in flow.nodes:
        if node.disabled:
            continue
        if node.type == "sql_source":
            model, key = DataSource, SqlSourceConfig(**node.config).datasource_id
        elif node.type == "excel_source":
            model, key = FileAsset, ExcelSourceConfig(**node.config).file_id
        elif node.type == "form_source":
            model, key = Form, FormSourceConfig(**node.config).form_id
        else:
            continue
        if key is not None:
            if not 0 < key <= 2**63 - 1:
                return False
            required[model].add(key)
    for model, keys in required.items():
        if not keys:
            continue
        query = select(model.id)
        if owner_id is not None:
            orgs = select(OrgMember.org_id).where(OrgMember.user_id == owner_id)
            query = query.where(model.owner_id == owner_id, or_(model.org_id.is_(None), model.org_id.in_(orgs)))
        if model is Form:
            query = query.where(Form.deleted_at.is_(None))
        ids = list(keys)
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            if len(db.scalars(query.where(model.id.in_(batch))).all()) != len(batch):
                return False
    return True


def make_flow_resolver(db: Session, user: Any = None) -> ScopedFlowResolver:
    """保存和执行共用一个解析器。固定版本只读发布快照，缺失时不改读草稿。"""
    owner_id = user.id if user is not None and not user.is_admin else None

    def lookup(flow_id: int, version: str | None, scope_id: int | None) -> FlowModel | None:
        pinned = bool(version) or scope_id is not None
        definition = FlowVersion.dsl if version else Flow.dsl
        query = db.query(Flow.id, Flow.name, definition).select_from(Flow).filter(
            Flow.id == flow_id, Flow.deleted_at.is_(None)
        )
        if version:
            query = query.join(FlowVersion, FlowVersion.flow_id == Flow.id).filter(
                FlowVersion.version == version
            )
        # 编辑者和试运行者仍须本人拥有目标或为管理员，组织写权不扩大此范围。
        if owner_id is not None:
            query = query.filter(Flow.owner_id == owner_id)
        if scope_id:
            # 固定引用及其后续链还须在根流程所有者的权限内。后台运行也核验此主体。
            root = aliased(Flow)
            memberships = select(OrgMember.org_id).where(OrgMember.user_id == root.owner_id).correlate(root)
            query = query.join(root, root.id == scope_id).join(User, User.id == root.owner_id).filter(
                root.deleted_at.is_(None), User.is_active.is_(True),
                or_(User.is_admin.is_(True), Flow.owner_id == root.owner_id),
                or_(User.is_admin.is_(True), root.org_id.is_(None), root.org_id.in_(memberships)),
            )
        elif user is None and pinned:
            # 新建、复制和导入时根流程尚无编号，只有明确的登录用户能作为所有者。
            return None
        if pinned:
            author = aliased(User)
            membership = select(OrgMember.org_id).where(OrgMember.user_id == Flow.owner_id).correlate(Flow)
            query = query.join(author, author.id == Flow.owner_id).add_columns(
                Flow.owner_id, author.is_admin.label("owner_admin"),
            ).filter(
                author.is_active.is_(True),
                or_(author.is_admin.is_(True), Flow.org_id.is_(None), Flow.org_id.in_(membership)),
            )
        row = query.one_or_none()
        if row is None:
            return None
        try:
            flow = build_flow_model(row.id, row.name, row.dsl or {}, allow_empty=not version)
            if pinned and not _pinned_sources_allowed(db, flow, None if row.owner_admin else row.owner_id):
                return None
            return flow
        except (AttributeError, TypeError, ValueError, DslValidationError, SqlGuardError):
            return None

    return ScopedFlowResolver(lookup)


def build_engine(db: Session, user: Any = None, cancel_check: Callable[[], bool] | None = None,
                 on_node_event: Callable[[str, dict], None] | None = None,
                 delivery_headers: dict[str, str] | None = None) -> Engine:
    """构造执行引擎：数据源按用户可见范围（user=None 时全量，开放端口/定时任务用）。

    惰性 provider：流程不含 sql_source / excel_source 时无需任何数据源即可运行；
    只有真正执行且数据源缺失/无权访问时才报错。
    cancel_check（L2）：非空时引擎在每节点前 / SQL 分批读取循环内检查取消请求。
    on_node_event（Run33-E）：非空时引擎逐节点回调（试运行进度上报，其余调用方不传）。
    delivery_headers（Run50-A）：非空时注入引擎——本次运行期间 http_source 节点
    的出站请求合并携带（用户头覆盖节点同名配置头）；Webhook 投递专用，其余
    调用方（调试/调度/开放端口）不传即零行为变化。
    """
    owner_id = user.id if user is not None and not user.is_admin else None
    sources = RunSources(db, owner_id)

    return Engine(
        connection_provider=sources.connection,
        file_provider=sources.file,
        source_scope=sources,
        flow_provider=make_flow_resolver(db, user),
        cancel_check=cancel_check,
        on_node_event=on_node_event,
        mask_provider=sources.masks,
        delivery_headers=delivery_headers,
        db_session=db,
    )


def row_count(output: Any) -> int:
    """流程输出 → 行数（兼容裸列表与输出节点 {records, count} 两种形状）。"""
    if isinstance(output, list):
        return len(output)
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return len(output["records"])
    return 0


def build_cancel_check(run_id: int, *, background: bool = False) -> Callable[[], bool]:
    """本进程即时检查。后台任务和多实例还在执行检查点限频读取持久取消标记。"""
    from . import cancellation

    if not background and not settings.multi_instance_lock:
        return lambda: cancellation.is_requested(run_id)

    from .db import SessionLocal

    # SQL 读取可能在独立线程中运行，不能复用执行器的 Session 或它的旧事务快照。
    flag = select(FlowRun.cancel_requested).where(FlowRun.id == run_id)
    next_poll = monotonic() + 1

    def check() -> bool:
        nonlocal next_poll
        if cancellation.is_requested(run_id):
            return True
        now = monotonic()
        if now < next_poll:
            return False
        next_poll = now + 1
        try:
            with SessionLocal() as reader:
                return bool(reader.scalar(flag))
        except SQLAlchemyError:
            # 短暂断连不把正常运行判定为取消，后续检查点仍可重试。
            logger.warning("cancel flag unavailable run_id=%s", run_id, exc_info=True)
            return False

    return check


def start_run(
    db: Session,
    *,
    flow_id: int | None,
    version: str,
    source: str,
    api_key_id: int | None = None,
    schedule_id: int | None = None,
    params_keys: list[str] | None = None,
    params: dict | None = None,
) -> FlowRun:
    """运行开始：先落一条 status='running' 的记录（L2 取消功能需要运行 id）。

    返回带 id 的 FlowRun；执行结束后调用 record_run(run=...) 写终态。
    同时发布 run.started 事件（监控页 SSE 即时显示「运行中」行）。
    """
    run = FlowRun(
        flow_id=flow_id,
        version=version,
        api_key_id=api_key_id,
        schedule_id=schedule_id,
        source=source,
        status="running",
        params_keys=params_keys or [],
        params=params,
    )
    db.add(run)
    db.commit()
    from .events import publish_run

    publish_run(db, run)
    return run


def settle_run(db: Session, run: FlowRun, *, error: bool, cancelled: bool) -> bool:
    """认领最终状态，返回是否应走取消分支。与随后 record_run 的详情一起提交。

    引擎最后一次检查和写入之间仍可能收到取消。与取消端点竞争同一条 running 行，
    并用开始时间区分清理历史后 SQLite 可能复用的编号。此处不依赖 Session 内的旧状态。
    """
    status = "cancelled" if cancelled else ("error" if error else "ok")
    current = db.query(FlowRun).filter(
        FlowRun.id == run.id, FlowRun.flow_id == run.flow_id, FlowRun.created_at == run.created_at,
    )
    pending = current.filter(FlowRun.status == "running")
    if not cancelled:
        pending = pending.filter(FlowRun.cancel_requested.is_not(True))
    claimed = pending.update({FlowRun.status: status}, synchronize_session=False)
    if not claimed:
        # 本地执行时取消端点只写请求标记；其他进程也可能已将该运行标为 cancelled。
        accepted = current.filter(or_(
            (FlowRun.status == "running") & FlowRun.cancel_requested.is_(True),
            FlowRun.status == "cancelled",
        )).update({FlowRun.status: "cancelled"}, synchronize_session=False)
        if not accepted:
            # 记录已被清理或由另一个执行器结算，禁止按旧 id 盲写详情。
            from fastapi import HTTPException

            raise HTTPException(status_code=409, detail="运行已结束或记录已清理")
        status = "cancelled"
    set_committed_value(run, "status", status)
    return status == "cancelled"


def record_run(
    db: Session,
    *,
    flow_id: int | None,
    version: str,
    source: str,
    status: str = "ok",
    duration_ms: int = 0,
    error: str = "",
    row_count: int = 0,
    params_keys: list[str] | None = None,
    params: dict | None = None,
    output: Any = None,
    node_outputs: dict | None = None,
    node_sqls: dict | None = None,
    node_durations: dict | None = None,
    api_key_id: int | None = None,
    schedule_id: int | None = None,
    result_snapshot: dict | None = None,
    request_params_masked: dict | None = None,
    output_preview: Any = None,
    run: FlowRun | None = None,
) -> FlowRun:
    """写一条运行历史并提交。error 统一截断到 2000 字符（防脏数据撑库）。

    result_snapshot 缺省时按输出自动构建（D2 数据对账：≤100 行存全量，
    超出存前 100 行 + 列 hash/min/max；非列表输出不落快照）。
    request_params_masked / output_preview 为 S2 运行详情快照（脱敏入参/输出预览）。
    run（L2）非空时复用该行（start_run 创建的 running 行）写终态，
    否则新建一行——兼容旧调用方（限流拒绝等无运行期场景）。
    """
    if result_snapshot is None and output is not None:
        result_snapshot = build_snapshot(output)
    if run is None:
        run = FlowRun(flow_id=flow_id, version=version, api_key_id=api_key_id)
    elif run.status == "running":
        # 兼容直接调用 record_run 的执行器。需要按终态决定响应、告警或重试的入口先认领。
        if settle_run(db, run, error=status == "error", cancelled=status == "cancelled"):
            if status != "cancelled":
                status, error = "cancelled", "运行已取消"
    elif run.status != status:
        raise ValueError("运行状态已确定，不能改写为其他状态")
    run.flow_id = flow_id
    run.version = version
    run.api_key_id = api_key_id
    run.schedule_id = schedule_id
    run.source = source
    run.status = status
    run.duration_ms = duration_ms
    run.error = error[:2000]
    run.row_count = row_count
    run.params_keys = params_keys or []
    run.params = params
    run.output = output
    run.node_outputs = node_outputs
    run.node_sqls = node_sqls
    run.node_durations = node_durations
    run.result_snapshot = result_snapshot
    run.request_params_masked = request_params_masked
    run.output_preview = output_preview
    db.add(run)
    db.commit()
    # I1 SSE：运行落库后发布事件（完成/失败），监控页实时刷新不再等 30s 轮询
    from .events import publish_run

    publish_run(db, run)
    return run
