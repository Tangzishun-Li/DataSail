"""API Key 管理：作用域（绑定流程）、过期、限流。审计只记名称不落 Key 明文。"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import ApiKey, Flow, FlowRun, User
from ..schemas import (
    ApiKeyBatchRequest,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    ApiKeyRunItem,
    ApiKeyRunList,
    ApiKeyUpdate,
    ApiKeyUsage,
    ApiKeyUsageDaily,
)
from ..security import generate_api_key
from ..services.change_log import diff_dicts, record_change
from .deps import (
    can_access,
    get_current_user,
    get_owned_or_404,
    org_ids_of,
    resolve_org_id,
)

router = APIRouter(prefix="/api/apikeys", tags=["apikeys"])
# Run23-E：批量操作按需求文档挂在 /api/keys 前缀（与 /api/apikeys 单条端点并存）
batch_router = APIRouter(prefix="/api/keys", tags=["apikeys"])

# 日期口径与 stats 模块一致：Asia/Shanghai 自然日（created_at 落库为 UTC naive）
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _day_bucket(dt: datetime) -> date:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SHANGHAI).date()


def _key_secret(raw: str) -> tuple[str, str]:
    """密钥体 → (sha256 哈希, 前 10 位前缀)。create / rotate 共用同一套生成逻辑。"""
    return hashlib.sha256(raw.encode()).hexdigest(), raw[:10]


def _issue_key_record(
    db: Session,
    *,
    name: str,
    flow_id: int | None,
    flow_ids: list[int] | None,
    expires_at,
    rate_limit_per_minute: int,
    owner_id: int,
    allow_ips: list[str] | None = None,
    org_id: int | None = None,
) -> tuple[ApiKey, str]:
    """生成新密钥体并构造 ApiKey 记录（明文仅本次返回，落库只存 sha256 哈希）。

    orgspace P2-F：org_id 缺省 None（个人空间），组织上下文由调用方解析后传入。
    """
    raw = generate_api_key()
    key_hash, key_prefix = _key_secret(raw)
    api_key = ApiKey(
        name=name,
        key_hash=key_hash,
        key_prefix=key_prefix,
        flow_id=flow_id,
        flow_ids=flow_ids or [],
        expires_at=expires_at,
        rate_limit_per_minute=rate_limit_per_minute,
        owner_id=owner_id,
        allow_ips=allow_ips if allow_ips is not None else [],
        org_id=org_id,
    )
    db.add(api_key)
    db.flush()
    return api_key, raw


def _check_flow_ids_owned(db: Session, flow_ids: list[int], user: User) -> None:
    """Run35-D：白名单内的每个流程必须在自己可见范围内（管理员全量），否则 404 不泄露存在性。"""
    for fid in flow_ids:
        get_owned_or_404(db, Flow, fid, user)


def _visible_keys(db: Session, user: User, x_org_id: str):
    org_id = resolve_org_id(x_org_id, db, user)
    q = db.query(ApiKey)
    if not user.is_admin:
        if org_id is not None:
            my_orgs = org_ids_of(db, user)
            q = q.filter(
                or_(
                    ApiKey.org_id.in_(my_orgs),
                    and_(ApiKey.org_id.is_(None), ApiKey.owner_id == user.id),
                )
            )
        else:
            q = q.filter(ApiKey.owner_id == user.id)
    return q


@router.get("/summary")
def key_summary(
    x_org_id: str = Header(default=""), db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """到期提醒按服务端当前时间计算，只统计尚有效且已启用的 Key。"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    expiring = and_(ApiKey.enabled.is_(True), ApiKey.expires_at.between(now, now + timedelta(days=7)))
    total, soon = _visible_keys(db, user, x_org_id).with_entities(
        func.count(ApiKey.id), func.count(case((expiring, 1))),
    ).one()
    return {"total": total, "expiring": soon}


