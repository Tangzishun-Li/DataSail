"""DSL 校验：拓扑排序、循环检测、入边合法性。"""
from __future__ import annotations

from collections import defaultdict, deque

from .dsl import Edge, Flow, Node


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


def validate(flow: Flow) -> list[Node]:
    """整体校验：节点 id 唯一 + 拓扑排序 + join 引用存在 + sql_source mock 配置合法。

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
        # W8：sql_source 示例数据（mock）配置早拦截——mock_rows 非负整数、
        # mock_columns 每项含 name 且 type 在 string/number/date/bool 内
        elif n.type == "sql_source":
            _validate_mock_config(n)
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
