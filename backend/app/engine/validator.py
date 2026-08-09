"""DSL 校验：拓扑排序、循环检测、入边合法性。"""
from __future__ import annotations

import re
from collections import defaultdict, deque

from pydantic import ValidationError

from .dsl import Edge, Flow, Node, SqlSourceConfig, WindowConfig

VALIDATE_RULE_TYPES = ("not_null", "type", "range", "enum", "regex")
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
    for n in flow.nodes:
        if n.type == "sql_source":
            # W8：mock 配置早拦截（dict 级友好文案）——必须先于 pydantic 解析，
            # 否则 literal_error 会抢在「类型非法/缺少字段名」之前抛出
            _validate_mock_config(n)
            validate_sql_source_node(n)
        elif n.type == "validate":
            _check_validate_node(n)
        elif n.type == "window":
            validate_window_node(n, incoming_edges(flow, n.id))
    validate_groups(flow)
    return topological_order(flow)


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
