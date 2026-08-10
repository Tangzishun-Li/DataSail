"""执行引擎主入口：按拓扑序逐节点执行，节点间传递 DataFrame。"""
from __future__ import annotations

import time
from typing import Any, Callable, cast

from .cache import ResultCache, cache_key, result_cache
from .dsl import (
    BranchConfig, ConstantConfig, CsvSourceConfig, DataFrame, ExcelSourceConfig,
    Flow, HttpSourceConfig, JoinConfig, Node, OutputConfig, RunCancelled, RunResult,
    ScriptConfig, SqlSourceConfig, StartConfig, TransformConfig, UnionConfig,
    ChartConfig, ValidateConfig,

    WindowConfig,
)
from .nodes import (
    ConnectionProvider, FileProvider, execute_branch, execute_constant,
    execute_csv_source, execute_excel_source, execute_http_source, execute_join,
    execute_chart, execute_output, execute_script, execute_sql_source, execute_start,
    execute_transform, execute_union, execute_validate, execute_window,
)
from .validator import incoming_edges, outgoing_edges, validate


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
    ):
        self.connection_provider = connection_provider
        self.file_provider = file_provider
        # E3：进程内共享结果缓存（默认模块单例；测试可注入带假时钟的实例）
        self.cache = cache if cache is not None else result_cache
        # L2 协作式取消：返回 True 时引擎在检查点中止执行（抛 RunCancelled）。
        # 检查点 = 每节点执行前 + SQL 数据源分批读取循环内（每 500 行）。
        self.cancel_check = cancel_check

    # ---------- 主入口 ----------

    def run(self, flow: Flow, params: dict[str, Any] | None = None) -> RunResult:
        params = params or {}
        t0 = time.perf_counter()
        result = RunResult(flow_id=flow.id)
        try:
            ordered = validate(flow)
            frames: dict[str, DataFrame] = {}
            # 分支路由槽：<target_id>:in -> DataFrame（同目标多分支边自动 concat）
            routes: dict[str, DataFrame] = {}
            # 参数上下文：开始节点输出（含默认值/类型转换），供表达式求值引用
            param_ctx: dict[str, Any] = {}
            final_output: Any = None

            for node in ordered:
                # L2 协作式取消：每节点执行前检查一次（含便签节点前）
                if self.cancel_check is not None and self.cancel_check():
                    raise RunCancelled("运行已取消")
                # 便签节点（Run 13）：纯注释，跳过执行（不产生数据帧）
                if node.type == "note":
                    result.node_status[node.id] = "ok"
                    result.node_durations[node.id] = 0
                    continue
                node_t0 = time.perf_counter()
                try:
                    inputs = self._collect_inputs(flow, node, frames, routes)
                    if node.type == "start":
                        out = execute_start(StartConfig(**node.config), params)
                        param_ctx = out.records[0] if out.records else {}
                    elif node.type == "sql_source":
                        # 参数以「开始」节点解析结果为准（含默认值与类型转换）
                        effective_params = param_ctx if param_ctx else params
                        out = self._run_sql_source(
                            node.id, SqlSourceConfig(**node.config), effective_params, result
                        )
                    elif node.type == "http_source":
                        effective_params = param_ctx if param_ctx else params
                        out = execute_http_source(HttpSourceConfig(**node.config), effective_params)
                    elif node.type == "csv_source":
                        out = execute_csv_source(CsvSourceConfig(**node.config))
                    elif node.type == "excel_source":
                        if self.file_provider is None:
                            raise RuntimeError("文件数据源节点需要 file_provider（当前环境未注入）")
                        out = execute_excel_source(
                            ExcelSourceConfig(**node.config), cast(FileProvider, self.file_provider)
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
                    elif node.type == "output":
                        merged = _merge_inputs(inputs)
                        out = merged
                        # Run 13：多输出端点——每个输出节点都收集最终结果
                        result.outputs[node.id] = execute_output(OutputConfig(**node.config), merged)
                        final_output = result.outputs[node.id]
                    elif node.type == "chart":
                        # 图表节点（输出类）：引擎侧聚合，最终输出含 chart 配置 JSON；
                        # 节点自身输出帧 = 聚合后的数据帧（供 debug 面板/节点下方渲染）
                        merged = _merge_inputs(inputs)
                        final_output = execute_chart(ChartConfig(**node.config), merged)
                        result.outputs[node.id] = final_output
                        out = DataFrame.from_records(final_output["records"])
                    else:
                        raise ValueError(f"未知节点类型: {node.type}")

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
                    result.node_status[node.id] = "ok"
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, RunCancelled):
                        # L2：节点执行中被取消（SQL 分批读取检查点命中）——节点标记 cancelled
                        result.node_status[node.id] = "cancelled"
                        result.node_errors[node.id] = str(exc)
                        raise
                    result.node_status[node.id] = "error"
                    result.node_errors[node.id] = f"{type(exc).__name__}: {exc}"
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
                result.error = f"{type(exc).__name__}: {exc}"
            result.duration_ms = int((time.perf_counter() - t0) * 1000)
            return result

    def run_or_raise(self, flow: Flow, params: dict[str, Any] | None = None) -> RunResult:
        result = self.run(flow, params)
        if result.error:
            raise RuntimeError(result.error)
        return result

    # ---------- 内部 ----------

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
        if cfg.mock_rows > 0:
            result.node_mocked[node_id] = True
        if cfg.cache_ttl > 0:
            key = cache_key(result.flow_id, node_id, cfg.model_dump(), params)
            hit = self.cache.get(key)
            if hit is not None:
                result.node_cached[node_id] = True
                return hit
            out = execute_sql_source(
                cfg, params, _as_provider(self.connection_provider), result.flow_id, node_id,
                cancel_check=self.cancel_check,
            )
            self.cache.set(key, out, cfg.cache_ttl)
            return out
        return execute_sql_source(
            cfg, params, _as_provider(self.connection_provider), result.flow_id, node_id,
            cancel_check=self.cancel_check,
        )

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
