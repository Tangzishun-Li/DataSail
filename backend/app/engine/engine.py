"""执行引擎主入口：按拓扑序逐节点执行，节点间传递 DataFrame。"""
from __future__ import annotations

import fnmatch
import time
from collections.abc import Iterable
from typing import Any, Callable, Protocol, cast

from .cache import ResultCache, cache_key, result_cache
from .dsl import (
    BranchConfig, ConstantConfig, CsvSourceConfig, DataFrame, ExcelSourceConfig,
    Flow, FormSourceConfig, HttpSourceConfig, JoinConfig, Node, NotifyConfig,
    OutputConfig, RunCancelled, RunResult, ScriptConfig, SqlSourceConfig,
    StartConfig, SubflowConfig, TransformConfig, UnionConfig, ChartConfig,
    ValidateConfig, WindowConfig,
)
from .lineage import CellError, Lineage
from .nodes import (
    ConnectionProvider, FileProvider, apply_mask, execute_branch, execute_constant,
    execute_csv_source, execute_excel_source, execute_form_source,
    execute_http_source, execute_join,
    execute_chart, execute_notify, execute_output, execute_script,
    execute_sql_source, execute_start, execute_transform, execute_union,
    execute_validate, execute_window, render_sql_final,
)
from .validator import FlowResolver, incoming_edges, outgoing_edges, resolve_subflow, validate


class SourceScope(Protocol):
    """宿主提供的单次运行资源。引擎独立使用时无需数据库依赖。"""

    def prepare(self, nodes: Iterable[Node]) -> None: ...
    def require_source(self, ds_id: int | None) -> object: ...
    def close(self) -> None: ...


