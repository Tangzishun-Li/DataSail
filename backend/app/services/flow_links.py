"""仅按需在数据库内提取定义中的文件节点或子流程边，不加载整份历史 DSL。"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy import JSON, String, Text, and_, case, cast, func, literal, or_, select, true, union_all
from sqlalchemy.orm import Session

from ..models import Flow, FlowSchedule, FlowVersion, OrgMember, User

if TYPE_CHECKING:
    from .file_replacement import FileReference


def visible_flows(user: User):
    """草稿、保留版本、归档和回收站共用同一可见范围。另行标记换表权限和接口状态。"""
    state = case(
        (Flow.deleted_at.is_not(None), "deleted"),
        (Flow.archived.is_(True), "archived"),
        (Flow.open_disabled.is_(True), "disabled"),
        else_="active",
    )
    q = select(Flow.id, Flow.name, Flow.current_version, state.label("state")).select_from(Flow)
    editable = and_(Flow.deleted_at.is_(None), Flow.archived.is_(False))
    if not user.is_admin:
        q = q.outerjoin(
            OrgMember, and_(OrgMember.org_id == Flow.org_id, OrgMember.user_id == user.id),
        ).filter(or_(
            and_(Flow.org_id.is_(None), Flow.owner_id == user.id),
            OrgMember.id.is_not(None),
        ))
        editable = and_(editable, or_(
            Flow.org_id.is_(None), OrgMember.role.in_(("owner", "admin", "editor")),
        ))
    return q.add_columns(editable.label("editable")).cte("visible_flows")


def definition_nodes(db: Session, scope, *, only_subflows: bool = False, only_files: bool = False):
    """展开草稿及保留版本。scope=None 仅用于全局清理保护，不能用于生成用户可见信息。"""
    drafts = select(
        Flow.id.label("flow_id"), literal(0).label("version_id"),
        literal(None, String).label("version"), Flow.dsl.label("dsl"),
    ).select_from(Flow)
    versions = select(
        FlowVersion.flow_id, FlowVersion.id, FlowVersion.version, FlowVersion.dsl,
    ).select_from(FlowVersion)
    if scope is not None:
        drafts = drafts.join(scope, scope.c.id == Flow.id)
        versions = versions.join(scope, scope.c.id == FlowVersion.flow_id)
    dialect = db.get_bind().dialect.name
    if only_subflows or only_files:
        # 展开节点前跳过不含目标字段的定义。键名中任意 ASCII 字符也可能被 Unicode 转义，
        # 这类定义仍交给 JSON 提取器判断，不能因文本预筛漏掉需要保护的固定版本。
        locate = func.instr if dialect == "sqlite" else func.strpos
        keys = []
        if only_subflows:
            keys.append('"target_flow_id"')
        if only_files:
            keys.append('"file_id"')

        def may_reference(dsl):
            raw = cast(dsl, Text)
            return or_(locate(raw, "\\u00") > 0, *(locate(raw, key) > 0 for key in keys))

        drafts = drafts.where(may_reference(Flow.dsl))
        versions = versions.where(may_reference(FlowVersion.dsl))
    definitions = union_all(drafts, versions).subquery("definitions")
    if dialect == "sqlite":
        dsl = definitions.c.dsl
        nodes = func.json_each(dsl, "$.nodes").table_valued("key", "type", "value")
        # 无效的旧节点元素跳过，避免把普通字符串再次当成 JSON 解析。
        node = case((nodes.c.type == "object", nodes.c.value), else_="{}")
        position = nodes.c.key

        def extract(*path):
            return func.json_extract(node, "$." + ".".join(path))

        # SQLite 将 JSON true 提取为 1，不能让它指向流程 1。
        target = case(
            (func.json_type(node, "$.config.target_flow_id").in_(("integer", "real", "text")),
             extract("config", "target_flow_id")),
        )
        legacy_enabled = case(
            (func.json_type(node, "$.enabled").is_(None), 1), else_=extract("enabled"),
        )
    elif dialect == "postgresql":
        array = func.json_extract_path(definitions.c.dsl, "nodes")
        array = case((func.json_typeof(array) == "array", array), else_=func.json_build_array())
        nodes = func.json_array_elements(array).table_valued("value", with_ordinality="ordinality")
        node = nodes.c.value
        position = nodes.c.ordinality

        def extract(*path):
            return func.json_extract_path_text(node, *path)

        target = extract("config", "target_flow_id")
        # 旧 enabled 按原 JSON 值取真，避免把 false 布尔值和 "false" 字符串混为一谈。
        legacy_enabled = func.coalesce(
            func.json_extract_path(node, "enabled"), cast(literal("true"), JSON), type_=JSON,
        )
    else:
        raise HTTPException(status_code=503, detail="当前数据库暂时无法核对流程引用，操作已取消")

    def key(raw):
        # 兼容旧版的数字字符串，避免对未知内容进行不安全的整数转换。
        return func.ltrim(func.trim(cast(raw, String)), "+0")

    return select(
        definitions.c.flow_id, definitions.c.version_id, definitions.c.version,
        position.label("position"), cast(node, Text).label("node"),
        extract("type").label("kind"), key(extract("config", "file_id")).label("file_id"),
        key(target).label("target_id"), extract("config", "target_version").label("target_version"),
        extract("disabled").label("disabled"), legacy_enabled.label("enabled"),
    ).select_from(definitions.join(nodes, true())).subquery("definition_nodes")


def _target_number(target: str | None) -> int | None:
    if not target:
        return None
    target = target.removesuffix(".0")
    if not target.isascii() or not target.isdecimal() or len(target) > 19:
        return None
    return int(target)


def _pinned_nodes(n):
    return (
        n.kind == "subflow", n.target_id.is_not(None),
        n.target_version.is_not(None), n.target_version != "",
    )


def pinned_versions(db: Session, flow_id: int, versions: set[str]) -> set[str]:
    """保护跨账号、暂时禁用或回收站中仍可恢复的固定引用。只返回候选版本号。"""
    if not versions:
        return set()
    n = definition_nodes(db, None, only_subflows=True).c
    # 仅返回该流程被引用的版本，避免把过长的清理候选列表展开成 SQL 参数。
    q = select(n.target_version).where(
        *_pinned_nodes(n), n.target_id.in_((str(flow_id), f"{flow_id}.0")),
    ).distinct()
    return versions.intersection(db.scalars(q))


def external_pins(db: Session, flow_ids: set[int]) -> dict[int, set[str]]:
    """覆盖恢复时一次提取批次外的固定引用。仅返回批内目标及版本，不披露引用来源。"""
    if not flow_ids:
        return {}
    n = definition_nodes(db, None, only_subflows=True).c
    q = select(n.flow_id, n.target_id, n.target_version).where(*_pinned_nodes(n))
    if len(flow_ids) <= 250:
        keys = [key for fid in flow_ids for key in (str(fid), f"{fid}.0")]
        q = q.where(n.flow_id.not_in(flow_ids), n.target_id.in_(keys))
    pins: dict[int, set[str]] = {}
    for source, raw, version in db.execute(q.execution_options(yield_per=256)):
        target = _target_number(raw)
        if source not in flow_ids and target in flow_ids and isinstance(version, str):
            pins.setdefault(target, set()).add(version)
    return pins


def lock_deletion_flows(db: Session, flow_ids: set[int]) -> dict[int, Flow]:
    """在核对固定引用前与保存方的目标共享锁互斥，调用方按重读的归属再次鉴权。"""
    locked: dict[int, Flow] = {}
    ids = sorted(flow_ids)
    for start in range(0, len(ids), 500):
        query = db.query(Flow).filter(Flow.id.in_(ids[start:start + 500]))
        if db.get_bind().dialect.name == "sqlite":
            query.update({Flow.updated_at: Flow.updated_at}, synchronize_session=False)
        for flow in query.order_by(Flow.id).with_for_update().populate_existing():
            locked[flow.id] = flow
    return locked


def flow_delete_blockers(db: Session, user: User, candidates: set[int]) -> dict[int, str]:
    """保留被批次外固定引用的流程及它们的固定依赖。只有可见的引用方能具名。"""
    if not candidates:
        return {}
    nodes = definition_nodes(db, None, only_subflows=True)
    n = nodes.c
    scope = visible_flows(user)
    q = select(n.flow_id, n.target_id, n.target_version, n.version, scope.c.name).select_from(
        nodes.outerjoin(scope, scope.c.id == n.flow_id)
    ).where(*_pinned_nodes(n))
    if len(candidates) <= 250:
        q = q.where(n.target_id.in_([key for fid in candidates for key in (str(fid), f"{fid}.0")]))

    blocked: dict[int, list[str]] = {}
    children: dict[int, set[tuple[int, str]]] = defaultdict(set)

    def retain(target: int, label: str) -> None:
        labels = blocked.setdefault(target, [])
        if label and len(labels) < 3 and label not in labels:
            labels.append(label)

    for source, raw, version, definition, name in db.execute(q.execution_options(yield_per=256)):
        target = _target_number(raw)
        if target is None or target not in candidates or target == source or not isinstance(version, str):
            continue
        label = f"「{name}」{definition or '草稿'}（固定 {version}）" if name else ""
        if source in candidates:
            children[source].add((target, label))
        else:
            retain(target, label)

    # A 固定 B，B 固定 C。即使 B、C 同批删除，只要 A 留下，两者都必须跳过。
    queue = deque(blocked)
    while queue:
        for target, label in children.get(queue.popleft(), ()):
            if target not in blocked:
                queue.append(target)
            retain(target, label)
    return {
        target: (
            f"{'、'.join(labels)}仍在使用此流程。请先解除草稿引用或处理相关历史版本。"
            if labels else "仍有流程固定使用此流程的版本，请联系管理员解除引用后再彻底删除。"
        )
        for target, labels in blocked.items()
    }


# 用空串表示草稿。发布版本中未指定 target_version 的节点仍然读取目标的草稿。
_Definition = tuple[int, str]
_DISPLAY_LIMIT = 100
_PATH_LIMIT = 32


class _Flow(NamedTuple):
    name: str
    current_version: str | None
    state: str


@dataclass(frozen=True)
class FileImpact:
    data: dict[str, Any]
    revision: str


def _enabled(disabled: Any, enabled: Any) -> bool:
    # 显式 disabled 优先。旧版 enabled=false 也跳过，配置引用计数和清理保护仍保留。
    if disabled is not None:
        return str(disabled).lower() not in {"true", "1", "yes", "on", "t", "y"}
    return bool(enabled)


def _visible_parents(db: Session, scope, flows: dict[int, _Flow]):
    """仅提取可见父节点的引用边。反向遍历从可见的直接引用出发，不会越过不可见中间层。"""
    nodes = definition_nodes(db, scope, only_subflows=True)
    n, f = nodes.c, scope.c
    q = select(
        f.id, f.name, f.current_version, f.state, n.version, n.target_id, n.target_version,
        n.disabled, n.enabled,
    ).select_from(nodes.join(scope, f.id == n.flow_id)).where(
        n.kind == "subflow", n.target_id.is_not(None),
    ).order_by(f.id, n.version_id.desc(), n.position)
    parents: dict[_Definition, dict[_Definition, None]] = defaultdict(dict)
    for fid, name, current, state, ver, target, fixed, disabled, enabled in db.execute(q.execution_options(yield_per=256)):
        if not _enabled(disabled, enabled) or (fixed is not None and not isinstance(fixed, str)):
            continue
        target = _target_number(target)
        if target is None:
            continue
        flows[fid] = _Flow(name, current, state)
        parents[(target, fixed or "")][(fid, ver or "")] = None
    return parents


def visible_schedules(db: Session, user: User, scope, ids: set[int]):
    """独立核对调度及其所属流程的可见性。避免读取参数、运行结果或大批量 IN 参数。"""
    if not ids:
        return
    s = FlowSchedule
    q = select(s.id, s.name, s.flow_id, s.version, s.enabled, s.downstream_flow_id).select_from(s).join(
        scope, scope.c.id == s.flow_id,
    )
    if not user.is_admin:
        memberships = select(OrgMember.org_id).where(OrgMember.user_id == user.id)
        q = q.where(or_(
            and_(s.org_id.is_(None), s.owner_id == user.id),
            s.org_id.in_(memberships),
        ))
    if len(ids) <= 400:
        q = q.where(or_(s.flow_id.in_(ids), s.downstream_flow_id.in_(ids)))
    for row in db.execute(q.order_by(s.id).execution_options(yield_per=256)):
        if row.flow_id in ids or row.downstream_flow_id in ids:
            yield row


def file_impact(db: Session, user: User, refs: list[FileReference]) -> FileImpact:
    """按定义反查一条最短路径。仅限制返回体大小，确认摘要仍包含超出展示上限的关联。"""
    data: dict[str, Any] = {"parents": [], "endpoints": [], "schedules": [], "truncated": False}
    digest = hashlib.sha256()

    def include(*fields):
        digest.update(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode())
        digest.update(b"\0")

    def append(group: str, row: dict) -> None:
        if len(data[group]) < _DISPLAY_LIMIT:
            data[group].append(row)
        else:
            data["truncated"] = True

    flows: dict[int, _Flow] = {}
    via: dict[_Definition, _Definition | None] = {}
    for ref in refs:
        flows[ref.id] = _Flow(ref.name, ref.published_version, ref.state)
        for version, nodes in [("", ref.draft), *ref.published.items()]:
            if any(_enabled(n.get("disabled"), n.get("enabled", True)) for n in nodes):
                via[(ref.id, version)] = None
    if not via:
        return FileImpact(data, digest.hexdigest())

    def step(key: _Definition) -> dict:
        fid, version = key
        return {"flow_id": fid, "name": flows[fid].name, "version": version or None}

    scope = visible_flows(user)
    parents = _visible_parents(db, scope, flows)
    queue = deque(via)
    published: set[int] = set()
    while queue:
        child = queue.popleft()
        fid, version = child
        info = flows[fid]
        include(child, info.name, info.state, info.current_version)
        if via[child] is not None and len(data["parents"]) >= _DISPLAY_LIMIT:
            data["truncated"] = True
        elif via[child] is not None:
            path = []
            cursor: _Definition | None = child
            while cursor is not None and len(path) < _PATH_LIMIT:
                path.append(step(cursor))
                cursor = via[cursor]
            if cursor is not None:
                data["truncated"] = True  # 不展示缺失源头的半条路径。
            else:
                append("parents", {
                    "path": path[::-1], "available": info.state not in ("archived", "deleted"),
                })
        if version:
            published.add(fid)
            append("endpoints", {**step(child), "state": info.state})
        if info.state == "deleted":
            continue  # 运行时子流程加载器跳过已删除的目标。
        for parent in parents.get(child, ()):
            include(child, parent)
            if parent not in via:
                via[parent] = child
                queue.append(parent)

    if published:
        for sid, name, fid, version, enabled, downstream in visible_schedules(db, user, scope, published):
            # 主任务固定版本；成功后触发的下游流程使用最新发布版本。
            targets = [(fid, version, "direct")]
            if downstream in published:
                targets.append((downstream, flows[downstream].current_version, "downstream"))
            for target, ver, source in targets:
                if not ver or (target, ver) not in via:
                    continue
                include(sid, name, enabled, fid, version, target, ver, source)
                append("schedules", {
                    "id": sid, "name": name, "enabled": enabled, "via": source,
                    "flow_id": target, "flow_name": flows[target].name, "version": ver,
                })
    return FileImpact(data, digest.hexdigest())