@router.get("/choices")
def key_choices(
    x_org_id: str = Header(default=""), db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    rows = _visible_keys(db, user, x_org_id).with_entities(ApiKey.id, ApiKey.name).order_by(ApiKey.id.desc())
    return [{"id": key_id, "name": name} for key_id, name in rows]


@router.get("", response_model=list[ApiKeyOut])
def list_api_keys(
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """orgspace P2-D：带 X-Org-Id 头时返回「组织资源集 ∪ 个人资源集」
    （场景 4：共享 API Key 给组织）；不带头存量行为不变。伪造/非成员头 404。"""
    q = _visible_keys(db, user, x_org_id)
    return q.order_by(ApiKey.id.desc()).all()


@router.get("/usage", response_model=list[ApiKeyUsage])
def api_key_usage(
    days: int = 30,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run24-C：每个 Key 的调用量统计（总次数 / 成功 / 失败 / 限流 / 近 7 天趋势 / 首次调用）。

    聚合口径与 stats 模块一致：flow_runs 按 api_key_id 归属（api_key_id 非空即
    Key 鉴权的开放端口调用），days 为统计窗口（近 N 天，默认 30，1~365）；
    daily 固定为最近 7 个自然日（Asia/Shanghai，无数据日期补 0）。
    首次调用时间为该 Key 全历史最早一次（窗口外也计入）。
    权限：管理员全量，普通用户仅本人 Key；无调用记录的 Key 返回全 0。
    """
    if days < 1 or days > 365:
        raise HTTPException(status_code=400, detail=f"days 需在 1~365 之间（收到 {days}）")

    keys_q = db.query(ApiKey)
    if not user.is_admin:
        keys_q = keys_q.filter(ApiKey.owner_id == user.id)
    visible = keys_q.all()
    visible_ids = {k.id for k in visible}

    now_utc = datetime.now(timezone.utc)
    # SQLite 列存 naive UTC：取 UTC 口径的宽松下限（同 stats.py），避免 tz 比较
    start_naive = now_utc.replace(tzinfo=None) - timedelta(days=days)
    rows = (
        db.query(FlowRun.api_key_id, FlowRun.status, FlowRun.created_at)
        .filter(FlowRun.api_key_id.isnot(None), FlowRun.created_at >= start_naive)
        .all()
    )
    today_sh = _day_bucket(now_utc)
    window7_start = today_sh - timedelta(days=6)

    totals: dict[int, Counter] = defaultdict(Counter)
    daily: dict[int, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    for kid, status, created_at in rows:
        if kid not in visible_ids:
            continue  # 越权隔离：普通用户不泄露他人 Key 的调用量
        totals[kid][status or ""] += 1
        d = _day_bucket(created_at)
        if d >= window7_start:
            daily[kid][d] += 1

    # 首次调用时间（全历史，不受 days 窗口限制）
    first_map: dict[int, datetime] = {}
    if visible_ids:
        first_rows = (
            db.query(FlowRun.api_key_id, func.min(FlowRun.created_at))
            .filter(FlowRun.api_key_id.isnot(None))
            .group_by(FlowRun.api_key_id)
            .all()
        )
        first_map = {kid: min_dt for kid, min_dt in first_rows}

    result: list[ApiKeyUsage] = []
    for k in sorted(visible, key=lambda x: x.id):
        c = totals[k.id]
        result.append(
            ApiKeyUsage(
                api_key_id=k.id,
                total=sum(c.values()),
                success=c.get("ok", 0),
                failed=c.get("error", 0),
                rate_limited=c.get("rate_limited", 0),
                first_used_at=first_map.get(k.id),
                daily=[
                    ApiKeyUsageDaily(
                        date=(window7_start + timedelta(days=i)).isoformat(),
                        total=daily[k.id].get(window7_start + timedelta(days=i), 0),
                    )
                    for i in range(7)
                ],
            )
        )
    return result


@router.get("/{key_id}/runs", response_model=ApiKeyRunList)
def api_key_runs(
    key_id: int,
    status: str | None = Query(
        default=None, description="ok / error / rate_limited / running / cancelled 精确过滤"
    ),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run28-B：某 Key 的调用明细（单次调用记录分页下钻）。

    数据源 = flow_runs 按 api_key_id 归属（api_key_id 非空即 Key 鉴权的开放
    端口调用，与 /usage 聚合口径一致）；归属校验复用 get_owned_or_404
    （管理员全量、普通用户仅本人 Key，不存在/越权统一 404 不泄露存在性）；
    分页 limit/offset 与 runs.py list_runs 同风格（新→旧，默认 50 上限 500）；
    status 可选精确过滤。flow_name 一次 outerjoin 取出，避免逐行懒加载（N+1），
    流程已删除的孤儿行返回空名（与 list_runs 一致）。
    """
    get_owned_or_404(db, ApiKey, key_id, user)
    q = (
        db.query(FlowRun, Flow.name)
        .outerjoin(Flow, Flow.id == FlowRun.flow_id)
        .filter(FlowRun.api_key_id == key_id)
    )
    if status:
        q = q.filter(FlowRun.status == status)
    total = q.count()
    items = q.order_by(FlowRun.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [
            ApiKeyRunItem(
                run_id=r.id,
                created_at=r.created_at,
                flow_id=r.flow_id,
                flow_name=name if name is not None else (r.flow.name if r.flow else ""),
                version=r.version,
                status=r.status,
                duration_ms=r.duration_ms,
                row_count=r.row_count,
                error=r.error,
            )
            for r, name in items
        ],
        "total": total,
    }


@router.post("", response_model=ApiKeyCreated, status_code=201)
def create_api_key(
    body: ApiKeyCreate,
    request: Request,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # orgspace P2-F：带 X-Org-Id 头创建即落组织归属；不带头 NULL 个人空间存量不变
    org_id = resolve_org_id(x_org_id, db, user)
    from .flows import org_write_role_or_403

    org_write_role_or_403(db, user, org_id)
    if body.flow_id is not None:
        # 绑定的流程必须在自己的可见范围内（管理员全量）
        get_owned_or_404(db, Flow, body.flow_id, user)
    if body.flow_ids:
        # Run35-D：白名单内的每个流程同样必须在可见范围内
        _check_flow_ids_owned(db, body.flow_ids, user)
    api_key, raw = _issue_key_record(
        db,
        name=body.name,
        flow_id=body.flow_id,
        flow_ids=body.flow_ids,
        expires_at=body.expires_at,
        rate_limit_per_minute=body.rate_limit_per_minute,
        owner_id=user.id,
        allow_ips=body.allow_ips,
        org_id=org_id,
    )
    # 只记名称/作用域，Key 明文绝不落审计
    write_audit(
        db, user, "create", "api_key", api_key.id,
        {"name": api_key.name, "flow_id": api_key.flow_id, "flow_ids": api_key.flow_ids}, ip=client_ip(request),
    )
    record_change(db, actor=user, entity=api_key, action="create", entity_type="api_key")
    db.commit()
    db.refresh(api_key)
    return ApiKeyCreated(**ApiKeyOut.model_validate(api_key).model_dump(), key=raw)


@router.post("/{key_id}/rotate", response_model=ApiKeyCreated)
def rotate_api_key(
    key_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """轮换 API Key（O7）：同一条记录换新密钥体，旧密钥体立即失效（哈希已更新）。

    保留 name/flow_id/rate_limit_per_minute/expires_at/enabled 全部元数据与
    id / created_at / last_used_at（审计连续性）；被禁用的 Key 也可轮换
    （轮换 ≠ 启用）。响应与 POST 创建同构，新明文仅此一次返回。
    """
    api_key = get_owned_or_404(db, ApiKey, key_id, user)
    raw = generate_api_key()
    api_key.key_hash, api_key.key_prefix = _key_secret(raw)
    # 只记名称/作用域，Key 明文绝不落审计
    write_audit(
        db, user, "rotate", "api_key", api_key.id,
        {"name": api_key.name, "flow_id": api_key.flow_id, "flow_ids": api_key.flow_ids}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(api_key)
    return ApiKeyCreated(**ApiKeyOut.model_validate(api_key).model_dump(), key=raw)


@router.patch("/{key_id}", response_model=ApiKeyOut)
def patch_api_key(
    key_id: int,
    request: Request,
    enabled: bool | None = None,
    body: ApiKeyUpdate | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """编辑 API Key：`?enabled=` 启停（旧用法），或 JSON body 修改 名称/作用域/限流/过期。

    body 只应用显式提交的字段（exclude_unset）；expires_at 显式传 null 表示清除过期。
    """
    api_key = get_owned_or_404(db, ApiKey, key_id, user)
    if enabled is not None:
        api_key.enabled = enabled
        record_change(
            db, actor=user, entity=api_key, action="update", entity_type="api_key",
            summary=f"{user.nickname or user.username} {'启用' if enabled else '停用'}了 "
                    f"API Key《{api_key.name}》",
            diff={"enabled": [not enabled, enabled]},
        )
        write_audit(
            db, user, "enable" if enabled else "disable", "api_key", api_key.id,
            {"name": api_key.name}, ip=client_ip(request),
        )
    if body is not None:
        updates = body.model_dump(exclude_unset=True)
        # P2-E：字段级 diff（body 显式提交字段；密钥体不在此路径轮换）
        change_diff = diff_dicts({k: getattr(api_key, k, None) for k in updates}, updates)
        if updates.get("flow_id") is not None:
            # 绑定的流程必须在自己的可见范围内（管理员全量）
            get_owned_or_404(db, Flow, updates["flow_id"], user)
        if updates.get("flow_ids"):
            # Run35-D：白名单内的每个流程同样必须在可见范围内
            _check_flow_ids_owned(db, updates["flow_ids"], user)
        for field, value in updates.items():
            setattr(api_key, field, value)
        record_change(
            db, actor=user, entity=api_key, action="update", entity_type="api_key",
            diff=change_diff or None,
        )
        # Run35-D：作用域变更（flow_id / flow_ids 任一显式提交）落审计，含白名单明细
        if "flow_id" in updates or "flow_ids" in updates:
            write_audit(
                db, user, "update_scope", "api_key", api_key.id,
                {"name": api_key.name, "flow_id": api_key.flow_id, "flow_ids": api_key.flow_ids},
                ip=client_ip(request),
            )
    db.commit()
    db.refresh(api_key)
    return api_key


@router.delete("/{key_id}", status_code=204)
def delete_api_key(key_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    api_key = get_owned_or_404(db, ApiKey, key_id, user)
    name = api_key.name
    record_change(db, actor=user, entity=api_key, action="delete", entity_type="api_key")
    db.delete(api_key)
    write_audit(db, user, "delete", "api_key", api_key.id, {"name": name}, ip=client_ip(request))
    db.commit()


def _key_flow_refs(db: Session, key: ApiKey) -> list[dict]:
    """Run49-B：扫描 Key 的 flow_id / flow_ids 绑定，返回现有（未软删除）流程 [{id, name}]。

    作用域双轨（Run35-D）：白名单 flow_ids 优先，旧字段 flow_id 兼容并集去重；
    流程已软删除（回收站）或已物理删除的不计入（开放端口本就不可用，
    删除 Key 不产生新的失效面）；按流程 id 升序稳定输出。
    """
    ids: set[int] = set()
    if key.flow_id is not None:
        ids.add(key.flow_id)
    for fid in key.flow_ids or []:
        ids.add(fid)
    if not ids:
        return []
    flows = (
        db.query(Flow)
        .filter(Flow.id.in_(ids), Flow.deleted_at.is_(None))
        .order_by(Flow.id)
        .all()
    )
    return [{"id": f.id, "name": f.name} for f in flows]


# ---------- Run23-E 批量操作 ----------

def _batch_collect(db: Session, ids: list[int], user: User) -> tuple[list[ApiKey], int]:
    """逐条校验批量目标：管理员全量，普通用户仅本人 Key；不存在/越权/重复 id 跳过。

    返回 (可操作的 Key 列表, 跳过数)。不主动 commit，由调用方统一提交。
    """
    keys: list[ApiKey] = []
    skipped = 0
    seen: set[int] = set()
    for kid in ids:
        if kid in seen:
            continue  # 重复 id 不重复计数
        seen.add(kid)
        k = db.get(ApiKey, kid)
        if not k or not can_access(user, k):
            skipped += 1
            continue
        keys.append(k)
    return keys, skipped


@batch_router.get("/{key_id}/refs")
def api_key_refs(
    key_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run49-B 删除前引用查询：返回该 Key 绑定的流程 {flows: [{id, name}], total}。

    扫描作用域双轨（flow_id 旧单流程 + flow_ids 多流程白名单，Run35-D）的并集；
    归属隔离沿用 get_owned_or_404（管理员全量 / 普通用户仅本人 Key，
    不存在或越权统一 404）；已软删除流程不计入。前端删除确认弹窗打开时
    先查本端点，有绑定流程则红色警示「删除后以下流程的开放端口调用将失效」。
    """
    key = get_owned_or_404(db, ApiKey, key_id, user)
    refs = _key_flow_refs(db, key)
    return {"total": len(refs), "flows": refs}


@batch_router.post("/batch-delete")
def batch_delete_keys(
    body: ApiKeyBatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    include_flows: bool = Query(
        default=False,
        description="Run49-B：true 时响应附加 flows 汇总（key_id → 被删 Key 绑定流程列表），供前端删除后影响面提示",
    ),
):
    """批量删除 Key：越权/不存在跳过，返回 {updated: 0, deleted, skipped}。"""
    if not body.ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    keys, skipped = _batch_collect(db, body.ids, user)
    deleted = 0
    for k in keys:
        name = k.name
        db.delete(k)
        write_audit(
            db, user, "batch_delete_key", "api_key", k.id,
            {"name": name, "batch_size": len(body.ids)}, ip=client_ip(request),
        )
        deleted += 1
    db.commit()
    resp: dict = {"updated": 0, "deleted": deleted, "skipped": skipped}
    if include_flows:
        # 删除前的绑定快照：flush 后 ORM 仍可读（删的是 ApiKey 行，Flow 未动）
        resp["flows"] = {k.id: _key_flow_refs(db, k) for k in keys}
    return resp


@batch_router.post("/batch-toggle")
def batch_toggle_keys(
    body: ApiKeyBatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量启停 Key：enabled 必填，越权/不存在跳过，返回 {updated, deleted: 0, skipped}。

    已处于目标状态的 Key 计入 updated（不重复写审计）；实际翻转才落审计。
    """
    if not body.ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    if body.enabled is None:
        raise HTTPException(status_code=400, detail="batch-toggle 需要 enabled 参数")
    keys, skipped = _batch_collect(db, body.ids, user)
    updated = 0
    for k in keys:
        if k.enabled != body.enabled:
            k.enabled = body.enabled
            write_audit(
                db, user, "batch_toggle_key", "api_key", k.id,
                {"name": k.name, "enabled": body.enabled, "batch_size": len(body.ids)},
                ip=client_ip(request),
            )
        updated += 1
    db.commit()
    return {"updated": updated, "deleted": 0, "skipped": skipped}