class Engine:
    """流程执行引擎。用法：

    engine = Engine(connection_provider=lambda ds_id: sqlalchemy_engine)
    result = engine.run(flow, params={"status": "PAID", "min_amount": 100})
    """

    def __init__(
        self,
        connection_provider: ConnectionProvider | Callable[[int], Any],
        file_provider: FileProvider | Callable[[int], bytes] | None = None,
        cache: ResultCache | None = None,
        cancel_check: Callable[[], bool] | None = None,
        flow_provider: FlowResolver | None = None,
        on_node_event: Callable[[str, dict[str, Any]], None] | None = None,
        # Run40-E 数据源级脱敏：datasource_id -> mask_fields 模式列表（精确列名/glob）。
        # None = 未配置脱敏（不注入即零开销）。输出层打码在 engine.run 内解析。
        mask_provider: Callable[[int], list[str]] | None = None,
        # Run50-A 出站自定义请求头：非空时本次运行期间 http_source 节点的出站
        # 请求合并携带（用户头覆盖节点同名配置头）。Webhook 投递专用，其余
        # 调用方不传即零行为变化。
        delivery_headers: dict[str, str] | None = None,
        # Run65-P1-5：表单数据源节点需要 DB session 直接查询 form_responses 表。
        # 由 runner.build_engine 注入；测试可注入内存 mock。
        db_session: Any = None,
        source_scope: SourceScope | None = None,
    ):
        self.connection_provider = connection_provider
        self.file_provider = file_provider
        # E3：进程内共享结果缓存（默认模块单例；测试可注入带假时钟的实例）
        self.cache = cache if cache is not None else result_cache
        # L2 协作式取消：返回 True 时引擎在检查点中止执行（抛 RunCancelled）。
        # 检查点 = 每节点执行前 + SQL 数据源分批读取循环内（每 500 行）。
        self.cancel_check = cancel_check
        # B5 子流程：按 flow_id 加载目标流程 DSL 的解析器（None = 未注入，运行期报错）。
        # 由 runner.build_engine 注入 DB 实现；测试可注入内存 dict 版。
        self.flow_provider = flow_provider
        # B5 子流程防环：当前执行链上的 flow id 栈（run() 进入时压栈、退出时弹栈）。
        self._subflow_stack: list[int] = []
        self._inside_pin = False
        # Run33-E：逐节点进度回调（kind='started' / 'done'，payload 含 node_id/status/
        # duration_ms）。试运行 debug-run 用它向 SSE 事件总线发布节点级进度；
        # 其他调用方（调度/开放端口/Webhook）不注入即为 None，零开销。
        self.on_node_event = on_node_event
        # Run40-E 数据源级脱敏：datasource_id -> mask_fields（精确列名/glob 模式列表）。
        # engine.run 在 sql_source 节点执行后解析为帧上实际命中的列名，输出节点统一打码。
        self.mask_provider = mask_provider
        # Run50-A：出站自定义请求头（http_source 合并携带；子流程同引擎实例共享）。
        self.delivery_headers = delivery_headers
        # Run65-P1-5：表单数据源节点直接访问 DB session（查询 form_responses 表）。
        self.db_session = db_session
        self.source_scope = source_scope
        self._run_depth = 0

    def _emit_node(self, kind: str, node_id: str, status: str | None = None, duration_ms: int = 0) -> None:
        """触发逐节点进度回调（异常不外抛——进度上报故障不得影响执行主流程）。"""
        if self.on_node_event is None:
            return
        payload: dict[str, Any] = {"node_id": node_id}
        if kind == "done":
            payload["status"] = status
            payload["duration_ms"] = duration_ms
        try:
            self.on_node_event(kind, payload)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 主入口 ----------

    def run(
        self,
        flow: Flow,
        params: dict[str, Any] | None = None,
        seed_frames: dict[str, DataFrame] | None = None,
        *,
        trace_files: bool = False,
    ) -> RunResult:
        """执行流程。

        seed_frames（B5 子流程入参注入）：node_id → 预置输出帧，命中节点视为已执行
        跳过；start 节点仍照常解析参数上下文（子流程内部表达式可引用父流程参数）。
        """
        params = params or {}
        t0 = time.perf_counter()
        result = RunResult(flow_id=flow.id)
        # B5 子流程防环（运行期兜底）：执行栈上已存在本流程 = 引用环（保存校验之外
        # 的防线——流程可能被直接改库/绕过保存路径，运行期必须自证无环）。
        if flow.id is not None and flow.id in self._subflow_stack:
            result.error = (
                "子流程引用存在循环: 流程 #"
                + " → ".join(str(x) for x in [*self._subflow_stack, flow.id])
            )
            result.duration_ms = int((time.perf_counter() - t0) * 1000)
            return result
        if flow.id is not None:
            self._subflow_stack.append(flow.id)
        self._run_depth += 1
        try:
            ordered = validate(flow)
            frames: dict[str, DataFrame] = dict(seed_frames or {})
            if self.source_scope is not None:
                self.source_scope.prepare(n for n in ordered if not n.disabled and n.id not in frames)
            # 分支路由槽：<target_id>:in -> DataFrame（同目标多分支边自动 concat）
            routes: dict[str, DataFrame] = {}
            # 参数上下文：开始节点输出（含默认值/类型转换），供表达式求值引用
            param_ctx: dict[str, Any] = {}
            final_output: Any = None
            # Run40-E 输出层脱敏：本流程运行期累计的脱敏列名（来自各 sql_source 节点
            # 所属数据源的 mask_fields，按帧真实 schema 解析 glob）。输出节点据此打码，
            # 计算链（join 键 / transform）保持原始值。
            masked_columns: set[str] = set()

            for node in ordered:
                # L2 协作式取消：每节点执行前检查一次（含便签节点前）
                if self.cancel_check is not None and self.cancel_check():
                    raise RunCancelled("运行已取消")
                # 便签节点（Run 13）：纯注释，跳过执行（不产生数据帧）
                if node.type == "note":
                    self._emit_node("started", node.id)
                    result.node_status[node.id] = "ok"
                    result.node_durations[node.id] = 0
                    self._emit_node("done", node.id, status="ok", duration_ms=0)
                    continue
                # B5 子流程入参注入：预置帧节点视为已执行；start 仍解析参数上下文
                # （子流程内部 SQL/表达式照常引用父流程参数）
                if node.id in frames:
                    self._emit_node("started", node.id)
                    if node.type == "start":
                        out = execute_start(StartConfig(**node.config), params)
                        param_ctx = out.records[0] if out.records else {}
                    self._emit_node("done", node.id, status="ok", duration_ms=0)
                    continue
                # Run32-C：禁用节点（disabled=True）——跳过执行器，输出空数据帧
                # {schema: [], records: []} 并标记 skipped（node_status="skipped"，
                # runs 详情可见「已跳过」）；不切断连线——下游节点照常执行，空输入
                # 语义由各节点既有行为决定（如 transform 空输入 → 空输出，join 空表 → 空）。
                # 禁用 branch 不再做条件路由：出边下游按无路由槽回退空帧，同样不崩溃。
                if node.disabled:
                    self._emit_node("started", node.id)
                    out = DataFrame.empty()
                    frames[node.id] = out
                    result.node_outputs[node.id] = out
                    result.node_status[node.id] = "skipped"
                    result.node_durations[node.id] = 0
                    self._emit_node("done", node.id, status="skipped", duration_ms=0)
                    continue
                node_t0 = time.perf_counter()
                self._emit_node("started", node.id)
                try:
                    inputs = self._collect_inputs(flow, node, frames, routes)
                    if node.type == "start":
                        out = execute_start(StartConfig(**node.config), params)
                        param_ctx = out.records[0] if out.records else {}
                    elif node.type == "sql_source":
                        # 参数以「开始」节点解析结果为准（含默认值与类型转换）
                        effective_params = param_ctx if param_ctx else params
                        sql_config = SqlSourceConfig(**node.config)
                        out = self._run_sql_source(node.id, sql_config, effective_params, result)
                        # Run40-E：把数据源 mask_fields（精确列名/glob）解析为
                        # 帧上实际命中的列名，累计到输出层脱敏集合（缓存命中帧
                        # 同样按当前 schema 解析，mask 配置变更即时生效）
                        masked_columns |= self._resolve_mask_columns(sql_config.datasource_id, out)
                    elif node.type == "http_source":
                        effective_params = param_ctx if param_ctx else params
                        out = execute_http_source(
                            HttpSourceConfig(**node.config),
                            effective_params,
                            self.delivery_headers,
                        )
                    elif node.type == "csv_source":
                        out = execute_csv_source(CsvSourceConfig(**node.config))
                    elif node.type == "excel_source":
                        if self.file_provider is None:
                            raise RuntimeError("文件数据源节点需要 file_provider（当前环境未注入）")
                        out = execute_excel_source(
                            ExcelSourceConfig(**node.config), cast(FileProvider, self.file_provider),
                            source_node_id=node.id if trace_files else None,
                        )
                    elif node.type == "form_source":
                        if self.db_session is None:
                            raise RuntimeError("表单数据源节点需要 db_session（当前环境未注入）")
                        effective_params = param_ctx if param_ctx else params
                        out = execute_form_source(
                            FormSourceConfig(**node.config), self.db_session, effective_params
                        )
                    elif node.type == "join":
                        jc = JoinConfig(**node.config)
                        out = execute_join(
                            jc,
                            _require_frame(frames, jc.left_node, "连接左表"),
                            _require_frame(frames, jc.right_node, "连接右表"),
                        )
                    elif node.type == "transform":
                        out = execute_transform(
                            TransformConfig(**node.config), _merge_inputs(inputs), param_ctx
                        )
                    elif node.type == "branch":
                        merged = _merge_inputs(inputs)
                        true_frame, false_frame = execute_branch(
                            BranchConfig(**node.config), merged, param_ctx
                        )
                        out = merged  # 分支节点自身透传（供 debug 查看）
                        for e in outgoing_edges(flow, node.id):
                            slot = f"{e.target}:in"
                            if e.condition is True:
                                routes[slot] = _concat_route(routes.get(slot), true_frame)
                            elif e.condition is False:
                                routes[slot] = _concat_route(routes.get(slot), false_frame)
                            else:
                                routes[slot] = _concat_route(routes.get(slot), merged)
                    elif node.type == "union":
                        out = execute_union(UnionConfig(**node.config), inputs)
                    elif node.type == "constant":
                        out = execute_constant(ConstantConfig(**node.config))
                    elif node.type == "script":
                        out = execute_script(
                            ScriptConfig(**node.config), _merge_inputs(inputs), param_ctx
                        )
                    elif node.type == "validate":
                        out = execute_validate(
                            ValidateConfig(**node.config), _merge_inputs(inputs)
                        )

                    elif node.type == "window":
                        out = execute_window(WindowConfig(**node.config), _merge_inputs(inputs))
                    elif node.type == "notify":
                        # B4 消息推送：逐条渲染模板推送外部通道，输出透传上游帧；
                        # 推送失败只 warning 不阻断（execute_notify 内部容错）
                        out = execute_notify(NotifyConfig(**node.config), _merge_inputs(inputs))
                    elif node.type == "subflow":
                        # B5 子流程：按指定发布版本或当前草稿执行，输出帧作为本节点输出透传；
                        # 参数上下文沿用父流程解析结果（无入边时子流程独立运行）
                        out = self._run_subflow(
                            SubflowConfig(**node.config),
                            _merge_inputs(inputs),
                            param_ctx if param_ctx else params,
                        )
                    elif node.type == "output":
                        merged = _merge_inputs(inputs)
                        out = merged
                        # Run 13：多输出端点——每个输出节点都收集最终结果
                        # Run40-E：输出层统一打码（masked_columns 来自各 sql_source 数据源配置）
                        result.outputs[node.id] = execute_output(
                            OutputConfig(**node.config), merged, mask_columns=masked_columns
                        )
                        final_output = result.outputs[node.id]
                        # 输出节点帧同样打码（debug 面板节点输出不泄漏明文；计算链
                        # 其余节点保持原始值——join 键 / transform 不受影响）
                        if masked_columns:
                            masked_frame = DataFrame.from_records(
                                apply_mask([dict(r) for r in merged.records], masked_columns)
                            )
                            masked_frame.truncated = merged.truncated
                            masked_frame.warning = merged.warning
                            out = masked_frame
                            result.masked_frames.add(node.id)
                    elif node.type == "chart":
                        # 图表节点（输出类）：引擎侧聚合，最终输出含 chart 配置 JSON；
                        # 节点自身输出帧 = 聚合后的数据帧（供 debug 面板/节点下方渲染）
                        merged = _merge_inputs(inputs)
                        final_output = execute_chart(ChartConfig(**node.config), merged)
                        result.outputs[node.id] = final_output
                        out = DataFrame.from_records(final_output["records"])
                    else:
                        raise ValueError(f"未知节点类型: {node.type}")

                    if trace_files and out._lineage is None and any(f._lineage is not None for f in inputs):
                        # 脚本等节点可能彻底改变行列。丢弃未知映射，保留下游数据错误脱敏。
                        out._lineage = Lineage()
                    # W1：上游截断标记沿数据流传递——下游节点基于不完整数据计算时
                    # 同样标注（join/transform 等产生的新帧默认不带标记，这里补上），
                    # 直到输出节点透传到试运行面板与开放端口响应
                    for f in inputs:
                        if f.truncated:
                            out.truncated = True
                            out.warning = out.warning or f.warning
                            break

                    frames[node.id] = out
                    result.node_outputs[node.id] = out
                    if masked_columns:
                        result.node_masks[node.id] = sorted(
                            c.name for c in out.schema if c.name in masked_columns
                        )
                    result.node_status[node.id] = "ok"
                    self._emit_node(
                        "done", node.id, status="ok",
                        duration_ms=int((time.perf_counter() - node_t0) * 1000),
                    )
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, RunCancelled):
                        # L2：节点执行中被取消（SQL 分批读取检查点命中）——节点标记 cancelled
                        result.node_status[node.id] = "cancelled"
                        result.node_errors[node.id] = str(exc)
                        self._emit_node(
                            "done", node.id, status="cancelled",
                            duration_ms=int((time.perf_counter() - node_t0) * 1000),
                        )
                        raise
                    result.node_status[node.id] = "error"
                    if isinstance(exc, CellError) and trace_files:
                        result.node_issues[node.id] = exc.issue
                    result.node_errors[node.id] = str(exc) if isinstance(exc, CellError) else f"{type(exc).__name__}: {exc}"
                    self._emit_node(
                        "done", node.id, status="error",
                        duration_ms=int((time.perf_counter() - node_t0) * 1000),
                    )
                    raise
                finally:
                    result.node_durations[node.id] = int((time.perf_counter() - node_t0) * 1000)

            result.output = final_output
            result.duration_ms = int((time.perf_counter() - t0) * 1000)
            return result
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, RunCancelled):
                # L2：取消是主动中止而非执行失败——error 给可读文案，cancelled=True
                result.cancelled = True
                result.error = str(exc) or "运行已取消"
            else:
                result.error = str(exc) if isinstance(exc, CellError) else f"{type(exc).__name__}: {exc}"
            result.duration_ms = int((time.perf_counter() - t0) * 1000)
            return result
        finally:
            if trace_files:
                # 调试只保留失败单元格的坐标，释放成功节点各自的行索引。
                for frame in result.node_outputs.values():
                    frame._lineage = None
            # B5：退出本流程执行链（子流程防环栈与 run() 进入时压栈成对）
            if flow.id is not None:
                self._subflow_stack.pop()
            self._run_depth -= 1
            if self._run_depth == 0 and self.source_scope is not None:
                self.source_scope.close()

    def run_or_raise(self, flow: Flow, params: dict[str, Any] | None = None) -> RunResult:
        result = self.run(flow, params)
        if result.error:
            raise RuntimeError(result.error)
        return result

    # ---------- 内部 ----------

    def _resolve_mask_columns(self, ds_id: int | None, frame: DataFrame) -> set[str]:
        """Run40-E：把数据源 mask_fields（精确列名 / glob）解析为帧上实际命中的列名。

        按帧的真实 schema 匹配（SQL 列别名 / 通配返回列都能命中）；未配置或
        数据源为空 → 空集。解析结果累计到本次运行的 masked_columns，输出节点
        统一打码——计算链（join 键 / transform）始终使用原始值。
        """
        if self.mask_provider is None or ds_id is None:
            return set()
        patterns = self.mask_provider(ds_id) or []
        if not patterns:
            return set()
        return {
            col.name
            for col in frame.schema
            if any(fnmatch.fnmatchcase(col.name, p) for p in patterns)
        }

    def _run_sql_source(
        self,
        node_id: str,
        cfg: SqlSourceConfig,
        params: dict[str, Any],
        result: RunResult,
    ) -> DataFrame:
        """SQL 数据源执行（E3：cache_ttl > 0 时走进程内 LRU 结果缓存）。

        命中时返回缓存帧深拷贝（防下游 mutate 污染缓存），并在 run 结果中标记
        node_cached[node_id] = True（试运行「缓存命中」徽标数据源）。
        W8：mock 模式（mock_rows > 0）不连库，标记 node_mocked（试运行「示例数据」徽标）。
        """
        # Run32-B：渲染回显 sink —— 只在 execute_sql_source 真正渲染成功后触发
        # （mock 提前返回不会走到）；缓存命中时渲染早已成功过（键含 cfg+params），
        # 此处直接重算一次字面量版 SQL 记录，保证回显不依赖「本次是否真执行」。
        def _record_sql(rendered: str) -> None:
            result.node_sqls[node_id] = rendered

        if cfg.mock_rows > 0:
            result.node_mocked[node_id] = True
        if cfg.cache_ttl > 0:
            # 读缓存与真正执行 SQL 时的可见范围一致。
            if cfg.mock_rows == 0 and self.source_scope is not None:
                self.source_scope.require_source(cfg.datasource_id)
            key = cache_key(result.flow_id, node_id, cfg.model_dump(), params)
            hit = self.cache.get(key)
            if hit is not None:
                result.node_cached[node_id] = True
                if cfg.mock_rows == 0:
                    _record_sql(render_sql_final(cfg.sql, cfg.params, params))
                return hit
            out = execute_sql_source(
                cfg, params, _as_provider(self.connection_provider), result.flow_id, node_id,
                cancel_check=self.cancel_check, sql_sink=_record_sql,
            )
            self.cache.set(key, out, cfg.cache_ttl)
            return out
        return execute_sql_source(
            cfg, params, _as_provider(self.connection_provider), result.flow_id, node_id,
            cancel_check=self.cancel_check, sql_sink=_record_sql,
        )

    def _run_subflow(
        self,
        cfg: SubflowConfig,
        input_frame: DataFrame,
        params: dict[str, Any],
    ) -> DataFrame:
        """B5 子流程执行：按引用加载目标流程 → 注入入参帧 → 复用本引擎递归执行。

        - 目标不存在 / 已删除 / 无权访问 → RuntimeError（父流程节点标红报错）
        - 防环：run() 入口的执行栈检查保证任何引用环都在递归加深前被截断
        - 输出帧取子流程最终输出（输出节点投影后形状优先），作为本节点输出透传
        - 子流程内部节点输出/状态不并入父流程结果（node_outputs 按父节点 id 组织）
        """
        if self.flow_provider is None:
            raise RuntimeError("子流程节点需要 flow_provider（当前环境未注入）")
        # 固定版本的后续调用即便跟随草稿，也须在根流程的授权范围内执行。
        root_id = self._subflow_stack[0] if self._subflow_stack else 0
        pinned = self._inside_pin or bool(cfg.target_version)
        target = resolve_subflow(self.flow_provider, cfg, root_id if pinned else None)
        if target is None:
            version = f" 的版本 {cfg.target_version}" if cfg.target_version else ""
            raise RuntimeError(
                f"子流程引用的目标流程 #{cfg.target_flow_id}{version} 不存在、已删除或无权访问"
            )
        seed: dict[str, DataFrame] | None = None
        if input_frame.schema or input_frame.records:
            # 父流程有数据入边 → 注入子流程开始节点输出（无入边时子流程独立运行，
            # 其开始节点照常按参数解析）
            start_id = next((n.id for n in target.nodes if n.type == "start"), None)
            if start_id is not None:
                seed = {start_id: input_frame}
        previous = self._inside_pin
        self._inside_pin = pinned
        try:
            sub_result = self.run(target, params=params, seed_frames=seed)
        finally:
            self._inside_pin = previous
        if sub_result.cancelled:
            raise RunCancelled(sub_result.error or "运行已取消")
        if sub_result.error:
            raise RuntimeError(f"子流程执行失败: {sub_result.error}")
        out = sub_result.output
        if isinstance(out, DataFrame):
            return out
        if isinstance(out, dict) and isinstance(out.get("records"), list):
            # 输出节点产出 {records, count} 形状 → 转回数据帧
            return DataFrame.from_records(out["records"])
        if sub_result.node_outputs:
            # 无输出节点：取子流程最后一个成功执行节点的帧
            return list(sub_result.node_outputs.values())[-1]
        return DataFrame.empty()

    def _collect_inputs(
        self,
        flow: Flow,
        node: Node,
        frames: dict[str, DataFrame],
        routes: dict[str, DataFrame],
    ) -> list[DataFrame]:
        inputs: list[DataFrame] = []
        for e in incoming_edges(flow, node.id):
            src_node = flow.node_map().get(e.source)
            if src_node is not None and src_node.type == "note":
                # 便签节点没有输出：从便签连出的边视为不存在（不阻塞下游）
                continue
            if src_node is not None and src_node.type == "branch":
                # 分支下游：从路由槽取（可能 true/false 都汇入）
                slot = f"{node.id}:in"
                if slot in routes:
                    inputs.append(routes[slot])
                else:
                    inputs.append(DataFrame.empty())
            elif e.source in frames:
                inputs.append(frames[e.source])
            else:
                raise RuntimeError(f"节点 {node.id} 的上游 {e.source} 没有输出")
        return inputs


def _require_frame(frames: dict[str, DataFrame], node_id: str, role: str) -> DataFrame:
    if node_id not in frames:
        raise RuntimeError(
            f"{role}节点 {node_id} 尚未执行：请检查连接节点的左/右表配置，"
            "并确认它们与当前节点存在连线且位于上游"
        )
    return frames[node_id]


def _merge_inputs(inputs: list[DataFrame]) -> DataFrame:
    if not inputs:
        return DataFrame.empty()
    acc = inputs[0]
    for f in inputs[1:]:
        acc = acc.concat(f)
    return acc


def _concat_route(existing: DataFrame | None, new: DataFrame) -> DataFrame:
    if existing is None:
        return new
    return existing.concat(new)


def _as_provider(fn: ConnectionProvider | Callable[[int], Any]) -> ConnectionProvider:
    """类型收窄：运行时就是普通函数，cast 消除 Protocol 与 Callable 的联合类型告警。"""
    return cast(ConnectionProvider, fn)
