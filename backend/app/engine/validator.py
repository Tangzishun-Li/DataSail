"""DSL 校验：拓扑排序、循环检测、入边合法性。"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Callable

from pydantic import ValidationError

from .dsl import (
    Edge, Flow, JoinConfig, Node, NotifyConfig, SCRIPT_CODE_MAX_LEN, SqlSourceConfig,
    SubflowConfig, TransformConfig, WindowConfig,
)

VALIDATE_RULE_TYPES = ("not_null", "type", "range", "enum", "regex", "unique", "min_length", "max_length", "email", "phone", "url", "positive", "negative", "date", "ip_address", "credit_card")
VALIDATE_EXPECT_TYPES = ("integer", "float", "string", "boolean")


class DslValidationError(Exception):
    pass


def topological_order(flow: Flow) -> list[Node]:
    """Kahn 拓扑排序，返回按依赖序排列的节点列表。含环则抛错。"""
    nodes = flow.node_map()
    for e in flow.edges:
        if e.source not in nodes:
            raise DslValidationError(f"边 {e.id} 引用了不存在的源节点: {e.source}")
        if e.target not in nodes:
            raise DslValidationError(f"边 {e.id} 引用了不存在的目标节点: {e.target}")

    indegree: dict[str, int] = {nid: 0 for nid in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    for e in flow.edges:
        adj[e.source].append(e.target)
        indegree[e.target] += 1

    queue = deque(sorted([nid for nid, d in indegree.items() if d == 0]))
    order: list[str] = []
    while queue:
        nid = queue.popleft()
        order.append(nid)
        for t in sorted(adj[nid]):
            indegree[t] -= 1
            if indegree[t] == 0:
                queue.append(t)

    if len(order) != len(nodes):
        cyc = sorted(set(nodes) - set(order))
        raise DslValidationError(f"流程存在循环依赖，涉及节点: {cyc}")

    return [nodes[nid] for nid in order]


def incoming_edges(flow: Flow, node_id: str) -> list[Edge]:
    return [e for e in flow.edges if e.target == node_id]


def outgoing_edges(flow: Flow, node_id: str) -> list[Edge]:
    return [e for e in flow.edges if e.source == node_id]


def validate_groups(flow: Flow) -> None:
    """校验分组：group id 唯一；引用的节点必须存在于流程中。老流程无 groups 直接通过。"""
    ids = [g.id for g in flow.groups]
    if len(ids) != len(set(ids)):
        raise DslValidationError("分组 id 必须唯一")
    id_set = set(flow.node_map())
    for g in flow.groups:
        for ref in g.node_ids:
            if ref not in id_set:
                raise DslValidationError(
                    f"分组「{g.label or g.id}」引用了不存在的节点: {ref}"
                )


def validate_sql_source_node(node: Node) -> None:
    """保存路径早拦截：sql_source 配置形状必须合法（timeout/max_rows 为数字且 ≥0）。

    pydantic 的 ge=0 会拒绝负值（如 timeout=-1），抛 ValidationError → 上层转 422。
    """
    try:
        SqlSourceConfig(**node.config)
    except Exception as exc:  # noqa: BLE001 — pydantic ValidationError
        raise DslValidationError(f"节点「{node.label or node.id}」配置无效: {exc}") from exc


def validate_transform_node(node: Node) -> None:
    """保存路径早拦截：transform 配置形状必须合法（含 sample 的 n/pct/seed 校验）。

    与运行期 TransformConfig(**config) 解析同口径——非法配置保存/发布/试运行即 422
    （带 detail），而不是拖到运行时才失败。pydantic 拒绝负值/超界 → 上层转 422。
    """
    try:
        TransformConfig(**node.config)
    except Exception as exc:  # noqa: BLE001 — pydantic ValidationError
        raise DslValidationError(f"节点「{node.label or node.id}」配置无效: {exc}") from exc


def validate_join_node(node: Node) -> None:
    """保存路径早拦截：join 配置形状必须合法（Run60-C：join_type 白名单 + max_rows ≥ 0）。

    与运行期 JoinConfig(**config) 解析同口径——非法 join_type（如 "outer"）或
    负 max_rows 保存/发布/试运行即 422（带 detail），而不是拖到运行时才失败。
    """
    try:
        JoinConfig(**node.config)
    except Exception as exc:  # noqa: BLE001 — pydantic ValidationError
        raise DslValidationError(f"连接节点「{node.label or node.id}」配置无效: {exc}") from exc


def validate(flow: Flow) -> list[Node]:
    """整体校验：节点 id 唯一 + 拓扑排序 + join 引用存在 + sql_source 配置/mock 合法 + 分组引用存在。

    注意：不校验「至少一个节点」——空 DSL 允许保存（新建流程/清空画布后保存），
    该约束推迟到发布 / 试运行阶段强制（见 routers/flows.py）。
    """
    ids = [n.id for n in flow.nodes]
    if len(ids) != len(set(ids)):
        raise DslValidationError("节点 id 必须唯一")
    # join 节点：左/右表引用必须是流程内存在的节点 id
    id_set = set(ids)
    for n in flow.nodes:
        if n.type == "join":
            for key, role in (("left_node", "左表"), ("right_node", "右表")):
                ref = n.config.get(key)
                if ref not in id_set:
                    raise DslValidationError(
                        f"连接节点「{n.label or n.id}」的{role}引用 {ref!r} 不存在"
                    )
    # Run32-C：逐节点必填/形状校验（禁用节点跳过——disabled=True 不阻塞保存/发布）
    _node_checks(flow)
    validate_groups(flow)
    return topological_order(flow)


def _node_checks(flow: Flow) -> None:
    """逐节点必填/形状校验（Run32-C：禁用节点跳过——disabled=True 不阻塞保存/发布）。"""

    for n in flow.nodes:
        if n.disabled:
            continue
        if n.type == "sql_source":
            # W8：mock 配置早拦截（dict 级友好文案）——必须先于 pydantic 解析，
            # 否则 literal_error 会抢在「类型非法/缺少字段名」之前抛出
            _validate_mock_config(n)
            validate_sql_source_node(n)
        elif n.type == "validate":
            _check_validate_node(n)
        elif n.type == "window":
            validate_window_node(n, incoming_edges(flow, n.id))
        elif n.type == "transform":
            # Run57-C：transform 配置形状早拦截（含 sample 的 n/pct/seed 校验），
            # 与运行期 TransformConfig(**config) 同口径，非法保存/发布即 422
            validate_transform_node(n)
        elif n.type == "join":
            # Run60-C：join 配置形状早拦截（join_type 白名单 + max_rows ≥ 0），
            # 与运行期 JoinConfig(**config) 同口径，非法保存/发布即 422
            validate_join_node(n)
        elif n.type == "notify":
            validate_notify_node(n)
        elif n.type == "script":
            _check_script_node(n)


MOCK_TYPES = {"string", "number", "date", "bool"}


def _validate_mock_config(node: Node) -> None:
    """校验 sql_source 节点的示例数据（mock）配置，非法抛 DslValidationError。"""
    cfg = node.config or {}
    rows = cfg.get("mock_rows", 0)
    if rows not in (0, None) and (not isinstance(rows, int) or rows < 0):
        raise DslValidationError(
            f"SQL 节点「{node.label or node.id}」的 mock_rows 需要是非负整数，收到: {rows!r}"
        )
    columns = cfg.get("mock_columns") or []
    if not isinstance(columns, list):
        raise DslValidationError(
            f"SQL 节点「{node.label or node.id}」的 mock_columns 需要是数组"
        )
    for i, col in enumerate(columns):
        if not isinstance(col, dict) or not col.get("name"):
            raise DslValidationError(
                f"SQL 节点「{node.label or node.id}」的 mock_columns 第 {i + 1} 项缺少字段名 name"
            )
        if col.get("type", "string") not in MOCK_TYPES:
            raise DslValidationError(
                f"SQL 节点「{node.label or node.id}」的字段 {col['name']!r} 类型非法: "
                f"{col.get('type')!r}（仅支持 {sorted(MOCK_TYPES)}）"
            )


def _check_validate_node(n: Node) -> None:
    """数据校验节点：规则配置合法性（非法配置由上层转 422 友好信息）。

    - mode 必须是 report / rows
    - 每条规则：field 必填、type 合法
    - enum 规则需要非空数组 params.values
    - range 规则需要 params.min / params.max 至少其一
    - regex 规则需要可编译的 params.pattern
    - type 规则需要合法的 params.expect
    """
    label = n.label or n.id
    cfg = n.config or {}
    mode = cfg.get("mode", "report")
    if mode not in ("report", "rows"):
        raise DslValidationError(
            f"数据校验节点「{label}」的模式 {mode!r} 非法（仅支持 report / rows）"
        )
    rules = cfg.get("rules", [])
    if not isinstance(rules, list):
        raise DslValidationError(f"数据校验节点「{label}」的 rules 必须是数组")
    for i, rule in enumerate(rules):
        rlabel = f"数据校验节点「{label}」第 {i + 1} 条规则"
        if not isinstance(rule, dict):
            raise DslValidationError(f"{rlabel}不是对象")
        field = rule.get("field")
        if not isinstance(field, str) or not field.strip():
            raise DslValidationError(f"{rlabel}缺少 field（字段名必填）")
        rtype = rule.get("type")
        if rtype not in VALIDATE_RULE_TYPES:
            raise DslValidationError(
                f"{rlabel}的规则类型 {rtype!r} 非法（仅支持 "
                f"{'/'.join(VALIDATE_RULE_TYPES)}）"
            )
        params = rule.get("params") or {}
        if not isinstance(params, dict):
            raise DslValidationError(f"{rlabel}的 params 必须是对象")
        if rtype == "enum":
            values = params.get("values")
            if not isinstance(values, list) or not values:
                raise DslValidationError(f"{rlabel}（enum）需要非空数组 params.values")
        elif rtype == "range":
            if params.get("min") is None and params.get("max") is None:
                raise DslValidationError(
                    f"{rlabel}（range）需要 params.min 或 params.max 至少其一"
                )
        elif rtype == "regex":
            pattern = params.get("pattern", "")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise DslValidationError(
                    f"{rlabel}（regex）的正则不合法: {pattern!r}（{exc}）"
                ) from exc
        elif rtype == "type":
            expect = params.get("expect")
            if expect not in VALIDATE_EXPECT_TYPES:
                raise DslValidationError(
                    f"{rlabel}（type）的 params.expect 非法: {expect!r}"
                    f"（仅支持 {'/'.join(VALIDATE_EXPECT_TYPES)}）"
                )


def validate_window_node(n: Node, edges: list[Edge]) -> None:
    """窗口函数节点（Run 16 E2）：配置形状 + 单输入端口。

    上游 schema 的字段存在性在运行期校验（SQL 源 schema 动态，保存时不可知），
    这里只拦截结构性问题：function/alias 必填、offset ≥ 1、端口数 ≤ 1。
    非法配置抛 DslValidationError，由路由层转 422。
    """
    if len(edges) > 1:
        raise DslValidationError(
            f"窗口函数节点「{n.label or n.id}」只支持 1 个输入端口（当前 {len(edges)} 条入边）"
        )
    try:
        WindowConfig(**n.config)
    except ValidationError as exc:
        raise DslValidationError(f"窗口函数节点「{n.label or n.id}」配置非法: {exc}") from exc
    except ValueError as exc:
        raise DslValidationError(f"窗口函数节点「{n.label or n.id}」配置非法: {exc}") from exc


def validate_notify_node(n: Node) -> None:
    """消息推送节点（B4）：channel 合法 + max_messages 范围。

    url / template 允许为空保存（与 http_source 的 url 行为一致，运行期空配置
    由 execute_notify 跳过推送并 warning 说明）；这里只拦截结构性非法配置，
    由上层转 422 友好信息。
    """
    try:
        NotifyConfig(**n.config)
    except ValidationError as exc:
        raise DslValidationError(f"消息推送节点「{n.label or n.id}」配置非法: {exc}") from exc
    except ValueError as exc:
        raise DslValidationError(f"消息推送节点「{n.label or n.id}」配置非法: {exc}") from exc


def _check_script_node(n: Node) -> None:
    """脚本节点（Run40-A）：code 必填（非空字符串）且长度 ≤ 20KB。

    兼容存量：expressions 非空（旧版逐条表达式）视为合法，不强制 code。
    code 与 expressions 同时存在时运行期以 code 优先。
    """
    label = n.label or n.id
    cfg = n.config or {}
    code = cfg.get("code")
    expressions = cfg.get("expressions")
    if code is not None and not isinstance(code, str):
        raise DslValidationError(f"脚本节点「{label}」的 code 必须是字符串")
    if isinstance(code, str) and len(code) > SCRIPT_CODE_MAX_LEN:
        raise DslValidationError(
            f"脚本节点「{label}」的代码超过长度上限（{SCRIPT_CODE_MAX_LEN} 字符）"
        )
    if not expressions and not (isinstance(code, str) and code.strip()):
        raise DslValidationError(f"脚本节点「{label}」需要填写 Python 代码（code）")


# ---------- B5 子流程节点 ----------

FlowResolver = Callable[..., "Flow | None"]


@dataclass(frozen=True)
class ScopedFlowResolver:
    """宿主按目标、版本和根流程主体解析。执行器不接触账户或数据库。"""

    lookup: Callable[[int, str | None, int | None], Flow | None]

    def __call__(self, flow_id: int, version: str | None = None) -> Flow | None:
        return self.lookup(flow_id, version or None, None)


def resolve_subflow(
    resolver: FlowResolver, cfg: SubflowConfig, scope_id: int | None = None,
) -> Flow | None:
    """老的内存解析器只接收流程编号。指定版本后，绝不重试草稿。"""
    if isinstance(resolver, ScopedFlowResolver):
        return resolver.lookup(cfg.target_flow_id, cfg.target_version or None, scope_id)
    if cfg.target_version:
        return resolver(cfg.target_flow_id, cfg.target_version)
    return resolver(cfg.target_flow_id)


def _subflow_config(n: Node) -> SubflowConfig:
    try:
        return SubflowConfig(**n.config)
    except ValidationError as exc:
        raise DslValidationError(f"子流程节点「{n.label or n.id}」配置非法: {exc}") from exc


def _missing_subflow(n: Node, cfg: SubflowConfig) -> DslValidationError:
    version = f" 的版本 {cfg.target_version}" if cfg.target_version else ""
    return DslValidationError(
        f"子流程节点「{n.label or n.id}」引用的目标流程 #{cfg.target_flow_id}{version} 不存在或无权访问"
    )


def validate_subflow_node(n: Node, resolve_flow: FlowResolver | None = None) -> None:
    """子流程节点：config.target_flow_id 必填且为整数；提供 resolver 时校验目标存在。

    存在性检查依赖调用方传入 resolve_flow（有 DB 访问权的层负责构造）：
    目标不存在 / 已软删除 / 无权访问一律视为「不存在」（与全站 404 不泄露一致）。
    resolver 为空时只做配置形状校验（引擎运行期再兜底报错）。
    """
    cfg = _subflow_config(n)
    if resolve_flow is not None and resolve_subflow(resolve_flow, cfg) is None:
        raise _missing_subflow(n, cfg)


def check_subflow_cycles(flow: Flow, resolve_flow: FlowResolver) -> None:
    """按实际版本展开依赖，沿同一路径不能重复调用同一流程的任何版本。"""
    loaded: dict[tuple[int, str | None, bool], Flow | None] = {}
    done: dict[tuple[int, str | None, bool], set[int]] = {}
    stack: list[int] = []

    def dfs(current: Flow, version: str | None, pinned: bool) -> set[int]:
        if current.id is None:
            return set()
        if current.id in stack:
            chain = " → ".join(str(x) for x in [*stack, current.id])
            raise DslValidationError(f"子流程引用存在循环: 流程 #{chain}")
        # 例如先访问 C → B(v1)，再访问 B(草稿) → C，不能跳过第二次 C 的下游。
        key = (current.id, version, pinned)
        if key in done and done[key].isdisjoint(stack):
            return done[key]
        stack.append(current.id)
        reached = {current.id}
        for n in current.nodes:
            if n.type != "subflow":
                continue
            cfg = _subflow_config(n)
            fixed = pinned or bool(cfg.target_version)
            ref = (cfg.target_flow_id, cfg.target_version or None, fixed)
            if ref not in loaded:
                loaded[ref] = resolve_subflow(resolve_flow, cfg, flow.id if fixed else None)
            sub = loaded[ref]
            if sub is None:
                # 原有间接草稿引用可能已失效。固定版本路径须在保存时完整核对。
                if len(stack) == 1 or fixed:
                    raise _missing_subflow(n, cfg)
                continue
            reached.update(dfs(sub, cfg.target_version or None, fixed))
        stack.pop()
        done[key] = reached
        return reached

    if flow.id is not None:
        dfs(flow, None, False)
