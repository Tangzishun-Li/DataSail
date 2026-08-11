"""流程运行通用逻辑：DSL → FlowModel 构建校验、引擎构造、运行历史落库。

曾被 flows / open / webhooks / scheduler / testcases 五个模块各自复制一份，
这里统一收敛，保证校验口径与落库字段一致：

- build_flow_model：dict DSL → FlowModel + 拓扑/引用校验 + SQL 只读校验
  （抛 DslValidationError / SqlGuardError，HTTP 层自行决定如何包装）
- build_engine：按数据源可见范围构造 Engine（file_provider 一并注入）
- start_run / record_run / row_count：运行历史写入与输出行数统计。
  L2 运行取消：start_run 先落 status='running' 行（拿到 run_id 供取消端点用），
  record_run(run=...) 复用该行写终态；build_cancel_check 生成引擎取消检查闭包。
- acquire_flow_run / release_flow_run / flow_run_guard：U2 同流程并发运行互斥
  （进程内）。试运行 / 定时调度 / 开放端口 / Webhook / 重跑 / 用例运行六条引擎
  执行入口统一接入，保证同一流程同一时刻只有一个执行实例，避免并发触发造成
  重复副作用（重 SQL 双跑、HTTP 节点/写库节点双写双调用）。
  限制：进程内互斥只覆盖单进程部署（默认 uvicorn 单 worker + 调度线程）；
  多 worker / 多实例需 DB 级 running 标记，见 docs/roadmap.md 展望（未实现）。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from sqlalchemy.orm import Session

from .datasource import build_engine_map
from .engine.dsl import Edge, Flow as FlowModel, FlowGroup, Node
from .engine.engine import Engine
from .engine.sqlguard import validate_readonly_sql
from .engine.validator import (
    DslValidationError, FlowResolver, check_subflow_cycles, topological_order,
    validate, validate_groups, validate_sql_source_node, validate_subflow_node,
    validate_window_node,
)
from .models import DataSource, FileAsset, Flow, FlowRun
from .runlog import build_snapshot

# ---------------------------------------------------------------------------
# U2：同流程并发运行互斥（进程内）
# ---------------------------------------------------------------------------
# 同一流程同时只允许一个执行实例。六条引擎执行入口共用：
#   flows.debug_run（试运行）→ 占用中 409
#   scheduler.execute_schedule（定时调度 / 手动立即运行）→ 占用中跳过并推进下一周期
#   open._execute（开放端口 API）→ 占用中 429（与 L4 限流语义一致）
#   webhooks.trigger_webhook（公开触发）→ 占用中 429
#   runs.rerun_run（运行重跑）→ 占用中 409
#   testcases._run_case（用例运行）→ 占用中 409
# 非阻塞 try-acquire：占用中立即拒绝，不等待、不死锁；调用方负责 try/finally 释放。
# 覆盖范围仅单进程部署（默认 uvicorn 单 worker + 调度线程）；多 worker / 多实例
# 部署需 DB 级 running 标记（docs/roadmap.md 展望，未实现）。
_flow_run_lock = threading.Lock()
_active_flow_runs: set[int] = set()


class FlowRunBusyError(Exception):
    """同一流程已在运行中（进程内互斥拒绝）。"""


def acquire_flow_run(flow_id: int) -> bool:
    """非阻塞获取「流程运行互斥」。True=获取成功；False=该流程正在运行中。"""
    with _flow_run_lock:
        if flow_id in _active_flow_runs:
            return False
        _active_flow_runs.add(flow_id)
        return True


def release_flow_run(flow_id: int) -> None:
    """释放「流程运行互斥」（幂等：未持有也安全）。"""
    with _flow_run_lock:
        _active_flow_runs.discard(flow_id)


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
    # Run21-D：禁用节点（enabled=False）跳过——不阻塞保存/发布，重新启用时再校验
    for n in f.nodes:
        if not n.enabled:
            continue
        if n.type == "sql_source":
            if not (n.config.get("mock_rows") or 0) > 0:
                validate_readonly_sql(n.config.get("sql", ""))
            validate_sql_source_node(n)
        elif n.type == "window":
            validate_window_node(n, [e for e in f.edges if e.target == n.id])
    # B5 子流程：配置形状必查（target_flow_id 必填/为整数）；提供 resolver 时
    # 追加目标存在性 + 引用链防环（自引用/多层环保存即 422）
    subflow_nodes = [n for n in f.nodes if n.type == "subflow"]
    for n in subflow_nodes:
        validate_subflow_node(n, flow_resolver)
    if subflow_nodes and flow_resolver is not None:
        check_subflow_cycles(f, flow_resolver)
    return f


def build_engine(db: Session, user: Any = None, cancel_check: Callable[[], bool] | None = None) -> Engine:
    """构造执行引擎：数据源按用户可见范围（user=None 时全量，开放端口/定时任务用）。

    惰性 provider：流程不含 sql_source / excel_source 时无需任何数据源即可运行；
    只有真正执行且数据源缺失/无权访问时才报错。
    cancel_check（L2）：非空时引擎在每节点前 / SQL 分批读取循环内检查取消请求。
    """
    q = db.query(DataSource)
    if user is not None and not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    engine_map = build_engine_map(q.all())

    def provider(ds_id: int):
        # P1-4：模板骨架的「数据查询」节点数据源为空 → 给出可读提示，而不是 #None 报错
        if ds_id is None:
            raise RuntimeError("数据源未配置：请在「数据查询」节点的属性面板中选择数据源后重试")
        if ds_id not in engine_map:
            raise RuntimeError(f"数据源 #{ds_id} 不存在或无权访问，请先到「数据源」页创建/检查")
        return engine_map[ds_id]

    def file_provider(file_id: int):
        asset = db.get(FileAsset, file_id)
        if asset is None:
            raise RuntimeError(f"文件 #{file_id} 不存在")
        if user is not None and not user.is_admin and asset.owner_id != user.id:
            raise RuntimeError(f"文件 #{file_id} 不存在或无权访问")
        return asset.content

    def flow_provider(flow_id: int) -> FlowModel | None:
        """B5 子流程目标加载：仅解析未删除且当前用户可见的流程（None = 不可见）。

        user=None（开放端口/定时任务）时全量可见；软删除流程视为不存在（H6）。
        DSL 解析失败也视为不可用（None），由引擎给出可读报错。
        """
        row = db.get(Flow, flow_id)
        if row is None or row.deleted_at is not None:
            return None
        if user is not None and not user.is_admin and row.owner_id != user.id:
            return None
        try:
            return build_flow_model(row.id, row.name, row.dsl or {}, allow_empty=True)
        except Exception:  # noqa: BLE001 — 脏 DSL 视为不可解析
            return None

    return Engine(
        connection_provider=provider,
        file_provider=file_provider,
        flow_provider=flow_provider,
        cancel_check=cancel_check,
    )


def row_count(output: Any) -> int:
    """流程输出 → 行数（兼容裸列表与输出节点 {records, count} 两种形状）。"""
    if isinstance(output, list):
        return len(output)
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return len(output["records"])
    return 0


def build_cancel_check(run_id: int) -> Callable[[], bool]:
    """生成引擎取消检查闭包：查询进程内取消登记表（L2）。

    与 POST /api/runs/{id}/cancel 的内存登记成对；落库 cancel_requested
    为双保险（审计/残留行识别），引擎侧只读内存集合（零 DB 开销、跨线程安全）。
    """
    from . import cancellation

    return lambda: cancellation.is_requested(run_id)


def start_run(
    db: Session,
    *,
    flow_id: int | None,
    version: str,
    source: str,
    api_key_id: int | None = None,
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
