"""流程管理：CRUD + 发布（版本化）+ debug run + 导出/导入 + 只读分享。
归属隔离：普通用户仅见自己的流程。"""
from __future__ import annotations

import copy as _copy
import hashlib
import json
import logging
import re
import secrets
import time as _time
import urllib.parse
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, load_only

from ..audit import client_ip, write_audit
from ..db import get_db
from ..engine.diff import diff_dsl
from ..engine.dsl import Flow as FlowModel, SubflowConfig
from ..models import (
    DataSource,
    Flow,
    FlowRun,
    FlowSchedule,
    FlowShare,
    FlowTestCase,
    FlowVersion,
    FlowWebhook,
    User,
    _now,
)
from ..run_snapshot import output_preview as build_output_preview
from ..run_snapshot import node_preview, request_params_snapshot
from ..runner import build_engine, build_flow_model, make_flow_resolver, record_run, row_count
from ..scheduler import DEFAULT_TZ
from ..services.change_log import diff_dicts, record_change, resource_org_id
from ..schemas import (
    BatchFlowDeleteRequest,
    BatchFlowTagsRequest,
    DebugRunRequest,
    DuplicateFlowRequest,
    FlowOut,
    FlowPatch,
    FlowSave,
    FlowUpdate,
    FlowTagDeleteRequest,
    FlowTagRenameRequest,
    PublishPreviewRequest,
    PublishRequest,
    RollbackRequest,
    SavedDraft,
    ShareCreate,
    SharePatch,
    StarPatch,
    _norm_tags,
)
from ..security import encrypt_secret, hash_password
from ..services.flow_links import _target_number, definition_nodes, flow_delete_blockers, lock_deletion_flows
from ..services.publication import build_publish_plan, recent_open_calls
from ..share import (
    SHARE_DEFAULT_DAYS,
    default_expiry,
    hash_access_code,
    hash_token,
    is_expired,
    make_share_token,
    now_utc,
    remap_datasource_refs,
    revoke_flow_share,
    sanitize_for_import,
    sanitize_for_share,
    validate_expires_days,
)
from .deps import (
    can_access,
    can_write,
    get_current_user,
    get_owned_or_404,
    org_ids_of,
    resolve_org_id as _resolve_org_id,
)

router = APIRouter(prefix="/api/flows", tags=["flows"])

logger = logging.getLogger(__name__)


