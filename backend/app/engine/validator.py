"""DSL 校验：拓扑排序、循环检测、入边合法性。"""
from __future__ import annotations

from collections import defaultdict, deque

from .dsl import Edge, Flow, Node, SqlSourceConfig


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


def validate_sql_source_node(node: Node) -> None:
    """保存路径早拦截：sql_source 配置形状必须合法（timeout/max_rows 为数字且 ≥0）。

    pydantic 的 ge=0 会拒绝负值（如 timeout=-1），抛 ValidationError → 上层转 422。
    """
    try:
        SqlSourceConfig(**node.config)
    except Exception as exc:  # noqa: BLE001 — pydantic ValidationError
        raise DslValidationError(f"节点「{node.label or node.id}」配置无效: {exc}") from exc


def validate(flow: Flow) -> list[Node]:
    """整体校验：节点 id 唯一 + 拓扑排序 + join 引用存在 + sql_source 配置合法。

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
        elif n.type == "sql_source":
            validate_sql_source_node(n)
    return topological_order(flow)
