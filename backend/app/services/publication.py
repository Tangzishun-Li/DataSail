"""发布和回滚共用的影响预览。提交时在同一事务中重新规划，由调用方核对并执行。"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from ..engine.diff import node_enabled, output_names
from ..models import Flow, FlowRun, FlowSchedule, FlowShare, FlowVersion, FlowWebhook, User, WebhookDelivery
from ..settings_store import get_flow_version_keep_count
from ..share import now_utc
from .flow_links import pinned_versions, visible_flows, visible_schedules
from .run_queries import run_window, visible_runs


def recent_open_calls(
    db: Session, flow: Flow, user: User, days: int, versions: list[str] | None = None,
) -> list[dict] | None:
    """按保留中的版本汇总开放接口调用。无权限和没有记录分别返回 None 与空列表。"""
    if not (user.is_admin or flow.owner_id == user.id):
        return None
    if versions == []:
        return []
    query = visible_runs(db, user).join(FlowVersion, and_(
        FlowVersion.flow_id == FlowRun.flow_id, FlowVersion.version == FlowRun.version,
    )).filter(FlowRun.flow_id == flow.id, FlowRun.source == "open")
    if versions is not None and len(versions) <= 400:
        query = query.filter(FlowRun.version.in_(versions))
    _, _, query = run_window(query, days)
    # 在库内聚合，只取元数据。最后一次以时间为准，同一时刻按运行编号取最新的一条。
    calls = query.with_entities(
        FlowRun.version.label("version"),
        func.count().label("total"),
        func.sum(case((FlowRun.status == "ok", 1), else_=0)).label("successful"),
        func.max(FlowRun.created_at).label("last_at"),
    ).group_by(FlowRun.version).subquery()
    c = calls.c
    latest = (
        select(c.version, c.total, c.successful, c.last_at, func.max(FlowRun.id).label("last_id"))
        .select_from(calls).join(FlowRun, and_(
            FlowRun.flow_id == flow.id, FlowRun.source == "open",
            FlowRun.version == c.version, FlowRun.created_at == c.last_at,
        ))
        .group_by(c.version, c.total, c.successful, c.last_at)
    ).subquery()
    last = latest.c
    rows = db.execute(
        select(latest, FlowRun.status, FlowRun.duration_ms, FlowRun.row_count)
        .join_from(latest, FlowRun, FlowRun.id == last.last_id)
        .order_by(last.last_at.desc(), last.version)
    )
    wanted = set(versions) if versions is not None else None
    return [
        {"version": row.version, "total": row.total, "successful": row.successful,
         "last_at": row.last_at.isoformat(), "last_id": row.last_id,
         "status": row.status, "duration_ms": row.duration_ms, "row_count": row.row_count}
        for row in rows if wanted is None or row.version in wanted
    ]


def _version_key(version: str) -> tuple[int, ...]:
    # 备份按字符串顺序导出，恢复后的 id 顺序可能是 v1、v10、v2。
    if len(version) <= 16 and re.fullmatch(r"v[0-9]+(?:\.[0-9]+)*", version):
        return tuple(int(part) for part in version[1:].split("."))
    return (0,)


def _items(dsl: dict, key: str) -> dict[str, dict]:
    return {
        item["id"]: item for item in dsl.get(key) or []
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def _label(node: dict) -> str:
    label = node.get("label")
    return label.strip() if isinstance(label, str) and label.strip() else node["id"]


def _node_signature(node: dict) -> tuple:
    # 不比较坐标、分组或画布样式。配置只参与比较，不进入返回值。
    return node.get("type"), node.get("label", ""), node_enabled(node), node.get("config") or {}


def _edge_changes(before: dict, after: dict) -> dict:
    old, new = _items(before, "edges"), _items(after, "edges")
    matched = old.keys() & new.keys()

    def signature(edge: dict) -> tuple:
        return edge.get("source"), edge.get("target"), edge.get("condition")

    def unmatched(dsl: dict) -> Counter:
        # 老备份可能没有边 id，或复制时重建了 id。按端点和条件逐一抵消，保留重复边数量。
        return Counter(
            signature(edge) for edge in dsl.get("edges") or []
            if isinstance(edge, dict) and edge.get("id") not in matched
        )

    removed, added = unmatched(before), unmatched(after)
    return {
        "edges_added": (added - removed).total(),
        "edges_removed": (removed - added).total(),
        "edges_modified": sum(signature(old[key]) != signature(new[key]) for key in matched),
    }


def _output_fields(nodes: dict[str, dict]) -> list[str] | None:
    """只比较可静态确定的输出列。多出口、图表和全量透传不推断增删。"""
    outputs = [n for n in nodes.values() if n.get("type") in ("output", "chart") and node_enabled(n)]
    if not outputs:
        return []
    if len(outputs) != 1 or outputs[0]["type"] != "output":
        return None
    return output_names(outputs[0])


def _changes(before: dict, after: dict) -> dict:
    old, new = _items(before, "nodes"), _items(after, "nodes")
    old_fields, new_fields = _output_fields(old), _output_fields(new)
    dynamic = old_fields is None or new_fields is None
    if dynamic:
        old_fields, new_fields = [], []
    previous_names, next_names = set(old_fields), set(new_fields)
    return {
        "added": [_label(n) for key, n in new.items() if key not in old],
        "removed": [_label(n) for key, n in old.items() if key not in new],
        "modified": [
            _label(n) for key, n in new.items()
            if key in old and _node_signature(n) != _node_signature(old[key])
        ],
        **_edge_changes(before, after),
        "outputs_added": [name for name in new_fields if name not in previous_names],
        "outputs_removed": [name for name in old_fields if name not in next_names],
        "outputs_dynamic": dynamic,
    }


def _subflows(dsl: dict) -> list[dict]:
    links = []
    for node in _items(dsl, "nodes").values():
        if node.get("type") != "subflow" or not node_enabled(node):
            continue
        config = node.get("config") or {}
        version = config.get("target_version")
        links.append({"node_id": node["id"], "label": _label(node), "target_version": version or None})
    return links


def _schedules(db: Session, flow_id: int, user: User) -> tuple[list[dict], list[dict]]:
    fixed, downstream = [], []
    for sid, name, origin, version, enabled, target in visible_schedules(db, user, visible_flows(user), {flow_id}):
        item = {"id": sid, "name": name, "enabled": enabled}
        if origin == flow_id:
            fixed.append({**item, "version": version})
        if target == flow_id:
            downstream.append(item)
    return fixed, downstream


def _lock_candidates(db: Session, flow_id: int, history: list[tuple[int, str]], candidates: set[str]) -> None:
    """调用方已锁住流程。按行号顺序锁待裁剪版本，与新建任务时的版本读锁互斥。"""
    if not candidates or db.get_bind().dialect.name == "sqlite":
        return
    selected = [row for row in history if row[1] in candidates]
    for start in range(0, len(selected), 400):
        batch = selected[start:start + 400]
        rows = db.execute(
            select(FlowVersion.id, FlowVersion.version)
            .where(FlowVersion.flow_id == flow_id, FlowVersion.id.in_([row_id for row_id, _ in batch]))
            .order_by(FlowVersion.id)
            .with_for_update()
        )
        if [(row.id, row.version) for row in rows] != batch:
            raise HTTPException(status_code=412, detail="历史版本已变化，请刷新发布预览后再确认")


def _retention(
    db: Session, flow_id: int, candidates: list[str], schedules: list[dict]
) -> tuple[list[str], list[dict]]:
    """保护范围独立于展示权限。未启用的任务、可恢复的引用以及失败投递仍依赖原版本。"""
    if not candidates:
        return [], []
    visible = {item["version"] for item in schedules}
    scheduled = set(db.scalars(
        select(FlowSchedule.version).where(FlowSchedule.flow_id == flow_id).distinct()
    ))
    retryable = set(db.scalars(
        select(FlowRun.version)
        .select_from(FlowWebhook)
        .join(WebhookDelivery, WebhookDelivery.webhook_id == FlowWebhook.id)
        .join(FlowRun, FlowRun.id == WebhookDelivery.run_id)
        .where(
            FlowWebhook.flow_id == flow_id, FlowRun.flow_id == flow_id,
            WebhookDelivery.status == "failed", WebhookDelivery.retried_at.is_(None),
        )
        .distinct()
    ))
    pinned = pinned_versions(db, flow_id, set(candidates))
    trim, protected = [], []
    for version in candidates:
        reasons = []
        if version in scheduled:
            reasons.append("定时任务" if version in visible else "其他固定引用")
        if version in retryable:
            reasons.append("待重试的 Webhook")
        if version in pinned:
            reasons.append("子流程固定引用")
        if reasons:
            protected.append({"version": version, "reasons": reasons})
        else:
            trim.append(version)
    return trim, protected


def build_publish_plan(
    db: Session,
    flow: Flow,
    user: User,
    target_dsl: dict,
    *,
    source_version: str | None = None,
    lock: bool = False,
) -> dict:
    """调用方先校验写权限、解析目标定义，提交时另需先锁 Flow 行。这里不写入或提交。"""
    query = (
        select(FlowVersion.id, FlowVersion.version)
        .where(FlowVersion.flow_id == flow.id)
        .order_by(FlowVersion.id)
    )
    history = [(row.id, row.version) for row in db.execute(query)]
    versions = sorted((version for _, version in history), key=_version_key, reverse=True)
    current = flow.current_version or None
    latest = max(_version_key(current or "")[0], _version_key(versions[0])[0] if versions else 0)
    next_version = f"v{latest + 1}"
    if len(next_version) > 16:
        raise HTTPException(status_code=409, detail="新版本号超出长度限制，无法发布")

    baseline = None
    if current:
        baseline = db.scalar(select(FlowVersion.dsl).where(
            FlowVersion.flow_id == flow.id, FlowVersion.version == current,
        ))
    keep = get_flow_version_keep_count(db)
    # 新版本占用一个位置。固定引用额外保留，不挤占最新版本的名额。
    candidates = versions[keep - 1:]
    if lock:
        _lock_candidates(db, flow.id, history, set(candidates))
    schedules, downstream = _schedules(db, flow.id, user)
    trim, protected = _retention(db, flow.id, candidates, schedules)
    share_active, webhook_enabled = db.execute(select(
        select(FlowShare.id).where(
            FlowShare.flow_id == flow.id,
            or_(FlowShare.expires_at.is_(None), FlowShare.expires_at >= now_utc().replace(tzinfo=None)),
        ).exists(),
        select(FlowWebhook.id).where(FlowWebhook.flow_id == flow.id, FlowWebhook.enabled.is_(True)).exists(),
    )).one()
    # 预览成功发布后的入口。首次发布也会让已有分享可运行，访问码和请求头校验仍由入口执行。
    runnable = not flow.archived and flow.deleted_at is None
    plan = {
        "current_version": current,
        "next_version": next_version,
        "source_version": source_version,
        "keep_count": keep,
        "trim_versions": trim,
        "protected_versions": protected,
        "changes": _changes(baseline or {}, target_dsl),
        "schedules": schedules,
        "downstream_schedules": downstream,
        "share_active": bool(share_active and runnable),
        "webhook_enabled": bool(webhook_enabled and runnable),
        "open_disabled": bool(flow.open_disabled),
        "archived": bool(flow.archived),
        "subflows": _subflows(target_dsl),
    }
    # 同名版本可能被备份恢复替换，绑定行标识及对比双方的完整定义。仅摘要对外可见。
    # 核对待清理地址中哪些近期仍有调用。次数和时间会频繁改变，不让一次普通调用反复打断发布。
    recent = recent_open_calls(db, flow, user, 30, trim) if trim else []
    called = sorted(item["version"] for item in recent) if recent is not None else None
    payload = [flow.id, history, baseline, target_dsl, plan, called]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    plan["plan_revision"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    plan["trim_calls"] = recent
    return plan