def _dsl_to_flow(
    flow: Flow,
    dsl: dict,
    allow_empty: bool = False,
    db: Session | None = None,
    user: User | None = None,
    *,
    lock_pins: bool = False,
) -> FlowModel:
    if lock_pins and db is not None and user is not None:
        _lock_pinned_targets(db, user, dsl)
    try:
        return build_flow_model(
            flow.id,
            flow.name,
            dsl,
            allow_empty=allow_empty,
            flow_resolver=_make_flow_resolver(db, user) if (db is not None and user is not None) else None,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc


def _make_flow_resolver(db: Session, user: User):
    return make_flow_resolver(db, user)


def _pinned_refs(dsl: dict) -> set[tuple[int, str]]:
    targets: set[tuple[int, str]] = set()
    nodes = dsl.get("nodes") if isinstance(dsl, dict) else None
    if not isinstance(nodes, list):
        return targets
    for node in nodes:
        if not isinstance(node, dict) or node.get("type") != "subflow":
            continue
        try:
            cfg = SubflowConfig.model_validate(node.get("config"))
        except ValueError:
            continue  # 由后续 DSL 校验给出带节点名的错误
        if cfg.target_version:
            targets.add((cfg.target_flow_id, cfg.target_version))
    return targets


def _lock_pinned_targets(db: Session, user: User, dsl: dict) -> None:
    """持久化直接引用前先锁目标，再读快照校验，避免并发清理刚引用的版本。"""
    ids = sorted({target for target, _ in _pinned_refs(dsl)})
    for start in range(0, len(ids), 500):
        query = db.query(Flow).filter(Flow.id.in_(ids[start:start + 500]), Flow.deleted_at.is_(None))
        if not user.is_admin:
            query = query.filter(Flow.owner_id == user.id)
        if db.get_bind().dialect.name == "sqlite":
            query.update({Flow.updated_at: Flow.updated_at}, synchronize_session=False)
        else:
            query.with_entities(Flow.id).order_by(Flow.id).with_for_update(read=True).all()


def _require_nodes(dsl: dict, action: str) -> None:
    """「至少一个节点」约束推迟到这里强制：发布 / 试运行。"""
    if not (dsl or {}).get("nodes"):
        raise HTTPException(status_code=422, detail=f"流程至少需要一个节点才能{action}")


def _publish_version(
    db: Session,
    flow: Flow,
    user: User,
    request: Request,
    body: PublishRequest | None,
    *,
    source_version: str | None = None,
) -> str:
    """调用方已在当前事务锁住流程。按界面确认的计划一次性发布和清理。"""
    target = _published_dsl(db, flow.id, source_version) if source_version else flow.dsl
    _require_nodes(target, "发布")
    _dsl_to_flow(flow, target, db=db, user=user, lock_pins=True)
    plan = build_publish_plan(db, flow, user, target, source_version=source_version, lock=True)
    if body and body.expected_plan is not None and plan["plan_revision"] != body.expected_plan:
        raise HTTPException(status_code=412, detail="发布内容、关联任务、版本保留范围或近期使用的接口已变化，请刷新发布预览后再确认。")

    version = plan["next_version"]
    note = body.note if body else None
    detail = {"name": flow.name, "version": version}
    if source_version:
        note = note or f"回滚至 {source_version}"
        flow.dsl = _copy.deepcopy(target)
        detail["from_version"] = source_version
    db.add(FlowVersion(flow_id=flow.id, version=version, dsl=flow.dsl, note=note or None))
    flow.current_version = version
    db.flush()
    # 只删除本次确认的版本。分批避免旧备份溢出 SQLite 的绑定参数上限。
    obsolete = plan["trim_versions"]
    for offset in range(0, len(obsolete), 400):
        db.query(FlowVersion).filter(
            FlowVersion.flow_id == flow.id,
            FlowVersion.version.in_(obsolete[offset:offset + 400]),
        ).delete(synchronize_session=False)
    if obsolete:
        detail["trimmed"] = len(obsolete)
    if note:
        detail["note"] = note
    write_audit(db, user, "rollback" if source_version else "publish", "flow", flow.id, detail, ip=client_ip(request))
    return version


def _visible_flow_list(db: Session, user: User, x_org_id: str):
    """完整列表和快捷查找使用同一组空间及账户权限。"""
    org_id = _resolve_org_id(x_org_id, db, user)
    q = db.query(Flow).select_from(Flow)
    if not user.is_admin:
        if org_id is not None:
            # 组织资源集 ∪ 个人空间：我所在组织的资源 + 我自己的无主属资源
            my_orgs = org_ids_of(db, user)  # 含 header 组织（成员资格已验证）
            q = q.filter(
                or_(
                    Flow.org_id.in_(my_orgs),
                    and_(Flow.org_id.is_(None), Flow.owner_id == user.id),
                )
            )
        else:
            q = q.filter(Flow.owner_id == user.id)
    return q


@router.get("/choices")
def flow_choices(
    search: bool = False,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """监控筛选和子流程选项只读编号与名字。命令面板另取搜索字段，均不读取流程定义。"""
    q = _visible_flow_list(db, user, x_org_id).filter(Flow.deleted_at.is_(None), Flow.archived.is_(False))
    columns = [Flow.id, Flow.name]
    if search:
        columns.extend((Flow.updated_at, Flow.current_version, Flow.tags, Flow.description))
    return [dict(row._mapping) for row in q.with_entities(*columns).order_by(Flow.id.desc()).yield_per(128)]


@router.get("", response_model=list[FlowOut])
def list_flows(
    archived: bool = False,
    trash: bool = False,
    tag: list[str] | None = Query(default=None),
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """流程列表。trash=1 时列出回收站（软删除，deleted_at 倒序）；否则过滤已删除。

    归档与删除语义互不干扰：归档是正常列表内的状态标记，删除进回收站（可恢复）。
    Run31-D：tag 可传多值（?tag=a&tag=b），AND 语义——流程须同时包含全部指定标签；
    单值即单选。过滤在应用层做（JSON 列无法跨 SQLite/PostgreSQL 可移植过滤）。

    orgspace P2-D：带 X-Org-Id 头时返回「组织资源集 ∪ 个人资源集」（组织成员
    共见共享流程，个人空间互不可见——00 文档 §5 归属判定规则）；不带头的存量
    行为完全不变。伪造/非成员头由 _resolve_org_id 统一 404。
    """
    q = _visible_flow_list(db, user, x_org_id)
    if trash:
        deleted = q.filter(Flow.deleted_at.isnot(None)).order_by(Flow.deleted_at.desc(), Flow.id.desc())
        return [FlowOut.model_validate(flow) for flow in deleted.yield_per(32)]
    q = q.filter(Flow.deleted_at.is_(None))
    # M7：归档筛选修复——原逻辑 archived=true 时不过滤（返回全部），导致归档 tab 与全部 tab 同列表，
    # 空态 action 不可达；现按参数双向过滤（false=排除归档 / true=仅归档）
    if archived:
        q = q.filter(Flow.archived.is_(True))
    else:
        q = q.filter(Flow.archived.is_(False))
    # 仍按最大 id 取最近一次。以可见流程为起点查一条索引记录，避免把大批 id
    # 拼进 IN，也不再为状态徽章读取参数、快照、SQL 或节点输出。
    latest_id = (
        select(FlowRun.id)
        .where(FlowRun.flow_id == Flow.id)
        .order_by(FlowRun.id.desc())
        .limit(1)
        .correlate(Flow)
        .scalar_subquery()
    )
    rows = (
        q.add_columns(FlowRun.id, FlowRun.status, FlowRun.created_at)
        .outerjoin(FlowRun, FlowRun.id == latest_id)
        .order_by(Flow.id.desc())
    )
    wanted = [t for t in (tag or []) if t.strip()]
    flows = []
    # 节点计数和可复用文件标志需读 DSL，分批转成不带 DSL 的响应，避免把全部草稿保留到请求结束。
    for flow, run_id, status, created_at in rows.yield_per(32):
        if wanted and not all(t in (flow.tags or []) for t in wanted):
            continue
        item = FlowOut.model_validate(flow)
        item.last_run_id = run_id
        item.last_run_status = status
        item.last_run_at = created_at
        flows.append(item)
    return flows


def _tag_scope_flows(db: Session, user: User):
    """Run44-E 标签管理作用域：当前用户可见的流程（软删除一律排除；归档仍可见——标签
    管理是全量清理，归档流程的标签同样参与聚合/重命名/删除）。与 list_flows 的
    归属口径一致：管理员全量，普通用户仅自己的。"""
    q = db.query(Flow).options(load_only(Flow.id, Flow.tags)).filter(Flow.deleted_at.is_(None))
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    return q


@router.get("/tags")
def list_all_tags(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Run44-E 全量标签聚合：遍历当前用户可见流程的 tags，返回 [{tag, count}]。

    - 管理员看全量（所有用户），普通用户只看自己的流程标签；
    - 软删除流程（回收站）不参与聚合；归档流程参与（仍属可见）；
    - 按 count 降序，同数按标签名升序（稳定可预期）。
    """
    counts: dict[str, int] = {}
    for f in _tag_scope_flows(db, user).yield_per(256):
        for t in f.tags or []:
            counts[t] = counts.get(t, 0) + 1
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"tag": t, "count": c} for t, c in items]


@router.post("/tags/rename")
def rename_all_tag(
    body: FlowTagRenameRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run44-E 全局重命名标签：把当前用户可见流程 tags 中的 old 替换为 new。

    - new 已存在 → 合并去重（同流程内 [old, new] → [new]；跨流程计数自然合并）；
    - old 不存在（当前用户可见范围）→ 404——决策：不幂等假成功，前端过期清单
      可见地失效（重试/刷新即可）；普通用户对他人标签重命名同样 404（不在其作用域）；
    - old == new → 422（无意义请求）；空白 → 422；
    - 复用 batchTags 同款 ORM 直写路径（flow.tags = 规范化后的新列表 + 统一 commit），
      不重复实现；无变化的流程不计数不写审计行；
    - 审计：单条 operation=tag_rename（resource_type=flow，detail 含 old/new/updated）。
    """
    if body.old == body.new:
        raise HTTPException(status_code=422, detail="old 与 new 不能相同")
    flows = _tag_scope_flows(db, user).all()
    old, new = body.old, body.new
    if not any(old in (f.tags or []) for f in flows):
        raise HTTPException(status_code=404, detail=f"标签「{old}」不存在")
    updated = 0
    for f in flows:
        tags = f.tags or []
        if old not in tags:
            continue
        merged = _norm_tags([new if t == old else t for t in tags])
        if merged == tags:
            continue
        f.tags = merged
        updated += 1
    write_audit(
        db, user, "tag_rename", "flow", None,
        {"old": old, "new": new, "updated": updated}, ip=client_ip(request),
    )
    db.commit()
    logger.info("flow tag renamed old=%r new=%r updated=%s user=%s", old, new, updated, user.username)
    return {"updated": updated}


@router.post("/tags/delete")
def delete_all_tag(
    body: FlowTagDeleteRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run44-E 全局删除标签：从当前用户可见流程的 tags 中移除该标签。

    - 无该标签的流程不受影响；tag 不存在（当前用户可见范围）→ 404（同 rename 决策）；
    - 复用 batchTags 同款 ORM 直写路径；无变化的流程不计数不写审计行；
    - 审计：单条 operation=tag_delete（detail 含 tag/removed）。
    """
    flows = _tag_scope_flows(db, user).all()
    tag = body.tag
    if not any(tag in (f.tags or []) for f in flows):
        raise HTTPException(status_code=404, detail=f"标签「{tag}」不存在")
    removed = 0
    for f in flows:
        tags = f.tags or []
        if tag not in tags:
            continue
        f.tags = [t for t in tags if t != tag]
        removed += 1
    write_audit(
        db, user, "tag_delete", "flow", None,
        {"tag": tag, "removed": removed}, ip=client_ip(request),
    )
    db.commit()
    logger.info("flow tag deleted tag=%r removed=%s user=%s", tag, removed, user.username)
    return {"removed": removed}


def org_write_role_or_403(
    db: Session, user: User, org_id: int | None
) -> None:
    """组织上下文写权守卫（orgspace P2-F）。

    个人空间（org_id=None）不设限——存量行为完全不变；组织上下文中
    viewer 只读（00 文档 §9 角色矩阵：viewer 调写接口必须 403），
    owner/admin/editor 放行。deps.py 归 P1-C 所有，为免跨卡碰撞就地内联。
    """
    from ..models import OrgMember

    if org_id is not None:
        row = (
            db.query(OrgMember.role)
            .filter(OrgMember.org_id == org_id, OrgMember.user_id == user.id)
            .first()
        )
        if row is not None and row[0] == "viewer":
            raise HTTPException(status_code=403, detail="只读成员无权创建资源")


@router.post("", response_model=FlowOut, status_code=201)
def create_flow(
    body: FlowSave,
    request: Request,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # orgspace P2-F：带 X-Org-Id 头创建即落组织归属；不带头 NULL 个人空间存量不变
    org_id = _resolve_org_id(x_org_id, db, user)
    org_write_role_or_403(db, user, org_id)
    _dsl_to_flow(Flow(id=0, name=body.name, owner_id=user.id), body.dsl, allow_empty=True, db=db, user=user, lock_pins=True)  # 先校验（允许空画布起步）
    # 边界：空/纯空白名称回退默认名，避免产生无名流程
    name = body.name.strip() or "未命名流程"
    flow = Flow(name=name, description=body.description, dsl=body.dsl, tags=body.tags, owner_id=user.id, org_id=org_id)
    db.add(flow)
    db.flush()
    record_change(db, actor=user, entity=flow, action="create", entity_type="flow")
    write_audit(db, user, "create", "flow", flow.id, {"name": flow.name}, ip=client_ip(request))
    db.commit()
    db.refresh(flow)
    logger.info("flow created flow_id=%s name=%r user=%s", flow.id, flow.name, user.username)
    return flow


@router.get("/{flow_id}", response_model=FlowOut)
def get_flow(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return get_owned_or_404(db, Flow, flow_id, user)


@router.get("/{flow_id}/dsl")
def get_flow_dsl(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return flow.dsl


def _draft_revision(flow: Flow) -> str:
    """只对整份草稿会写入的值计算版本，收藏和开关接口不会使草稿失效。"""
    fields = [flow.name, flow.description, flow.tags or [], flow.dsl]
    encoded = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _check_revision(db: Session, user: User, flow: Flow, expected: str | None) -> None:
    if not can_write(user, flow, db=db):
        raise HTTPException(status_code=403, detail="当前账号只有此流程的查看权限")
    if expected is not None and expected != _draft_revision(flow):
        raise HTTPException(status_code=409, detail="草稿已在其他位置更新。本次未覆盖，请先保留当前修改，再重新打开流程核对。")


def _guard_draft(db: Session, user: User, flow: Flow, expected: str | None) -> None:
    _check_revision(db, user, flow, expected)
    # 即使是旧客户端也要串行分配发布版本号。SQLite 和 PostgreSQL 均在本事务内
    # 取得写锁，随后重读内容，避免等待期间另一窗口只改过已发布版本或归属。
    claimed = (
        db.query(Flow)
        .filter(Flow.id == flow.id, Flow.deleted_at.is_(None))
        .update({Flow.updated_at: Flow.updated_at}, synchronize_session=False)
    )
    if not claimed:
        raise HTTPException(status_code=409, detail="流程已被移除，本次操作未保存。")
    db.refresh(flow)
    _check_revision(db, user, flow, expected)


@router.get("/{flow_id}/editor")
def editor_state(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """一次读取编辑所需的草稿和基本信息，版本列表只带摘要。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return {
        "flow": FlowOut.model_validate(flow),
        "dsl": flow.dsl,
        "draft_revision": _draft_revision(flow),
        "can_write": can_write(user, flow, db=db),
        "versions": _version_summaries(db, flow.id),
    }


@router.get("/{flow_id}/stats")
def get_flow_stats(
    flow_id: int,
    source: str | None = Query(default=None, description="来源过滤（open/debug/schedule/webhook/share；缺省统计全部来源）"),
    recent: int = Query(default=10, ge=1, le=50, description="最近 N 次运行状态序列长度（1~50，缺省 10）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run44-D 流程级运行统计：总次数 / 成功 / 失败 / 限流 / 取消 / 成功率 / 平均耗时 / 最近 N 次状态。

    端点选型决策：独立 GET /api/flows/{id}/stats（任务建议一），不做列表聚合——
    列表页已有 N3 上次运行徽标，统计信息按需在「流程统计」抽屉拉取，避免所有用户
    每次加载列表都付出聚合成本（列表页勿逐行请求，仅抽屉打开时一次请求）。

    状态归类口径（与 stats.py /overview 一致）：
      ok          → success
      rate_limited→ 独立桶（不计 success/failed）
      cancelled   → 独立字段 cancelled 且计入 failed（取消同样是「没跑成」，
                    与 /overview 的 else→failures 分支一致）
      error 等其余→ failed
      running     → 计入 total 但不进任何桶/耗时（未终态不参与统计，同 L2 约定）

    成功率 = success / total（与 /overview 同口径）；平均耗时 = 终态运行
    duration_ms 均值（running 不计）。来源过滤缺省全部 source，?source= 单值
    精确过滤；归属隔离沿用 get_owned_or_404（越权/不存在/已删除统一 404，
    不泄露存在性）；无运行返回全零结构 + 空 recent。

    状态和平均耗时共用一次聚合，最近 N 次运行单独按 id 倒序查询。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    conds: list = [FlowRun.source == source] if source else []
    base = db.query(FlowRun).filter(FlowRun.flow_id == flow.id, *conds)

    def status_count(status: str):
        return func.count(case((FlowRun.status == status, 1)))

    total, success, limited, running, cancelled, avg_duration = base.with_entities(
        func.count(FlowRun.id),
        status_count("ok"),
        status_count("rate_limited"),
        status_count("running"),
        status_count("cancelled"),
        func.avg(case((FlowRun.status != "running", FlowRun.duration_ms))),
    ).one()
    # 取消及其他未知状态都归入失败，保持与总览一致。
    failed = total - success - limited - running
    recent_rows = (
        base.order_by(FlowRun.id.desc())
        .with_entities(FlowRun.id, FlowRun.status, FlowRun.duration_ms, FlowRun.source, FlowRun.created_at)
        .limit(recent)
        .all()
    )

    return {
        "flow_id": flow.id,
        "total": total,
        "success": success,
        "failed": failed,
        "rate_limited": limited,
        "cancelled": cancelled,
        "success_rate": round(success / total, 4) if total else 0,
        "avg_duration_ms": round(avg_duration) if avg_duration is not None else 0,
        "recent": [
            {
                "id": r.id,
                "status": r.status,
                "duration_ms": r.duration_ms or 0,
                "source": r.source or "open",
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in recent_rows
        ],
    }


@router.get("/{flow_id}/subflow-exclude")
def get_subflow_exclude(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """计算哪些候选流程的草稿会调用到当前流程，包括经由固定版本的调用。"""
    get_owned_or_404(db, Flow, flow_id, user)
    allowed = select(Flow.id).where(Flow.deleted_at.is_(None))
    if not user.is_admin:
        allowed = allowed.where(Flow.owner_id == user.id)
    nodes = definition_nodes(db, allowed.cte("allowed"), only_subflows=True).c
    links = select(nodes.flow_id, nodes.version, nodes.target_id, nodes.target_version).where(
        nodes.kind == "subflow", nodes.target_id.is_not(None),
    )
    reverse = defaultdict(set)
    queue = [(flow_id, "")]
    for source_id, source_version, raw_id, fixed in db.execute(links.execution_options(yield_per=256)):
        target = _target_number(raw_id)
        if target is None or (fixed is not None and not isinstance(fixed, str)):
            continue
        child = (target, fixed or "")
        reverse[child].add((source_id, source_version or ""))
        # 执行栈不允许同一个流程以不同版本重入，根流程的任意版本均是终点。
        if target == flow_id:
            queue.append(child)
    seen = set(queue)
    while queue:
        for caller in reverse.get(queue.pop(), ()):
            if caller not in seen:
                seen.add(caller)
                queue.append(caller)
    return {"excluded": sorted(fid for fid, version in seen if not version)}


@router.put("/{flow_id}", response_model=SavedDraft)
def update_flow(flow_id: int, body: FlowUpdate, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _guard_draft(db, user, flow, body.expected_revision)
    _dsl_to_flow(flow, body.dsl, allow_empty=True, db=db, user=user, lock_pins=True)
    # P2-E：字段级 diff 只跟踪元数据关键字段（DSL 大对象不入 diff，§5 口径）
    change_diff = diff_dicts(
        {"name": flow.name, "description": flow.description},
        {"name": body.name, "description": body.description},
    )
    flow.name = body.name
    flow.description = body.description
    flow.dsl = body.dsl
    flow.tags = body.tags
    record_change(
        db, actor=user, entity=flow, action="update", entity_type="flow",
        diff=change_diff or None,
    )
    write_audit(db, user, "update", "flow", flow.id, {"name": flow.name}, ip=client_ip(request))
    db.flush()
    saved = SavedDraft(**FlowOut.model_validate(flow).model_dump(), draft_revision=_draft_revision(flow))
    db.commit()
    logger.info("flow updated flow_id=%s name=%r user=%s", flow_id, flow.name, user.username)
    return saved


@router.delete("/{flow_id}", status_code=204)
def delete_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """H6 软删除：移入回收站（set deleted_at），数据完整保留，可恢复/彻底删除。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    name = flow.name
    flow.deleted_at = now_utc()
    record_change(
        db, actor=user, entity=flow, action="delete", entity_type="flow",
        summary=f"{user.nickname or user.username} 删除了 流程《{name}》（移入回收站）",
    )
    write_audit(
        db, user, "delete", "flow", flow.id,
        {"name": name, "soft": True}, ip=client_ip(request),
    )
    db.commit()
    logger.info("flow soft-deleted flow_id=%s name=%r user=%s", flow_id, flow.name, user.username)


@router.post("/{flow_id}/restore", response_model=FlowOut)
def restore_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """H6 回收站恢复：清空 deleted_at，节点/连线/配置/发布版本原样可用。"""
    flow = get_owned_or_404(db, Flow, flow_id, user, include_deleted=True)
    if flow.deleted_at is None:
        raise HTTPException(status_code=400, detail="流程未删除，无需恢复")
    name = flow.name
    flow.deleted_at = None
    write_audit(
        db, user, "restore", "flow", flow.id,
        {"name": name}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(flow)
    logger.info("flow restored flow_id=%s name=%r user=%s", flow_id, flow.name, user.username)
    return flow


@router.delete("/{flow_id}/permanent", status_code=204)
def permanent_delete_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """H6 彻底删除（仅回收站内）：物理删行，级联版本/运行/API Key/定时任务等，不可恢复。"""
    flow = get_owned_or_404(db, Flow, flow_id, user, include_deleted=True)
    if not can_access(user, flow, db=db, need="delete"):
        raise HTTPException(status_code=403, detail="没有彻底删除此流程的权限")
    flow = lock_deletion_flows(db, {flow_id}).get(flow_id)
    if flow is None or not can_access(user, flow, db=db, need="delete"):
        raise HTTPException(status_code=404, detail="资源不存在")
    if flow.deleted_at is None:
        raise HTTPException(status_code=400, detail="流程未删除，请先移入回收站")
    blocked = flow_delete_blockers(db, user, {flow_id})
    if flow_id in blocked:
        raise HTTPException(status_code=409, detail=blocked[flow_id])
    name = flow.name
    db.delete(flow)
    write_audit(
        db, user, "delete", "flow", flow.id,
        {"name": name, "permanent": True}, ip=client_ip(request),
    )
    db.commit()
    logger.info("flow permanently deleted flow_id=%s name=%r user=%s", flow_id, name, user.username)


@router.post("/batch-delete")
def batch_delete_flows(
    body: BatchFlowDeleteRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """K1 批量删除流程：逐条校验归属（管理员全量 / 普通用户仅自己的），
    越权或不存在跳过不报错，返回 {deleted, skipped} 供前端精确反馈。"""
    def may_delete(flow: Flow) -> bool:
        # 保留原批量接口的所有者限制，组织资源还要满足当前成员的删除权限。
        return can_access(user, flow) and can_access(user, flow, db=db, need="delete")

    ids = list(dict.fromkeys(body.ids))
    denied = dict.fromkeys(ids, "not_found")
    candidates: set[int] = set()
    for start in range(0, len(ids), 500):
        rows = db.query(Flow).options(load_only(Flow.id, Flow.owner_id, Flow.org_id)).filter(
            Flow.id.in_(ids[start:start + 500])
        )
        for flow in rows:
            if not may_delete(flow):
                denied[flow.id] = "forbidden"
                continue
            denied.pop(flow.id)
            candidates.add(flow.id)
    locked = lock_deletion_flows(db, candidates)
    for flow_id in candidates:
        if flow_id not in locked:
            denied[flow_id] = "not_found"
        elif not may_delete(locked[flow_id]):
            denied[flow_id] = "forbidden"
    blocked = flow_delete_blockers(db, user, candidates.difference(denied))
    deleted = 0
    skipped: list[dict[str, Any]] = []
    for flow_id in ids:
        if flow_id in denied:
            skipped.append({"id": flow_id, "reason": denied[flow_id]})
            continue
        if flow_id in blocked:
            skipped.append({"id": flow_id, "reason": "pinned_version", "message": blocked[flow_id]})
            continue
        flow = locked[flow_id]
        name = flow.name
        db.delete(flow)
        write_audit(db, user, "delete", "flow", flow_id, {"name": name, "batch": True}, ip=client_ip(request))
        deleted += 1
    db.commit()
    logger.info("flows batch-deleted count=%s skipped=%s user=%s", deleted, len(skipped), user.username)
    return {"deleted": deleted, "skipped": skipped}


@router.post("/batch-tags")
def batch_tag_flows(
    body: BatchFlowTagsRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run34-D 批量打标签/移除标签：逐条校验归属（越权/不存在/已删除跳过），
    同请求重复 id 只处理一次；mode=add 合并去重 / remove 移除指定 / set 整体覆盖
    （空数组即清空）；无变化（add 全部已存在 / remove 全部不在）不计数不审计。
    每条更新写审计（operation="update"，batch: true，含 mode 与变更后 tags），
    返回 {updated, skipped} 供前端精确反馈。"""
    seen: set[int] = set()
    updated = 0
    skipped: list[dict[str, Any]] = []
    for flow_id in body.ids:
        if flow_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(flow_id)
        flow = db.get(Flow, flow_id)
        # 不存在 / 已软删除（回收站外引用语义，同 get_owned_or_404 默认口径）→ 跳过
        if flow is None or flow.deleted_at is not None:
            skipped.append({"id": flow_id, "reason": "not_found"})
            continue
        if not can_access(user, flow):
            skipped.append({"id": flow_id, "reason": "forbidden"})
            continue
        before = flow.tags or []
        if body.mode == "add":
            merged = _norm_tags(before + body.tags)
        elif body.mode == "remove":
            removed = set(body.tags)
            merged = [t for t in before if t not in removed]
        else:  # set：整体覆盖（空数组即清空）
            merged = list(body.tags)
        if merged == before:
            continue  # 无实际变化：不计数、不写审计
        flow.tags = merged
        write_audit(
            db, user, "update", "flow", flow.id,
            {"name": flow.name, "changed": ["tags"], "tags": merged, "batch": True, "mode": body.mode},
            ip=client_ip(request),
        )
        updated += 1
    db.commit()
    logger.info(
        "flows batch-tags mode=%s count=%s skipped=%s user=%s",
        body.mode, updated, len(skipped), user.username,
    )
    return {"updated": updated, "skipped": skipped}


@router.patch("/{flow_id}", response_model=FlowOut)
def patch_flow(
    flow_id: int,
    body: FlowPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列表页局部操作：重命名 / 改描述 / 归档 / 取消归档。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    changed: list[str] = []
    change_diff = diff_dicts(
        {"name": flow.name, "description": flow.description, "archived": flow.archived},
        {"name": body.name if body.name is not None else flow.name,
         "description": body.description if body.description is not None else flow.description,
         "archived": body.archived if body.archived is not None else flow.archived},
    )
    if body.name is not None:
        flow.name = body.name.strip() or flow.name
        changed.append("name")
    if body.description is not None:
        flow.description = body.description
        changed.append("description")
    if body.archived is not None:
        flow.archived = body.archived
        changed.append("archived")
    if body.tags is not None:
        # Run31-D：局部更新标签（null/缺省 = 不变；[] = 清空）
        flow.tags = body.tags
        changed.append("tags")
    audit_detail: dict[str, Any] = {
        "name": flow.name,
        "changed": changed,
        "archived": flow.archived,
        "tags": flow.tags,
    }
    if body.archived:
        # N1：归档联动停调度——归档时将该流程所有 FlowSchedule.enabled 置 false；
        # 取消归档不自动恢复（保守，用户手动重新启用）。
        disabled = (
            db.query(FlowSchedule)
            .filter(FlowSchedule.flow_id == flow.id, FlowSchedule.enabled.is_(True))
            .update({FlowSchedule.enabled: False}, synchronize_session=False)
        )
        if disabled:
            audit_detail["note"] = f"归档自动停用 {disabled} 个调度"
    # P2-E：列表页局部更新同样落改动记录（与 PUT/DELETE 同口径，INTEG-FINAL 冒烟补齐）
    record_change(
        db, actor=user, entity=flow, action="update", entity_type="flow",
        diff=change_diff or None,
    )
    write_audit(
        db, user, "update", "flow", flow.id,
        audit_detail,
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(flow)
    return flow


@router.patch("/{flow_id}/star", response_model=FlowOut)
def set_flow_star(
    flow_id: int,
    body: StarPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """F9：星标收藏 / 取消收藏（列表置顶）。

    仅本人/管理员可操作：越权返回 403（与 get_owned_or_404 的「统一 404 不泄露
    存在性」区分——星标是纯 UI 状态，明确拒绝比隐藏存在性更符合直觉）。
    """
    flow = db.get(Flow, flow_id)
    if flow is None or flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="流程不存在")
    if not can_access(user, flow):
        raise HTTPException(status_code=403, detail="无权操作该流程")
    flow.starred = body.starred
    write_audit(
        db, user, "update", "flow", flow.id,
        {"name": flow.name, "changed": ["starred"], "starred": flow.starred},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(flow)
    return flow


@router.post("/{flow_id}/duplicate", response_model=FlowOut, status_code=201)
def duplicate_flow(
    flow_id: int,
    request: Request,
    body: DuplicateFlowRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """复制流程：新 id、新 dsl（节点 id 全部重生成，避免与源流程冲突）、草稿态。

    Run49-C：可选携带配套资产（默认全 false = 旧版行为，仅 DSL+描述+标签）：
    - include_testcases：FlowTestCase 行整体复制——params/expected 深拷贝，owner 归
      当前用户，last_pass/last_run_at 重置为未运行态（副本从未跑过）；
    - include_webhook：FlowWebhook 复制但 token / 签名 secret 全部重新生成（旧 URL
      继续有效、新 URL 独立；避免旧签名密钥随复制泄露），consecutive_failures 归零，
      校验请求头配置原样继承（值已 Fernet 加密，调用方持明文，PATCH 可随时轮换）；
    - include_schedules：FlowSchedule 配置整体继承（cron/tz/params/重试/下游链/备注），
      enabled 保持原值，但 next_run_at=None——副本流程为草稿无已发布版本，调度休眠
      不触发（tick 仅扫 next_run_at<=now），发布副本后编辑/重新启用即按 cron 重算
      （沿用调度 PATCH 既有语义）。
    审计 detail 记录携带项与数量（params/secret 明文绝不落审计）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    dsl = _regen_ids(flow.dsl)
    if any(n.get("type") == "subflow" for n in dsl.get("nodes", [])):
        _dsl_to_flow(
            Flow(id=0, name=flow.name, owner_id=user.id), dsl,
            allow_empty=True, db=db, user=user, lock_pins=True,
        )
    copy = Flow(
        name=f"{flow.name}（副本）",
        description=flow.description,
        dsl=dsl,
        archived=False,
        tags=flow.tags,  # Run31-D：标签随副本携带（元数据复制，与描述一致）
        owner_id=user.id,
        # orgspace P2-F：副本继承源资源组织归属（组织内复制不逃逸到个人空间）
        org_id=flow.org_id,
    )
    db.add(copy)
    db.flush()
    include = body or DuplicateFlowRequest()
    carried: dict[str, Any] = {}
    if include.include_testcases:
        cases = (
            db.query(FlowTestCase)
            .filter(FlowTestCase.flow_id == flow.id)
            .order_by(FlowTestCase.id.asc())
            .all()
        )
        for c in cases:
            db.add(FlowTestCase(
                flow_id=copy.id,
                name=c.name,
                params=_copy.deepcopy(c.params or {}),
                expected=_copy.deepcopy(c.expected) if c.expected is not None else None,
                last_pass=None,
                last_run_at=None,
                owner_id=user.id,
                # orgspace P2-F：附属资产随副本流程继承组织归属
                org_id=copy.org_id,
            ))
        carried["testcases"] = len(cases)
    if include.include_webhook:
        src = flow.webhook
        if src is not None:
            # token/secret 全部重新生成：token 只存哈希（同 webhooks.py create 口径），
            # secret Fernet 加密存储；旧 token 对应 URL 不受影响
            token = secrets.token_urlsafe(24)
            secret = secrets.token_urlsafe(32) if src.secret_enc else None
            db.add(FlowWebhook(
                flow_id=copy.id,
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                token_prefix=token[:8],
                enabled=src.enabled,
                consecutive_failures=0,
                created_by=user.id,
                secret_enc=encrypt_secret(secret) if secret else None,
                secret_prefix=secret[:6] if secret else None,
                secret_created_at=_now() if secret else None,
                require_header_name=src.require_header_name,
                require_header_value_enc=src.require_header_value_enc,
                # Run50-A：出站自定义请求头原样继承（JSON dict，副本独立引用）
                custom_headers=dict(src.custom_headers or {}),
            ))
            carried["webhook"] = True
    if include.include_schedules:
        scheds = (
            db.query(FlowSchedule)
            .filter(FlowSchedule.flow_id == flow.id)
            .order_by(FlowSchedule.id.asc())
            .all()
        )
        for s in scheds:
            db.add(FlowSchedule(
                name=s.name,
                flow_id=copy.id,
                version=s.version,
                cron=s.cron,
                tz=(s.tz or "").strip() or DEFAULT_TZ,
                params=_copy.deepcopy(s.params or {}),
                enabled=s.enabled,
                next_run_at=None,  # 副本流程为草稿无已发布版本：休眠不触发，发布后启用重算
                max_retries=s.max_retries,
                retry_delay_minutes=s.retry_delay_minutes,
                retries_used=0,
                consecutive_failures=0,
                notify_on_failure=s.notify_on_failure,
                downstream_flow_id=s.downstream_flow_id,
                skip_next_run=False,
                description=s.description or "",
                owner_id=user.id,
                # orgspace P2-F：调度直接按组织过滤，副本必须继承归属否则成员不可见
                org_id=copy.org_id,
            ))
        carried["schedules"] = len(scheds)
    detail: dict[str, Any] = {"name": copy.name, "source_id": flow.id, **carried}
    write_audit(
        db, user, "duplicate", "flow", copy.id,
        detail, ip=client_ip(request),
    )
    db.commit()
    db.refresh(copy)
    return copy


def _regen_ids(dsl: dict) -> dict:
    """深拷贝并重生成所有节点/连线 id；连线引用同步映射。"""
    d = _copy.deepcopy(dsl)
    mapping: dict[str, str] = {}
    nodes: list[dict] = []
    stamp = int(_time.time() * 1000)
    for i, n in enumerate(d.get("nodes", [])):
        old = n["id"]
        new = f"n{stamp}{i}"
        mapping[old] = new
        n["id"] = new
        if n.get("position"):
            n["position"] = {
                "x": int(n["position"].get("x", 0)) + 40,
                "y": int(n["position"].get("y", 0)) + 40,
            }
        nodes.append(n)
    d["nodes"] = nodes
    for e in d.get("edges", []):
        e["source"] = mapping.get(e["source"], e["source"])
        e["target"] = mapping.get(e["target"], e["target"])
    # join 节点左右表引用同步
    for n in d["nodes"]:
        if n.get("type") == "join":
            cfg = n.setdefault("config", {})
            cfg["left_node"] = mapping.get(cfg.get("left_node", ""), cfg.get("left_node", ""))
            cfg["right_node"] = mapping.get(cfg.get("right_node", ""), cfg.get("right_node", ""))
    # 分组引用的节点 id 同步重映射
    for g in d.get("groups", []):
        g["node_ids"] = [mapping.get(nid, nid) for nid in g.get("node_ids", [])]
    return d


@router.post("/{flow_id}/publish-preview")
def preview_publication(
    flow_id: int,
    body: PublishPreviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """按当前可见范围预览，既不保存传入的画布，也不触发流程。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _check_revision(db, user, flow, body.expected_revision)
    if body.source_version and body.dsl is not None:
        raise HTTPException(status_code=422, detail="回滚预览只能选择一个已发布版本")
    if body.source_version:
        target = _published_dsl(db, flow_id, body.source_version)
    else:
        target = flow.dsl if body.dsl is None else body.dsl
    _require_nodes(target, "发布")
    _dsl_to_flow(flow, target, db=db, user=user)
    return build_publish_plan(db, flow, user, target, source_version=body.source_version)


@router.post("/{flow_id}/publish")
def publish_flow(
    flow_id: int,
    request: Request,
    body: PublishRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run42-C：发布可带可选版本备注 note（缺省 null = 无说明）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _guard_draft(db, user, flow, body.expected_revision if body else None)
    version = _publish_version(db, flow, user, request, body)
    db.commit()
    logger.info("flow published flow_id=%s version=%s user=%s", flow.id, version, user.username)
    return {"flow_id": flow.id, "version": version, "url": f"/api/open/{flow.id}/{version}"}


def _set_open_disabled(db: Session, flow: Flow, user: User, request: Request, disabled: bool) -> Flow:
    """Run27-E：开放端口下架/恢复共用实现——改开关 + 审计（detail 带版本，便于定位受影响端口）。"""
    flow.open_disabled = disabled
    write_audit(
        db,
        user,
        "open_disable" if disabled else "open_enable",
        "flow",
        flow.id,
        {"name": flow.name, "version": flow.current_version or ""},
        ip=client_ip(request),
    )
    return flow


@router.post("/{flow_id}/open-disable", response_model=FlowOut)
def open_disable(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """下架开放端口：已发布的所有版本触发路径立即返回 409（调度/Webhook/试运行不受影响）。

    幂等：已下架再次下架不报错（开关保持 True）。恢复用 open-enable。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _set_open_disabled(db, flow, user, request, True)
    db.commit()
    db.refresh(flow)
    logger.info("open port disabled flow_id=%s user=%s", flow.id, user.username)
    return flow


@router.post("/{flow_id}/open-enable", response_model=FlowOut)
def open_enable(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """恢复开放端口：原 URL（各历史版本）立即可调，无需重新发布。幂等。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _set_open_disabled(db, flow, user, request, False)
    db.commit()
    db.refresh(flow)
    logger.info("open port enabled flow_id=%s user=%s", flow.id, user.username)
    return flow


@router.get("/{flow_id}/versions")
def list_versions(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """版本列表：Run42-C 起每条含 note（发布备注，NULL = 无说明）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return _version_summaries(db, flow.id)


@router.get("/{flow_id}/version-usage")
def version_usage(
    flow_id: int, days: int = Query(30, ge=1, le=90),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """仅在查看接口调用时聚合，常规编辑和切换版本不读取运行表。"""
    flow = db.query(Flow).options(load_only(
        Flow.id, Flow.owner_id, Flow.org_id,
    )).filter(Flow.id == flow_id, Flow.deleted_at.is_(None)).one_or_none()
    if not flow or not can_access(user, flow, db=db):
        raise HTTPException(status_code=404, detail="资源不存在")
    usage = recent_open_calls(db, flow, user, days)
    if usage is None:
        raise HTTPException(status_code=403, detail="只有流程所有者或管理员可查看运行历史")
    return usage


@router.get("/{flow_id}/version-options")
def version_options(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """供定时任务和子流程选择版本，仅取版本摘要，不读取草稿或历史 DSL。"""
    flow = db.query(Flow).options(load_only(
        Flow.id, Flow.owner_id, Flow.org_id, Flow.current_version,
    )).filter(Flow.id == flow_id, Flow.deleted_at.is_(None)).one_or_none()
    if not flow or not can_access(user, flow, db=db):
        raise HTTPException(status_code=404, detail="资源不存在")
    return {
        "current_version": flow.current_version,
        "can_bind": user.is_admin or flow.owner_id == user.id,
        "versions": _version_summaries(db, flow_id),
    }


def _version_summaries(db: Session, flow_id: int):
    versions = (
        db.query(FlowVersion.version, FlowVersion.created_at, FlowVersion.note)
        .filter(FlowVersion.flow_id == flow_id)
        .order_by(func.length(FlowVersion.version), FlowVersion.version)
    )
    return [
        {
            "version": v.version,
            "created_at": v.created_at.isoformat() if v.created_at else None,
            "note": v.note,
        }
        for v in versions
    ]


@router.get("/{flow_id}/versions/{version}/dsl")
def get_version_dsl(flow_id: int, version: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """读取历史流程定义用于预览。单独的 rollback 接口会替换草稿并立即发布。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return _published_dsl(db, flow.id, version)


def _load_version_dsl(db: Session, flow: Flow, version: str) -> dict:
    """取某个版本的 DSL：'current' = 当前草稿，其余为已发布版本号。"""
    if version == "current":
        return flow.dsl
    return _published_dsl(db, flow.id, version)


def _published_dsl(db: Session, flow_id: int, version: str) -> dict:
    """只取指定版本，避免预览一次就反序列化所有历史版本。"""
    row = (
        db.query(FlowVersion.dsl)
        .filter(FlowVersion.flow_id == flow_id, FlowVersion.version == version)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"版本 {version} 不存在")
    return row.dsl


@router.get("/{flow_id}/versions/{version}/diff")
def diff_flow_version(
    flow_id: int,
    version: str,
    against: str = Query(default="current"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """版本对比：diff 从 against 到 version 的 DSL 变更（结构化）。

    - against 默认 current（当前草稿），也可传已发布版本号（v1/v2…）
    - 返回：summary（三类变更计数）+ nodes（新增/删除/修改，修改含字段级 changes）+ edges
    - 方向：against → version，即「to 版本新增 = added，to 版本删除 = removed」
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    a = _load_version_dsl(db, flow, against)
    b = _load_version_dsl(db, flow, version)
    return {"from_version": against, "to_version": version, **diff_dsl(a, b)}


@router.post("/{flow_id}/rollback/{version}")
def rollback_flow(
    flow_id: int,
    version: str,
    request: Request,
    body: RollbackRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """回滚用指定版本替换草稿并创建一个新版本，沿用正常发布的版本保护规则。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _guard_draft(db, user, flow, body.expected_revision if body else None)
    new_version = _publish_version(db, flow, user, request, body, source_version=version)
    # 只返回本次事务写入的内容。提交后再查询可能已经读到另一窗口的修改。
    restored_revision = _draft_revision(flow)
    dsl = flow.dsl
    db.commit()
    logger.info(
        "flow rolled back flow_id=%s from=%s version=%s user=%s",
        flow.id, version, new_version, user.username,
    )
    return {
        "flow_id": flow.id,
        "version": new_version,
        "from_version": version,
        "draft_revision": restored_revision,
        "current_version": new_version,
        "dsl": dsl,
    }


@router.post("/{flow_id}/debug-run")
def debug_run(
    flow_id: int,
    body: DebugRunRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    # 比对即将交给引擎的这一份草稿，不持有跨运行的数据库写锁。
    # 412 指画布已过期，和流程正在执行的 409 分开处理。
    if body.expected_revision is not None and body.expected_revision != _draft_revision(flow):
        raise HTTPException(status_code=412, detail="草稿已在其他位置更新，请先核对最新草稿再试运行。")
    _require_nodes(flow.dsl, "试运行")
    # B5 兼容：带 db/user 让子流程引用在试运行校验中可解析
    f = _dsl_to_flow(flow, flow.dsl, db=db, user=user)
    # U2：同流程并发互斥——先占锁再落 running 行；占用中返回 409（试运行双击、
    # 或与调度/开放端口/Webhook/重跑并发触发同一流程时拒绝，不产生运行记录）。
    from ..runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(flow_id):
        logger.warning("debug run rejected flow busy flow_id=%s user=%s", flow_id, user.username)
        raise HTTPException(status_code=409, detail="该流程正在运行中，请稍后再试")
    logger.info(
        "debug run start flow_id=%s user=%s params=%s",
        flow_id,
        user.username,
        sorted((body.params or {}).keys()),
    )
    try:
        # L2：先落 running 行（拿 run_id 供监控页取消），执行结束复用该行写终态
        from .. import cancellation
        from ..runner import build_cancel_check, settle_run, start_run
        from ..runlog import build_snapshot

        run = start_run(
            db,
            flow_id=flow_id,
            version="draft",
            source="debug",
            params_keys=list((body.params or {}).keys()),
            params=body.params or None,
        )
        cancellation.register(run.id)
        # Run33-E：试运行逐节点进度 → SSE 事件总线（run.node_started / run.node_done，
        # 编辑器订阅 /api/events 实时上色 + 当前节点呼吸高亮；事件归属=流程 owner）。
        # 无订阅者时 publish 零开销（仅写环形缓冲），不影响执行主流程。
        from ..events import publish as sse_publish

        def _node_event(kind: str, payload: dict) -> None:
            sse_publish(
                "run.node_started" if kind == "started" else "run.node_done",
                user_id=user.id,
                data={
                    "run_id": run.id,
                    "flow_id": flow_id,
                    "node_id": payload.get("node_id"),
                    "status": payload.get("status"),
                    "duration_ms": payload.get("duration_ms"),
                },
            )

        try:
            engine = build_engine(
                db, user,
                cancel_check=build_cancel_check(run.id),
                on_node_event=_node_event,
            )
            result = engine.run(f, body.params, trace_files=True)
        finally:
            cancellation.finish(run.id)
    finally:
        release_flow_run(flow_id)
    node_outputs = {
        nid: {
            "schema": [c.model_dump() for c in df.schema],
            **node_preview(result, nid, df.records),
            # E3：该节点本次是否命中结果缓存（试运行面板「缓存命中」徽标）
            "cached": result.node_cached.get(nid, False),
            # W1：结果被 max_rows 截断时标记 + 提示文案（试运行面板可见）
            "_truncated": df.truncated,
            "warning": df.warning,
            # W8：该节点本次是否使用示例数据（mock）模式（试运行「示例数据」徽标）
            "mocked": result.node_mocked.get(nid, False),
            # Run32-C：禁用节点跳过执行（node_status=skipped，空帧）——「已跳过」徽标
            "skipped": result.node_status.get(nid) == "skipped",
        }
        for nid, df in result.node_outputs.items()
    }
    # 报错节点没有输出帧，仍需随调试响应和运行快照保存同一份定位信息。
    for nid, error in result.node_errors.items():
        if result.node_status.get(nid) != "error":
            continue
        node_outputs[nid] = {
            "schema": [], "records": [], "row_count": 0,
            "status": "error", "error": error,
            "cached": False, "_truncated": False, "warning": "", "mocked": False, "skipped": False,
        }
        if nid in result.node_issues:
            node_outputs[nid]["issue"] = result.node_issues[nid]
    # 在获得写锁之前完成大型结果的摘要计算。终态以数据库接受的取消请求为准。
    snapshot = build_snapshot(result.output) if result.output is not None else None
    if settle_run(db, run, error=bool(result.error), cancelled=result.cancelled):
        # L2：被用户取消——落终态 cancelled，返回 200（不是执行失败，编辑器不弹错误）
        record_run(
            db,
            run=run,
            flow_id=flow_id,
            version="draft",
            source="debug",
            status="cancelled",
            duration_ms=result.duration_ms,
            error=result.error if result.cancelled and result.error else "运行已取消",
            params_keys=list((body.params or {}).keys()),
            params=body.params or None,
            output=result.output,
            result_snapshot=snapshot,
            node_outputs=node_outputs,
            node_sqls=result.node_sqls or None,
            node_durations=result.node_durations or None,
        )
        logger.info(
            "debug run cancelled flow_id=%s user=%s run_id=%s duration_ms=%s",
            flow_id, user.username, run.id, result.duration_ms,
        )
        return {
            "run_id": run.id,
            "output": result.output,
            "outputs": {nid: out for nid, out in result.outputs.items()},
            "duration_ms": result.duration_ms,
            "node_outputs": node_outputs,
            "node_status": result.node_status,
            "node_errors": result.node_errors,
            "status": "cancelled",
        }
    # 试运行同样写入运行历史（status=error 也记录，方便排查）
    record_run(
        db,
        run=run,
        flow_id=flow_id,
        version="draft",
        source="debug",
        status="ok" if not result.error else "error",
        duration_ms=result.duration_ms,
        error=result.error or "",
        row_count=row_count(result.output),
        params_keys=list((body.params or {}).keys()),
        params=body.params or None,
        output=result.output,
        result_snapshot=snapshot,
        node_outputs=node_outputs,
        node_sqls=result.node_sqls or None,
        node_durations=result.node_durations or None,
        # S2：试运行同样打详情快照（脱敏入参 / 输出预览）
        request_params_masked=request_params_snapshot(body.params),
        output_preview=build_output_preview(result.output),
    )
    # P2-E：试运行也是一次「运行」动作，落改动记录（status=error 同记）
    record_change(
        db, actor=user, entity=flow, action="run", entity_type="flow",
        summary=f"{user.nickname or user.username} 试运行了 流程《{flow.name}》"
        f"（{'成功' if not result.error else '失败'}）",
        org_id=resource_org_id(flow),
    )
    db.commit()  # record_run 已自行提交，改动记录行需单独落库（不改变原响应）
    # K2：执行失败不再抛 400——200 返回 error 原文 + 节点级状态（node_status/node_errors），
    # 前端据此给失败节点着色并露出「AI 分析」入口（Run13 节点着色因 400 一直是死代码，本处激活）。
    if result.error:
        logger.warning(
            "debug run end flow_id=%s user=%s status=error duration_ms=%s failed_nodes=%s",
            flow_id,
            user.username,
            result.duration_ms,
            len(result.node_errors),
        )
    else:
        logger.info(
            "debug run end flow_id=%s user=%s status=ok duration_ms=%s rows=%s",
            flow_id,
            user.username,
            result.duration_ms,
            row_count(result.output),
        )
    return {
        "run_id": run.id,
        "output": result.output,
        "outputs": {nid: out for nid, out in result.outputs.items()},
        "duration_ms": result.duration_ms,
        "node_outputs": node_outputs,
        "node_status": result.node_status,
        "node_errors": result.node_errors,
        "node_durations": result.node_durations,
        "error": result.error or None,
    }


# ============ C2 流程导出 / 导入 / 只读分享 ============

EXPORT_FORMAT = "datasail-flow"
EXPORT_FORMAT_VERSION = 1


def _safe_filename(name: str) -> str:
    """文件名清洗：去掉路径分隔符与特殊字符，防止下载时被利用。"""
    return re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", name).strip("._") or "flow"


def _subflow_bindings(db: Session, user: User, pins: set[tuple[int, str]]) -> dict[str, str]:
    """流程包不含子流程历史。用归属和创建时间辨别同号异物，访问权另行验证。"""
    bindings: dict[str, str] = {}
    refs = sorted(pins)
    for start in range(0, len(refs), 250):
        query = db.query(
            Flow.id, Flow.owner_id, Flow.created_at, FlowVersion.version,
            FlowVersion.created_at.label("published_at"),
        ).select_from(Flow).join(FlowVersion, FlowVersion.flow_id == Flow.id).filter(
            Flow.deleted_at.is_(None),
            or_(*(and_(Flow.id == fid, FlowVersion.version == ver) for fid, ver in refs[start:start + 250])),
        )
        if not user.is_admin:
            query = query.filter(Flow.owner_id == user.id)
        for row in query:
            key = f"{row.id}:{row.version}"
            identity = f"{key}:{row.owner_id}:{row.created_at}:{row.published_at}"
            bindings[key] = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return bindings


@router.get("/{flow_id}/export")
def export_flow(
    flow_id: int,
    request: Request,
    include_assets: bool = Query(True, description="Run57-A：是否携带配套资产（测试用例/Webhook/调度），默认携带"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """导出完整流程包：DSL（含字段字典）+ 备注 + 版本说明，供跨环境迁移/备份。

    Run57-A：include_assets=true（默认）时追加 assets 段携带配套资产，与复制
    （duplicate include_*）语义对齐：
    - testcases：[{name, params, expected}]（last_pass/last_run_at 不随包——
      导入后为未运行态，副本从未跑过）；
    - webhook：{enabled, secret_configured, require_header_name, custom_headers}——
      token / 签名 secret / 校验头值绝不随包导出（防泄密），导入时重新生成；
      custom_headers 为调用方配置的出站头（与复制语义一致原样携带）；
    - schedules：[{name, version, cron, tz, params, enabled, max_retries,
      retry_delay_minutes, notify_on_failure, downstream_flow_id, description}]。
    审计 action=export 记录资产计数（不落任何 token/secret 明文）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    payload = {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "exported_at": now_utc().isoformat(),
        "exported_by": user.username,
        "flow": {
            "name": flow.name,
            "description": flow.description,
            "dsl": flow.dsl,  # 含 field_notes（字段字典）
            "tags": flow.tags,  # Run31-D：标签随导出包携带（导入时容错缺失/非法）
            "current_version": flow.current_version,
            "versions": [
                {"version": v.version, "created_at": v.created_at.isoformat() if v.created_at else None}
                for v in sorted(flow.versions, key=lambda x: x.version)
            ],
        },
    }
    pins = _pinned_refs(flow.dsl)
    if pins:
        payload["flow"]["subflow_bindings"] = _subflow_bindings(db, user, pins)
    asset_counts: dict[str, Any] = {"testcases": 0, "webhook": False, "schedules": 0}
    if include_assets:
        cases = (
            db.query(FlowTestCase)
            .filter(FlowTestCase.flow_id == flow.id)
            .order_by(FlowTestCase.id.asc())
            .all()
        )
        wh = flow.webhook
        scheds = (
            db.query(FlowSchedule)
            .filter(FlowSchedule.flow_id == flow.id)
            .order_by(FlowSchedule.id.asc())
            .all()
        )
        payload["assets"] = {
            "testcases": [
                {"name": c.name, "params": c.params or {}, "expected": c.expected}
                for c in cases
            ],
            # token/signing secret/校验头值不随包：secret_configured 仅记「有没有」，
            # 导入时据此重新生成；校验头值 Fernet 密文跨实例无意义，导入后需重配
            "webhook": (
                {
                    "enabled": wh.enabled,
                    "secret_configured": wh.secret_enc is not None,
                    "require_header_name": wh.require_header_name,
                    "custom_headers": dict(wh.custom_headers or {}),
                }
                if wh is not None
                else None
            ),
            "schedules": [
                {
                    "name": s.name,
                    "version": s.version,
                    "cron": s.cron,
                    "tz": (s.tz or "").strip() or DEFAULT_TZ,
                    "params": s.params or {},
                    "enabled": s.enabled,
                    "max_retries": s.max_retries,
                    "retry_delay_minutes": s.retry_delay_minutes,
                    "notify_on_failure": s.notify_on_failure,
                    "downstream_flow_id": s.downstream_flow_id,
                    "description": s.description or "",
                }
                for s in scheds
            ],
        }
        asset_counts = {
            "testcases": len(cases),
            "webhook": wh is not None,
            "schedules": len(scheds),
        }
    write_audit(
        db, user, "export", "flow", flow.id,
        {"name": flow.name, "include_assets": include_assets, **asset_counts},
        ip=client_ip(request),
    )
    db.commit()
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            # 中文文件名用 RFC 5987 filename*（HTTP 头只能 latin-1，直接放中文会炸）
            "Content-Disposition": (
                f"attachment; filename=\"flow.json\"; filename*=UTF-8''"
                f"{urllib.parse.quote(_safe_filename(flow.name))}"
            )
        },
    )


def _visible_datasources(db: Session, user: User) -> list[DataSource]:
    """用户可见的数据源：管理员全量，普通用户仅自己的。"""
    q = db.query(DataSource)
    if not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    return q.all()


def _unique_import_name(db: Session, user: User, base: str) -> str:
    """同 owner 命名空间内名称冲突自动加后缀：名称（导入）、名称（导入2）…

    H6：回收站里的流程不参与重名判定（不可见即不占名）。
    """
    q = db.query(Flow.name).filter(Flow.deleted_at.is_(None))
    if user.is_admin:
        names = {r[0] for r in q.all()}
    else:
        names = {r[0] for r in q.filter(Flow.owner_id == user.id).all()}
    if base not in names:
        return base
    candidates = [f"{base}（导入）"] + [f"{base}（导入{i}）" for i in range(2, 100)]
    for candidate in candidates:
        if candidate not in names:
            return candidate
    return f"{base}（导入{int(now_utc().timestamp())}）"


def _unique_case_name(base: str, used: set[str]) -> str:
    """用例名冲突加后缀（Run57-A）：同流程内重名时「（导入）」「（导入2）」…，
    与流程导入 _unique_import_name 同语义（used 含本批已导入名，避免批内自撞）。"""
    if base not in used:
        return base
    candidates = [f"{base}（导入）"] + [f"{base}（导入{i}）" for i in range(2, 100)]
    for candidate in candidates:
        if candidate not in used:
            return candidate
    return f"{base}（导入{int(now_utc().timestamp())}）"


def _restore_import_assets(data: dict, flow: Flow, db: Session, user: User, warnings: list[dict]) -> dict:
    """Run57-A：恢复导入包 assets 段（测试用例 / Webhook / 调度），返回各计数。

    与复制（duplicate include_*）语义对齐；旧导出包（无 assets 段）容错：
    直接返回零计数，不报错。
    - testcases：params/expected 深拷贝，owner 归导入者，名称冲突加「（导入）」
      后缀（与流程导入同语义），last_pass/last_run_at 重置为未运行态；
    - webhook：token 重新生成（只存哈希），签名 secret 按 secret_configured
      重新生成（Fernet 加密存储），校验头名称原样恢复但值不随包（Fernet 密文
      跨实例无意义）——值留空并追加警告提示导入后重配；custom_headers 原样继承；
    - schedules：配置整体恢复，owner 归导入者，next_run_at=None（新流程为草稿
      无已发布版本，调度休眠不触发，发布后编辑/启用即按 cron 重算——与复制
      及 create_schedule 可见性语义一致）；downstream_flow_id 仅保留指向
      「存在、未归档、导入者可见」且非新流程自身的流程，否则清空并记警告。
    """
    carried: dict[str, Any] = {"testcases": 0, "webhook": False, "schedules": 0}
    assets = data.get("assets")
    if not isinstance(assets, dict):
        return carried
    # ---------- 测试用例 ----------
    raw_cases = assets.get("testcases")
    if isinstance(raw_cases, list):
        used = {
            r[0]
            for r in db.query(FlowTestCase.name).filter(FlowTestCase.flow_id == flow.id).all()
        }
        for raw in raw_cases:
            if not isinstance(raw, dict):
                continue
            cname = str(raw.get("name") or "").strip()
            if not cname:
                continue
            cname = _unique_case_name(cname, used)
            used.add(cname)
            params = raw.get("params")
            if params is not None and not isinstance(params, dict):
                params = {}
            expected = raw.get("expected")
            db.add(FlowTestCase(
                flow_id=flow.id,
                name=cname,
                params=dict(params or {}),
                expected=_copy.deepcopy(expected) if expected is not None else None,
                last_pass=None,
                last_run_at=None,
                owner_id=user.id,
            ))
            carried["testcases"] += 1
    # ---------- Webhook ----------
    raw_wh = assets.get("webhook")
    if isinstance(raw_wh, dict):
        token = secrets.token_urlsafe(24)
        secret = secrets.token_urlsafe(32) if raw_wh.get("secret_configured") else None
        hdr_name = str(raw_wh.get("require_header_name") or "").strip() or None
        if hdr_name:
            warnings.append({
                "node_id": "",
                "message": "Webhook 校验请求头值不随包迁移，请导入后在 Webhook 配置中重新设置",
            })
        custom_headers = raw_wh.get("custom_headers")
        db.add(FlowWebhook(
            flow_id=flow.id,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            token_prefix=token[:8],
            enabled=bool(raw_wh.get("enabled", True)),
            consecutive_failures=0,
            created_by=user.id,
            secret_enc=encrypt_secret(secret) if secret else None,
            secret_prefix=secret[:6] if secret else None,
            secret_created_at=_now() if secret else None,
            require_header_name=hdr_name,
            require_header_value_enc=None,  # 值不随包：导入后重配
            custom_headers=dict(custom_headers) if isinstance(custom_headers, dict) else None,
        ))
        carried["webhook"] = True
    # ---------- 调度 ----------
    raw_scheds = assets.get("schedules")
    if isinstance(raw_scheds, list):
        cleared_links = 0
        for raw in raw_scheds:
            if not isinstance(raw, dict):
                continue
            cron = str(raw.get("cron") or "").strip()
            if not cron:
                continue  # 坏数据跳过，不阻断整体导入
            downstream = raw.get("downstream_flow_id")
            if isinstance(downstream, int) and downstream != flow.id:
                target = db.get(Flow, downstream)
                if (
                    target is None or target.deleted_at is not None
                    or target.archived or not can_access(user, target)
                ):
                    downstream = None
                    cleared_links += 1
            else:
                downstream = None
            raw_params = raw.get("params")
            db.add(FlowSchedule(
                name=str(raw.get("name") or "").strip() or "未命名调度",
                flow_id=flow.id,
                version=str(raw.get("version") or flow.current_version or ""),
                cron=cron,
                tz=str(raw.get("tz") or "").strip() or DEFAULT_TZ,
                params=dict(raw_params) if isinstance(raw_params, dict) else {},
                enabled=bool(raw.get("enabled", True)),
                next_run_at=None,  # 草稿流程无已发布版本：休眠，发布后编辑/启用生效
                max_retries=int(raw.get("max_retries") or 0),
                retry_delay_minutes=int(raw.get("retry_delay_minutes") or 5),
                retries_used=0,
                consecutive_failures=0,
                notify_on_failure=bool(raw.get("notify_on_failure", True)),
                downstream_flow_id=downstream,
                skip_next_run=False,
                description=str(raw.get("description") or "")[:512],
                owner_id=user.id,
            ))
            carried["schedules"] += 1
        if cleared_links:
            warnings.append({
                "node_id": "",
                "message": f"{cleared_links} 条调度下游链已清除（目标流程不存在、已归档或不可见）",
            })
    return carried


def _extract_import_package(data: dict) -> tuple[str, str, dict, list[str]]:
    """从导入文件解析 (name, description, dsl, tags)。

    兼容三种形态：完整导出包（format=datasail-flow）/ 分享视图载荷
    （{name, description, dsl}）/ 裸 DSL（{nodes, edges}）。
    Run31-D：tags 容错提取——缺失 / 非列表 / 含非字符串元素一律回落 []（旧包兼容）；
    字符串列表按 _norm_tags 规范化（trim/空过滤/去重，与创建接口同规则）。
    """
    if not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="导入文件不是有效的 JSON 对象")
    dsl: Any = None
    name = ""
    description = ""
    tags: list[str] = []
    if data.get("format") == EXPORT_FORMAT:
        flow_data = data.get("flow")
        if not isinstance(flow_data, dict):
            raise HTTPException(status_code=422, detail="导出包缺少 flow 字段")
        dsl = flow_data.get("dsl")
        name = str(flow_data.get("name") or "").strip()
        description = str(flow_data.get("description") or "")
        raw_tags = flow_data.get("tags")
        if isinstance(raw_tags, list) and all(isinstance(t, str) for t in raw_tags):
            tags = _norm_tags(raw_tags)
    elif isinstance(data.get("dsl"), dict):
        dsl = data["dsl"]
        name = str(data.get("name") or "").strip()
        description = str(data.get("description") or "")
        raw_tags = data.get("tags")
        if isinstance(raw_tags, list) and all(isinstance(t, str) for t in raw_tags):
            tags = _norm_tags(raw_tags)
    elif isinstance(data.get("nodes"), list):
        dsl = data
    if not isinstance(dsl, dict) or not isinstance(dsl.get("nodes"), list):
        raise HTTPException(status_code=422, detail="导入文件缺少 DSL（nodes/edges）")
    return name or "导入的流程", description, dsl, tags


def _parse_import_payload(raw: bytes) -> dict:
    """导入文件字节 → JSON 对象（两处导入端点共用，422 语义与旧版一致）。"""
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"导入文件不是有效的 JSON: {exc}") from exc


def _prepare_import(
    data: dict, db: Session, user: User, *, lock_pins: bool = False,
) -> tuple[str, str, dict, list[str], list[dict], dict]:
    """导入管线 1-4 步（Run38-D 提取，preview/import 共用，杜绝两处漂移）：
    解析 → 敏感键擦除 → 数据源引用重映射 → DSL 完整性校验 → 重名后缀预测。
    预览只读。正式导入时锁定引用的目标，返回 (最终名, description, dsl, tags, warnings, 原始dsl)。"""
    name, description, dsl, tags = _extract_import_package(data)
    orig_dsl = dsl
    # 1) 敏感键擦除（防凭据随导入文件进入系统）
    dsl, warnings = sanitize_for_import(dsl)
    # 2) 数据源引用重映射：仅保留导入者可见的数据源
    visible = {ds.id for ds in _visible_datasources(db, user)}
    dsl, ds_warnings = remap_datasource_refs(dsl, visible)
    warnings.extend(ds_warnings)
    # 3) DSL 完整性校验（拓扑/环/join 引用 + SQL 只读）
    model = _dsl_to_flow(
        Flow(id=0, name=name, owner_id=user.id), dsl, db=db, user=user, lock_pins=lock_pins,
    )
    pins = _pinned_refs(dsl)
    if pins:
        package = data["flow"] if data.get("format") == EXPORT_FORMAT else {}
        original = package.get("subflow_bindings")
        local = _subflow_bindings(db, user, pins)
        if not isinstance(original, dict) or len(local) != len(pins) or any(
            original.get(key) != digest for key, digest in local.items()
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "无法确认固定子流程与当前实例的版本一致，已停止导入。"
                    "请在编辑器中重新选择本地子流程和版本，或从原实例导出包含子流程的完整备份。"
                ),
            )
    for node in model.nodes:
        if node.type == "subflow":
            cfg = SubflowConfig(**node.config)
            warnings.append({
                "node_id": node.id,
                "message": (
                    f"子流程将连接本地流程 #{cfg.target_flow_id}（{cfg.target_version or '草稿'}）。"
                    "跨实例迁移请使用包含子流程的完整备份。"
                ),
            })
    # 4) 名称冲突自动加后缀（只读查询，预览即预测最终名）
    name = _unique_import_name(db, user, name)
    return name, description, dsl, tags, warnings, orig_dsl


def _ds_label(db: Session, ds_id: int) -> str:
    """数据源展示名：查库回退 #id（预览重映射明细用，找不到也给出可读引用）。"""
    ds = db.get(DataSource, ds_id)
    return f"数据源「{ds.name}」(#{ds_id})" if ds else f"数据源 #{ds_id}"


def _datasource_remap_details(orig_dsl: dict, new_dsl: dict, db: Session) -> list[dict]:
    """对比重映射前后的 sql_source 引用，输出 [{from, to}] 明细。

    from = 原引用展示名；to = 保留目标名或「（已跳过）」（引用被重置为空）。
    节点初始即无引用（datasource_id 为空）不列入——没有变化就没有噪音。
    """
    orig_by_id = {n["id"]: n for n in orig_dsl.get("nodes", []) if isinstance(n, dict)}
    new_by_id = {n["id"]: n for n in new_dsl.get("nodes", []) if isinstance(n, dict)}
    remaps: list[dict] = []
    for node_id, node in orig_by_id.items():
        if node.get("type") != "sql_source":
            continue
        cfg = node.get("config") or {}
        ds_id = cfg.get("datasource_id")
        if ds_id is None:
            continue
        new_cfg = (new_by_id.get(node_id) or {}).get("config") or {}
        target = new_cfg.get("datasource_id")
        remaps.append({
            "from": _ds_label(db, ds_id),
            "to": _ds_label(db, target) if target is not None else "（已跳过）",
        })
    return remaps


@router.post("/import", status_code=201)
async def import_flow(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """导入流程包：校验 DSL 完整性 → 脱敏（敏感键 + 不可见数据源引用）
    → 创建新流程（名称冲突自动加后缀，owner 为导入者）。

    Run57-A：包内含 assets 段时同步恢复配套资产（测试用例 / Webhook / 调度，
    语义与复制对齐，详见 _restore_import_assets）；旧包无 assets 段容错导入
    零报错。审计 detail 记录各资产计数（token/secret 明文绝不落审计）。
    """
    data = _parse_import_payload(await file.read())

    name, description, dsl, tags, warnings, _ = _prepare_import(data, db, user, lock_pins=True)

    flow = Flow(name=name, description=description, dsl=dsl, tags=tags, owner_id=user.id)
    db.add(flow)
    db.flush()
    assets_restored = _restore_import_assets(data, flow, db, user, warnings)
    write_audit(
        db, user, "import", "flow", flow.id,
        {"name": flow.name, "warnings": len(warnings), **assets_restored},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(flow)
    return {"flow": FlowOut.model_validate(flow), "warnings": warnings, "assets": assets_restored}


@router.post("/import/preview")
async def preview_import(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """导入预览（dry-run，Run38-D）：与 import 共用同一解析/脱敏/重映射/校验管线，
    但不落库、不写审计、零副作用。返回最终名（含重名后缀预测）、描述、节点数、
    标签、完整警告列表与数据源重映射明细，供前端「确认导入」前展示。"""
    data = _parse_import_payload(await file.read())

    name, description, dsl, tags, warnings, orig_dsl = _prepare_import(data, db, user)
    return {
        "name": name,
        "description": description,
        "node_count": len(dsl.get("nodes", [])),
        "tags": tags,
        "warnings": warnings,
        "datasource_remaps": _datasource_remap_details(orig_dsl, dsl, db),
    }


@router.post("/{flow_id}/share")
def share_flow(
    flow_id: int,
    request: Request,
    body: ShareCreate | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """生成只读分享链接：默认 7 天过期，body.expires_days 可选（1/7/30/90/365 天或 null=长期有效），
    body.access_code 可选访问码（≤32 字符，空白/缺省 = 不设；明文不落库，只存 sha256）。
    Run52-C：body.password 可选访问密码（4-128 字符，空白/缺省 = 不设；明文不落库，
    只存 PBKDF2 哈希——公开页需先过 POST /share/{token}/verify 才能查看）。

    已有分享则直接替换（旧链接立即失效）。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    renewed = flow.share is not None
    # 有效期解析：body 缺失 / 未携带 expires_days → 缺省 7 天（向后兼容旧客户端）；
    # 显式 null / 0 → 长期有效（expires_at=None，is_expired 已按 None 处理）；白名单外 → 422
    if body is None or "expires_days" not in body.model_fields_set:
        expires_days = SHARE_DEFAULT_DAYS
    else:
        expires_days = body.expires_days
    try:
        validate_expires_days(expires_days)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    expires_at = None if (expires_days is None or expires_days == 0) else default_expiry(expires_days)
    # Run30-E 访问码：schema 已把空白归一为 None；非 None 才落 hash
    access_code = body.access_code if body is not None else None
    access_code_hash = hash_access_code(access_code) if access_code else None
    # Run52-C 访问密码：schema 已校验 4-128 并归一空白为 None；非 None 才落 PBKDF2 哈希
    password = body.password if body is not None else None
    password_hash = hash_password(password) if password else None
    token, prefix, token_hash = make_share_token()
    # 每个流程同时只保留一个分享：重发即撤销旧链接
    if flow.share:
        db.delete(flow.share)
        db.flush()
    db.add(FlowShare(
        flow_id=flow.id,
        token_hash=token_hash,
        token_prefix=prefix,
        expires_at=expires_at,
        created_by=user.id,
        access_code_hash=access_code_hash,
        password_hash=password_hash,
    ))
    write_audit(
        db, user, "share_create", "flow_share", flow.id,
        {"name": flow.name, "renewed": renewed, "expires_days": expires_days,
         "access_code_set": access_code_hash is not None,
         # Run52-C：只记布尔不记值（明文/哈希均不落审计）
         "password_set": password_hash is not None}, ip=client_ip(request),
    )
    record_change(
        db, actor=user, entity=flow, action="share", entity_type="flow",
        summary=f"{user.nickname or user.username} 分享了 流程《{flow.name}》"
        f"（{'重发' if renewed else '新链接'}，"
        f"{'长期有效' if expires_at is None else str(expires_days) + ' 天有效'}）",
    )
    db.commit()
    share = db.query(FlowShare).filter(FlowShare.flow_id == flow.id).one()
    return {
        "token": token,
        "url": f"/share/{token}",
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "has_access_code": share.access_code_hash is not None,
        # Run52-C：是否已设置访问密码（不回传 hash/明文，仅布尔）
        "has_password": share.password_hash is not None,
    }


@router.get("/{flow_id}/share")
def get_share_info(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """当前分享状态（不含 token 明文，仅前缀与有效期）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    share = flow.share
    if not share:
        raise HTTPException(status_code=404, detail="尚未生成分享链接")
    return {
        "url": f"/share/{share.token_prefix}…",  # 仅展示前缀，完整链接需重新生成
        "token_prefix": share.token_prefix,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        # Run29-D 访问统计：该分享链接被成功查看的次数（创建/重发后归 0）
        "view_count": share.view_count or 0,
        # Run37-D 最后访问时间：NULL = 从未被成功查看
        "last_viewed_at": share.last_viewed_at.isoformat() if share.last_viewed_at else None,
        # Run30-E 访问码保护：是否已设置访问码（不回传 hash/明文，仅布尔）
        "has_access_code": share.access_code_hash is not None,
        # Run52-C 密码保护：是否已设置访问密码（不回传 hash/明文，仅布尔）
        "has_password": share.password_hash is not None,
    }


@router.patch("/{flow_id}/share")
def edit_share(
    flow_id: int,
    request: Request,
    body: SharePatch | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """编辑分享访问码/密码（Run30-E / Run52-C）：token 不变、不重发链接。

    access_code 字段缺省 = 不修改既有码；显式空串/空白 = 清除；非空 ≤32 字符 = 设置。
    Run52-C：password 字段缺省 = 不修改既有密码；显式空串/空白 = 清除；非空 4-128 字符 = 设置
    （明文不落库，只存 PBKDF2 哈希，审计只记 password_set 布尔）。
    body 整体缺省（旧客户端 PATCH 无 body）→ 仅返回当前状态，不报错。
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    share = flow.share
    if not share:
        raise HTTPException(status_code=404, detail="尚未生成分享链接")
    if body is not None and "access_code" in body.model_fields_set:
        new_hash = hash_access_code(body.access_code) if body.access_code else None
        share.access_code_hash = new_hash
        write_audit(
            db, user, "share_edit_access_code", "flow_share", flow.id,
            {"name": flow.name, "access_code_set": new_hash is not None}, ip=client_ip(request),
        )
        db.commit()
    # Run52-C：password 独立编辑（与 access_code 同一语义，可同请求一并修改）
    if body is not None and "password" in body.model_fields_set:
        new_pw_hash = hash_password(body.password) if body.password else None
        share.password_hash = new_pw_hash
        write_audit(
            db, user, "share_edit_password", "flow_share", flow.id,
            {"name": flow.name, "password_set": new_pw_hash is not None}, ip=client_ip(request),
        )
        db.commit()
    return {
        "url": f"/share/{share.token_prefix}…",
        "token_prefix": share.token_prefix,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        "view_count": share.view_count or 0,
        # Run37-D 最后访问时间：NULL = 从未被成功查看
        "last_viewed_at": share.last_viewed_at.isoformat() if share.last_viewed_at else None,
        "has_access_code": share.access_code_hash is not None,
        # Run52-C 密码保护：是否已设置访问密码（不回传 hash/明文，仅布尔）
        "has_password": share.password_hash is not None,
    }


@router.delete("/{flow_id}/share", status_code=204)
def revoke_share(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """撤销分享：token 立即失效（幂等，无分享也返回 204）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    had_share = flow.share is not None
    revoke_flow_share(db, flow, user, client_ip(request))
    if had_share:
        # P2-E：确有分享被撤销才记改动记录（revoke_flow_share 幂等语义保持）
        record_change(
            db, actor=user, entity=flow, action="share", entity_type="flow",
            summary=f"{user.nickname or user.username} 撤销了 流程《{flow.name}》的分享链接",
        )
        db.commit()


# ============ Run 13：字段字典自动提取 ============

# SELECT 子句里的字段名（含聚合函数包裹、别名 as、反引号/引号包裹）
_SELECT_FIELD_RE = re.compile(
    r"""([A-Za-z_][A-Za-z0-9_.]*\s*\([^)]*\)|[A-Za-z_][A-Za-z0-9_.]*|\*)\s*(?:as\s+([A-Za-z_][A-Za-z0-9_]*))?""",
    re.IGNORECASE,
)


def _strip_quotes(s: str) -> str:
    return s.strip("`\"'[]").strip()


@router.post("/{flow_id}/extract-fields")
def extract_fields(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """从 DSL 正则扫描提取候选字段：SQL SELECT 列 / transform 输出 / 表达式 as 名。

    返回 {fields: [{name, source, node_label}]}，供前端「字段字典」一键合并。
    扫描规则（保守策略，宁缺勿滥）：
    - sql_source：SELECT ... FROM 之间的列（含聚合函数与 as 别名）
    - output：fields[].field / as
    - transform/script：map fields、compute/script expressions 的 as
    - join：右侧输出字段（left 表 + right 表去重键）
    """
    flow = get_owned_or_404(db, Flow, flow_id, user)
    dsl = flow.dsl or {}
    fields: list[dict] = []
    seen: set[tuple[str, str]] = set()  # (name, source)

    def add(name: str, source: str, node_label: str = "") -> None:
        name = _strip_quotes(str(name))
        if not name or name == "*":
            return
        key = (name, source)
        if key in seen:
            return
        seen.add(key)
        fields.append({"name": name, "source": source, "node_label": node_label})

    for n in dsl.get("nodes", []):
        ntype = n.get("type", "")
        cfg = n.get("config") or {}
        label = n.get("label") or n.get("id") or ""
        if ntype == "sql_source":
            sql = str(cfg.get("sql") or "")
            m = re.search(r"\bselect\b(.*?)\bfrom\b", sql, re.IGNORECASE | re.DOTALL)
            if m:
                select_part = m.group(1)
                # 去掉子查询与括号内容（简化），再按逗号切分
                select_part = re.sub(r"\([^)]*\)", "", select_part)
                for part in select_part.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    fm = _SELECT_FIELD_RE.match(part)
                    if fm:
                        alias = fm.group(2)
                        expr = fm.group(1) or ""
                        # 函数包裹：取函数内的第一个裸标识符
                        inner = re.search(r"\(([^)]*)\)", expr)
                        if alias:
                            add(alias, "sql 别名", label)
                        elif expr.startswith("count("):
                            add(f"count_{_strip_quotes(inner.group(1)) if inner else ''}", "sql 聚合", label)
                        elif expr.startswith(("sum(", "avg(", "min(", "max(")):
                            add(f"{expr.split('(')[0].lower()}_{_strip_quotes(inner.group(1)) if inner else ''}", "sql 聚合", label)
                        elif inner:
                            add(_strip_quotes(inner.group(1)), "sql 函数参数", label)
                        else:
                            add(_strip_quotes(expr), "sql 字段", label)
        elif ntype == "output":
            for f in cfg.get("fields") or []:
                add(f.get("as") or f.get("field") or "", "输出字段", label)
        elif ntype == "transform":
            for f in cfg.get("fields") or []:
                add(f.get("as") or f.get("field") or "", "映射输出", label)
            for e in cfg.get("expressions") or []:
                add(e.get("as") or "", "计算输出", label)
        elif ntype == "script":
            for e in cfg.get("expressions") or []:
                add(e.get("as") or "", "脚本输出", label)
        elif ntype == "join":
            for f in cfg.get("right_fields") or []:
                add(f.get("as") or f.get("field") or "", "连接输出", label)

    # 去重（不同来源保留第一个）
    by_name: dict[str, dict] = {}
    for f in fields:
        if f["name"] not in by_name:
            by_name[f["name"]] = f
    return {"fields": list(by_name.values())}
