"""DSL 结构化 diff：任意两版（已发布版本或当前草稿）的节点 / 边 / 配置字段级对比。

C4「版本对比与回滚」的纯函数核心：
- 节点级：新增（added）/ 删除（removed）/ 修改（modified，含字段级 changes）
- 边级：新增 / 删除 / 修改（source/target/condition 变化）
- 约定：画布坐标 position 与顶层 field_notes（字段字典）不参与比较——它们不是流程逻辑
- 方向：from_dsl → to_dsl（to 中新增 = added，from 中消失 = removed）

无 IO、无副作用，结果 JSON 可序列化，便于前端按 新增绿 / 删除红 / 修改黄 渲染。
"""
from __future__ import annotations

from typing import Any

_MISSING = object()  # 字段不存在标记（区别于值为 None）


def node_enabled(node: dict) -> bool:
    """跟随 Node 的旧 enabled 兼容逻辑。发布影响和版本对比使用相同状态。"""
    if "disabled" not in node:
        return bool(node.get("enabled", True))
    return str(node["disabled"]).lower() not in {"true", "1", "on", "yes", "t", "y"}


def output_names(node: dict) -> list[str] | None:
    """按最终列名和次序比较。透传全部字段或无法静态判断时不猜测列名。"""
    config = node.get("config")
    fields = config.get("fields") if isinstance(config, dict) else None
    if not fields or not isinstance(fields, list):
        return None
    names = {}
    for field in fields:
        if not isinstance(field, dict):
            return None
        name = field.get("as", field.get("as_")) or field.get("field")
        if not isinstance(name, str) or not name:
            return None
        names[name] = None
    return list(names)


def diff_dsl(from_dsl: dict, to_dsl: dict) -> dict:
    """对比两个 DSL。

    返回结构：
    {
      "summary": {nodes_added, nodes_removed, nodes_modified,
                  edges_added, edges_removed, edges_modified},
      "nodes": {
        "added":    [{"id", "type", "label", "config"}],
        "removed":  [{"id", "type", "label", "config"}],
        "modified": [{"id", "type", "label", "changes": [{"field", "before", "after"}]}],
      },
      "edges": {
        "added":    [{"id", "source", "target", "condition"}],
        "removed":  [{"id", "source", "target", "condition"}],
        "modified": [{"id", "before": {...}, "after": {...}}],
      },
    }
    changes 中字段缺失时省略 before/after 键（表示该字段在对应版本不存在），
    新增字段只有 after，删除字段只有 before。
    """
    a_nodes = {n["id"]: n for n in from_dsl.get("nodes", [])}
    b_nodes = {n["id"]: n for n in to_dsl.get("nodes", [])}
    a_edges = {e["id"]: e for e in from_dsl.get("edges", [])}
    b_edges = {e["id"]: e for e in to_dsl.get("edges", [])}

    # 节点：按各自列表顺序展示，阅读顺序友好
    added = [_node_view(b_nodes[k]) for k in b_nodes if k not in a_nodes]
    removed = [_node_view(a_nodes[k]) for k in a_nodes if k not in b_nodes]
    modified: list[dict] = []
    for k, b in b_nodes.items():
        if k not in a_nodes:
            continue
        changes = _field_changes(_node_fields(a_nodes[k]), _node_fields(b))
        if changes:
            item = {
                "id": k, "type": b.get("type", ""),
                "label": b.get("label", ""), "changes": changes,
            }
            if a_nodes[k].get("type") == b.get("type") == "output":
                before, after = output_names(a_nodes[k]), output_names(b)
                if before != after:
                    item["output_columns"] = {"before": before, "after": after}
            modified.append(item)

    # 边
    e_added = [_edge_view(b_edges[k]) for k in b_edges if k not in a_edges]
    e_removed = [_edge_view(a_edges[k]) for k in a_edges if k not in b_edges]
    e_modified: list[dict] = []
    for k, b in b_edges.items():
        if k not in a_edges:
            continue
        a = a_edges[k]
        va, vb = _edge_view(a), _edge_view(b)
        if va != vb:
            e_modified.append({"id": k, "before": va, "after": vb})

    return {
        "summary": {
            "nodes_added": len(added),
            "nodes_removed": len(removed),
            "nodes_modified": len(modified),
            "edges_added": len(e_added),
            "edges_removed": len(e_removed),
            "edges_modified": len(e_modified),
        },
        "nodes": {"added": added, "removed": removed, "modified": modified},
        "edges": {"added": e_added, "removed": e_removed, "modified": e_modified},
    }


def _node_view(node: dict) -> dict:
    return {
        "id": node.get("id", ""),
        "type": node.get("type", ""),
        "label": node.get("label", ""),
        "config": node.get("config", {}),
    }


def _edge_view(edge: dict) -> dict:
    view = {
        "id": edge.get("id", ""),
        "source": edge.get("source", ""),
        "target": edge.get("target", ""),
    }
    if edge.get("condition") is not None:
        view["condition"] = edge["condition"]
    return view


def _node_fields(node: dict) -> dict:
    """比较业务配置和实际启用状态，忽略画布位置。"""
    return {
        "type": node.get("type", ""),
        "label": node.get("label", ""),
        "enabled": node_enabled(node),
        "config": node.get("config", {}),
    }


def _field_changes(a: dict, b: dict) -> list[dict]:
    """展平为点路径后逐字段比较，如 config.rules[0].expr。"""
    flat_a = _flatten(a)
    flat_b = _flatten(b)
    changes: list[dict] = []
    for path in sorted(set(flat_a) | set(flat_b)):
        va, vb = flat_a.get(path, _MISSING), flat_b.get(path, _MISSING)
        if va == vb:
            continue
        entry: dict[str, Any] = {"field": path}
        if va is not _MISSING:
            entry["before"] = va
        if vb is not _MISSING:
            entry["after"] = vb
        changes.append(entry)
    return changes


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    """递归展平 dict / list 为「点路径 → 标量」，列表按下标 [i] 引用。"""
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else k
            out.update(_flatten(v, key))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = obj
    return out
