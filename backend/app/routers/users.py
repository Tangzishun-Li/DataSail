"""用户管理（仅管理员）：创建用户 / 重置密码 / 改角色 / 禁用启用 / 批量启停 /
强制下线（Run36-A：token 撤销）/ 删除 / CSV 导出（Run46-B）。审计不落密码。"""
from __future__ import annotations

import csv
import io
import logging
import secrets
from datetime import datetime
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..audit import RESOURCE_USER, client_ip, write_audit
from ..db import get_db
from ..models import (
    ApiKey,
    AuditLog,
    DataSource,
    FileAsset,
    Flow,
    FlowRun,
    FlowSchedule,
    FlowShare,
    FlowTestCase,
    FlowWebhook,
    Notification,
    User,
    UserSession,
)
from ..schemas import (
    BatchImportCreatedUser,
    BatchImportError,
    BatchImportRequest,
    BatchImportResponse,
    BatchUserIdsRequest,
    UserCreate,
    UserOut,
    UserPatch,
    UserTransferRequest,
)
from ..security import hash_password
from ..services.flow_links import flow_delete_blockers, lock_deletion_flows
from ..settings_store import validate_password
from .deps import require_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _=Depends(require_admin)):
    return db.query(User).order_by(User.id).all()


# ---------- Run46-B 用户列表导出 CSV（管理员账号盘点/审计） ----------

def _export_csv_stream(rows: list[User]) -> Iterator[str]:
    """用户行 → CSV 文本流：UTF-8 BOM + 表头先行，随后按 ~64KB 分块 yield。

    - BOM（\\ufeff）：Excel 打开中文不乱码（与 audit.py 审计导出同口径）；
    - role/enabled 用中文可读值（管理员/普通用户、启用/停用），方便盘点直读；
    - created_at/last_login_at 用 ISO 时间串（naive UTC），last_login_at 为空
      输出空串（从未登录），语义与列表页「从未登录」一致。
    """
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["username", "nickname", "role", "enabled", "created_at", "last_login_at"])
    yield "\ufeff" + buf.getvalue()
    buf.seek(0)
    buf.truncate(0)
    for u in rows:
        w.writerow(
            [
                u.username,
                u.nickname or "",
                "管理员" if u.is_admin else "普通用户",
                "启用" if u.is_active else "停用",
                u.created_at.isoformat() if u.created_at else "",
                u.last_login_at.isoformat() if u.last_login_at else "",
            ]
        )
        if buf.tell() > 64 * 1024:
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)
    if buf.tell():
        yield buf.getvalue()


@router.get("/export")
def export_users(
    request: Request,
    keyword: str = Query(default="", description="搜索词：用户名/昵称子串（大小写不敏感），与列表页搜索框同口径"),
    role: str = Query(default="", description="角色筛选：admin=仅管理员 / user=仅普通用户 / 空=全部"),
    status: str = Query(default="", description="状态筛选：active=仅启用 / disabled=仅停用 / 空=全部"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """用户列表 CSV 导出（仅管理员；Run46-B 账号盘点/审计）。

    - 列 username/nickname/role/enabled/created_at/last_login_at；
      last_login_at 直接用 User.last_login_at（W2 已落库：登录成功时更新，
      NULL=从未登录，无需回退 audit 表）；
    - 筛选参数与列表页前端筛选链一致（搜索 → 角色 → 状态，AND 叠加），
      不传即全量导出；排序与列表接口一致（id 升序）；
    - UTF-8 with BOM（utf-8-sig 语义），Excel 打开中文不乱码；
    - 审计留痕：action=user_export，detail 带导出条数 count；
    - 权限：非管理员 403（require_admin）。
    """
    q = db.query(User)
    kw = keyword.strip()
    if kw:
        like = f"%{kw}%"
        q = q.filter(or_(User.username.ilike(like), User.nickname.ilike(like)))
    if role == "admin":
        q = q.filter(User.is_admin.is_(True))
    elif role == "user":
        q = q.filter(User.is_admin.is_(False))
    if status == "active":
        q = q.filter(User.is_active.is_(True))
    elif status == "disabled":
        q = q.filter(User.is_active.is_(False))
    rows = q.order_by(User.id).all()

    write_audit(
        db, admin, "user_export", RESOURCE_USER, None,
        {"count": len(rows)}, ip=client_ip(request),
    )
    db.commit()

    headers = {
        "Content-Disposition": (
            f'attachment; filename="users_{datetime.now():%Y%m%d_%H%M%S}.csv"'
        ),
        "X-DataSail-Export-Rows": str(len(rows)),
    }
    return StreamingResponse(
        _export_csv_stream(rows),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="用户名不能为空")
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=409, detail="用户名已存在")
    # Run46-D：统一密码策略校验（最小长度 + 复杂度；schema 的 6 位是硬底，动态策略在此生效）
    err = validate_password(db, body.password)
    if err:
        raise HTTPException(status_code=422, detail=err)
    user = User(
        username=username,
        password_hash=hash_password(body.password),
        is_admin=body.is_admin,
    )
    db.add(user)
    db.flush()
    # 密码值不落审计：只记用户名与角色
    write_audit(
        db, admin, "create", "user", user.id,
        {"username": username, "is_admin": body.is_admin}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(user)
    return user


@router.patch("/{user_id}", response_model=UserOut)
def patch_user(
    user_id: int,
    body: UserPatch,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """重置密码 / 改角色 / 禁用启用。不可对自己降权或禁用（防止锁死系统）。"""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == admin.id and (body.is_admin is False or body.is_active is False):
        raise HTTPException(status_code=400, detail="不能对自己降权或禁用")
    changed: list[str] = []
    revoked_sessions = 0
    if body.password is not None:
        # Run46-D：统一密码策略校验（管理员选定的新密码同样受策略约束）
        err = validate_password(db, body.password)
        if err:
            raise HTTPException(status_code=422, detail=err)
        user.password_hash = hash_password(body.password)
        # Run48-C：管理员重置密码 = 强制失效该用户全部会话（token_version+1 +
        # 删全部会话行，与 revoke-sessions 同语义）——旧 JWT（含无 sid 旧格式）
        # 一律 401，被重置者必须用新密码重新登录；重置不清 must_change_password（O4）。
        user.token_version = (user.token_version or 0) + 1
        revoked_sessions = db.query(UserSession).filter(
            UserSession.user_id == user.id
        ).delete(synchronize_session=False)
        # O4：管理员重置密码【不】清强制改密标志——重置后的密码由管理员选定并传达，
        # 被重置者下次登录仍需自行改密，避免「管理员知晓的密码」长期有效。
        changed.append("password")
    if body.is_admin is not None:
        user.is_admin = body.is_admin
        changed.append("is_admin")
    if body.is_active is not None:
        user.is_active = body.is_active
        changed.append("is_active")
    # 密码只记「是否被重置」，值不落库；Run48-C：重置导致会话全失效时 detail 带
    # revoked_sessions 计数（与 me.py change_password 审计同口径）
    detail = {"username": user.username, "changed": changed}
    if "password" in changed:
        detail["revoked_sessions"] = revoked_sessions
    write_audit(
        db, admin, "update", "user", user.id,
        detail, ip=client_ip(request),
    )
    db.commit()
    db.refresh(user)
    return user


@router.post("/{user_id}/revoke-sessions")
def revoke_user_sessions(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run36-A 管理员强制下线：token_version +1，该用户全部已签发 JWT 立即失效。

    - 机制：users.token_version 递增；旧 token 的 tv claim 与 DB 版本不一致，
      get_current_user 统一 401（未过期也失效）；重新登录签发新版本 token 恢复；
    - 允许踢自己（管理员 token 泄露时自清全部会话后重新登录即可）；
    - 审计留痕：action=user_revoke_sessions，detail 带目标用户名与递增后版本；
    - 站内通知被踢用户（kind=system）：下次登录可见「账号会话已失效」。
    """
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    user.token_version = (user.token_version or 0) + 1
    new_version = user.token_version
    # Run41-A：token_version 全失效为兜底语义，会话行一并清空（本人「活跃会话」
    # 列表随之清空；被踢设备的旧 token 经 tv 校验即 401，无需再逐行校验 sid）
    db.query(UserSession).filter(UserSession.user_id == user.id).delete(
        synchronize_session=False
    )
    write_audit(
        db, admin, "user_revoke_sessions", "user", user.id,
        {"username": user.username, "token_version": new_version},
        ip=client_ip(request),
    )
    from ..notify import create_notification  # 惰性导入：notify 依赖 models/config，无环

    create_notification(
        db,
        user_id=user.id,
        kind="system",
        title="账号会话已失效",
        body="管理员已强制下线你的全部登录会话，请重新登录。如有疑问请联系管理员。",
    )
    db.commit()
    logger.info(
        "user sessions revoked user_id=%s username=%r by=%s token_version=%s",
        user_id, user.username, admin.username, new_version,
    )
    return {"ok": True, "token_version": new_version}


@router.post("/{user_id}/reset-2fa")
def reset_user_2fa(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run42-A 管理员清除两步验证：用户丢失验证器设备时的安全兜底通道。

    - 场景：用户手机丢失 / 验证器 App 重置 → 无法登录（自助解绑需当前验证码）
      → 管理员重置后恢复单步登录，用户重新登录后可自行重绑；
    - 与 Run36-A revoke-sessions 语义区分：revoke-sessions 只踢会话不动 2FA；
      reset-2fa 清 2FA + 清会话双动作——totp_secret 置空、totp_enabled=false，
      并删除该用户全部 user_sessions 行（防残留会话，已签发 token 立即 401）；
    - 幂等：目标未启用 2FA 同样返回成功（was_enabled=false，detail 说明），
      不做 404 区分——「确保该用户无 2FA」是收敛目标；
    - 审计 action=reset_2fa，detail 带目标 username 与 was_enabled；
    - 站内通知被重置用户（kind=system）：下次登录可见「两步验证已重置」。
    """
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    was_enabled = bool(user.totp_enabled)
    user.totp_secret = None
    user.totp_enabled = False
    db.query(UserSession).filter(UserSession.user_id == user.id).delete(
        synchronize_session=False
    )
    write_audit(
        db, admin, "reset_2fa", RESOURCE_USER, user.id,
        {"username": user.username, "was_enabled": was_enabled},
        ip=client_ip(request),
    )
    from ..notify import create_notification  # 惰性导入：notify 依赖 models/config，无环

    create_notification(
        db,
        user_id=user.id,
        kind="system",
        title="两步验证已重置",
        body="管理员已清除你的两步验证并下线全部登录会话，请重新登录，并尽快在「设置-安全」中重新绑定两步验证。",
    )
    db.commit()
    logger.info(
        "user 2fa reset user_id=%s username=%r by=%s was_enabled=%s",
        user_id, user.username, admin.username, was_enabled,
    )
    return {"ok": True, "was_enabled": was_enabled}


def _batch_set_active(
    body: BatchUserIdsRequest,
    request: Request,
    db: Session,
    admin: User,
    active: bool,
) -> dict:
    """Run23-D 批量启停公共实现：与 flows.py batchDelete 同款语义——ids 去重后逐条校验，
    不存在跳过不报错，返回 {updated, skipped}；防自锁：禁用时包含当前管理员自己
    一律跳过（reason=self_lock），避免管理员把自己锁在系统外。整批只落一条审计。"""
    action = "batch_enable" if active else "batch_disable"
    seen: set[int] = set()
    updated = 0
    skipped: list[dict] = []
    for user_id in body.ids:
        if user_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(user_id)
        user = db.get(User, user_id)
        if user is None:
            skipped.append({"id": user_id, "reason": "not_found"})
            continue
        if not active and user.id == admin.id:
            skipped.append({"id": user_id, "reason": "self_lock"})
            continue
        user.is_active = active
        updated += 1
    # 只落一条审计：action 区分启/停，detail 带本次实际处理的 id 列表与跳过明细（不含任何密码）
    write_audit(
        db, admin, action, "user", None,
        {"ids": sorted(seen), "count": updated, "skipped": skipped},
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "users batch-%s updated=%s skipped=%s user=%s",
        "enable" if active else "disable", updated, len(skipped), admin.username,
    )
    return {"updated": updated, "skipped": skipped}


@router.post("/batch-disable")
def batch_disable_users(
    body: BatchUserIdsRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run23-D 批量禁用用户：逐条校验，防自锁（拒绝包含自己，skipped 注明原因）。"""
    return _batch_set_active(body, request, db, admin, active=False)


@router.post("/batch-enable")
def batch_enable_users(
    body: BatchUserIdsRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run23-D 批量启用用户：逐条校验，不存在跳过不报错。"""
    return _batch_set_active(body, request, db, admin, active=True)


# ---------- Run50-C 用户资产移交（离职/换人：一键交接全部资产） ----------

def _user_asset_counts(db: Session, user_id: int) -> dict:
    """源用户全部可移交资产的计数（GET 预览与 POST 移交共用同一口径）。

    覆盖需求 1 的资产清单：flows（含级联子表——versions/testcases/webhooks/
    schedules 的归属列）、datasources、apikeys、files、shares。
    - flows 按 Flow.owner_id 计数（含回收站软删除行：交接语义下新 owner 也应
      能恢复/彻底删除前任的回收站内容；restore/permanent 按 owner 隔离）；
    - testcases 有独立 owner_id（FlowTestCase.owner_id），webhooks/shares
      用 created_by 承载归属（与 shares.py / webhooks.py 列表过滤口径一致）；
    - api_keys/files/schedules 均按 owner_id。
    """
    return {
        "flows": db.query(Flow).filter(Flow.owner_id == user_id).count(),
        "datasources": db.query(DataSource).filter(DataSource.owner_id == user_id).count(),
        "keys": db.query(ApiKey).filter(ApiKey.owner_id == user_id).count(),
        "files": db.query(FileAsset).filter(FileAsset.owner_id == user_id).count(),
        "shares": db.query(FlowShare).filter(FlowShare.created_by == user_id).count(),
        "testcases": db.query(FlowTestCase).filter(FlowTestCase.owner_id == user_id).count(),
        "schedules": db.query(FlowSchedule).filter(FlowSchedule.owner_id == user_id).count(),
        "webhooks": db.query(FlowWebhook).filter(FlowWebhook.created_by == user_id).count(),
    }


@router.get("/{user_id}/assets")
def user_asset_counts(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run50-C 资产计数预览（仅管理员）：移交弹窗打开时展示将移交的资产数量。

    与 POST transfer 共用 _user_asset_counts 同一口径，保证预览=实际移交量。
    目标用户不存在 → 404（与 transfer 同语义）。
    """
    source = db.get(User, user_id)
    if not source:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"user_id": user_id, "username": source.username, "counts": _user_asset_counts(db, user_id)}


@router.post("/{user_id}/transfer")
def transfer_user_assets(
    user_id: int,
    body: UserTransferRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run50-C 用户资产移交（离职/换人场景，仅管理员）。

    语义：把源用户全部资产转给目标用户，仅改归属列（owner_id / created_by），
    不动任何业务状态——
    - flows：owner_id 更新（含回收站软删除行；versions 无归属列随流程走，
      testcases 的 owner_id / webhook 与 shares 的 created_by 一并更新）；
    - datasources / api_keys / files / schedules：owner_id 更新；
    - 调度 next_run_at 原样保留（移交后照常触发）；API Key 的 flow_id/flow_ids
      绑定不变（只换 owner）；文件字节/引用计数不变；
    - 资产自身 is_active/enabled 等状态不随移交改动——源用户被禁用的资产在
      新用户名下立即恢复可用（如 Key 鉴权只看 owner 是否启用）。

    校验：目标用户存在且启用；不能移交给自己；非管理员 403。幂等：源用户
    无任何资产同样返回 200 + 计数全 0（不是错误）。审计 action=transfer，
    detail 记录 {from, to, flows: N, datasources: N, keys: N, ...}。
    """
    source = db.get(User, user_id)
    if not source:
        raise HTTPException(status_code=404, detail="用户不存在")
    if body.target_user_id == user_id:
        raise HTTPException(status_code=422, detail="不能将资产移交给用户自己")
    target = db.get(User, body.target_user_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    if not target.is_active:
        raise HTTPException(status_code=422, detail="目标用户已被禁用，请先启用后再移交")

    counts = _user_asset_counts(db, user_id)

    # ---- 批量改归属（synchronize_session=False：本次会话不依赖这些行的 ORM 态） ----
    if counts["flows"]:
        db.query(Flow).filter(Flow.owner_id == user_id).update(
            {Flow.owner_id: target.id}, synchronize_session=False
        )
    if counts["testcases"]:
        db.query(FlowTestCase).filter(FlowTestCase.owner_id == user_id).update(
            {FlowTestCase.owner_id: target.id}, synchronize_session=False
        )
    if counts["webhooks"]:
        db.query(FlowWebhook).filter(FlowWebhook.created_by == user_id).update(
            {FlowWebhook.created_by: target.id}, synchronize_session=False
        )
    if counts["schedules"]:
        db.query(FlowSchedule).filter(FlowSchedule.owner_id == user_id).update(
            {FlowSchedule.owner_id: target.id}, synchronize_session=False
        )
    if counts["datasources"]:
        db.query(DataSource).filter(DataSource.owner_id == user_id).update(
            {DataSource.owner_id: target.id}, synchronize_session=False
        )
    if counts["keys"]:
        db.query(ApiKey).filter(ApiKey.owner_id == user_id).update(
            {ApiKey.owner_id: target.id}, synchronize_session=False
        )
    if counts["files"]:
        db.query(FileAsset).filter(FileAsset.owner_id == user_id).update(
            {FileAsset.owner_id: target.id}, synchronize_session=False
        )
    if counts["shares"]:
        db.query(FlowShare).filter(FlowShare.created_by == user_id).update(
            {FlowShare.created_by: target.id}, synchronize_session=False
        )

    write_audit(
        db, admin, "transfer", RESOURCE_USER, user_id,
        {
            "from": source.username,
            "to": target.username,
            **counts,
        },
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "user assets transferred from=%s(%s) to=%s(%s) by=%s counts=%s",
        source.username, user_id, target.username, target.id, admin.username, counts,
    )
    return {"ok": True, "from_user_id": user_id, "to_user_id": target.id, "counts": counts}


@router.post("/batch-import", response_model=BatchImportResponse, status_code=201)
def batch_import_users(
    body: BatchImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run43-D 批量导入用户（仅管理员）：逐行独立校验，单行失败不阻断整批。

    - 请求体为 rows JSON 数组（前端负责 CSV → JSON 解析，后端做语义校验）；
    - password 缺省由服务端生成随机串（secrets.token_urlsafe(12)），明文仅
      本响应返回一次（对齐 apikeys.py「Key 明文仅创建时返回」先例），落库只存哈希；
    - 空密码（服务端生成）用户沿用 O4 语义：must_change_password=true，首登强制改密
      （初始口令经管理员中转，防「管理员知晓的密码」长期有效）；显式提供密码的行
      与单建 create_user 行为一致不置位该标志；
    - 逐行校验复用 create_user 同款规则（用户名非空/唯一/长度、密码统一策略），单行失败
      记入 errors 不阻断整批；同一请求内重复用户名：先到先建，后到行报「用户名已存在」；
    - Run46-D：显式密码与单建 create_user 一样受密码策略约束（最小长度 + 复杂度）；
      服务端生成的一次性密码豁免复杂度（仅满足最小长度，对齐 O4 首登强制改密语义）；
    - 至少 1 行成功即落审计 action=batch_import（detail 带 created/errors 计数与失败
      原因分布，不落任何密码）；整批 0 成功同样落审计（管理员批量操作必须留痕）。
    """
    if not body.rows:
        raise HTTPException(status_code=422, detail="rows 不能为空")
    created: list[BatchImportCreatedUser] = []
    errors: list[BatchImportError] = []
    seen: set[str] = set()

    def _fail(row_no: int, reason: str) -> None:
        errors.append(BatchImportError(row=row_no, reason=reason))

    for idx, row in enumerate(body.rows, start=1):
        username = row.username.strip()
        if not username:
            _fail(idx, "用户名不能为空")
            continue
        if len(username) > 64:
            _fail(idx, "用户名过长（最多 64 字符）")
            continue
        if username in seen or db.query(User).filter(User.username == username).first():
            _fail(idx, "用户名已存在")
            continue
        if row.password is not None:
            # Run46-D：显式密码与单建 create_user 同款策略（最小长度 + 复杂度）
            err = validate_password(db, row.password)
            if err:
                _fail(idx, err)
                continue
        if row.nickname is not None and len(row.nickname) > 64:
            _fail(idx, "昵称过长（最多 64 字符）")
            continue
        seen.add(username)
        if row.password is None:
            password = secrets.token_urlsafe(12)
            must_change = True
            # Run46-D：服务端生成的一次性密码可豁免复杂度（仅满足最小长度即可——
            # token_urlsafe(12) 为 16 位天然达标；显式校验仅为兜底防未来改动生成规则）
            err = validate_password(db, password, exempt_complexity=True)
            if err:
                _fail(idx, err)
                continue
        else:
            password = row.password
            must_change = False
        user = User(
            username=username,
            password_hash=hash_password(password),
            nickname=row.nickname,
            is_admin=row.is_admin,
            is_active=row.is_active,
            must_change_password=must_change,
        )
        db.add(user)
        db.flush()
        created.append(BatchImportCreatedUser(id=user.id, username=username, password=password))

    # 审计：只记数量与失败原因分布，密码值/明文绝不落审计
    write_audit(
        db, admin, "batch_import", "user", None,
        {
            "created": len(created),
            "errors": len(errors),
            "error_reasons": [e.reason for e in errors],
        },
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "users batch-import created=%s errors=%s by=%s",
        len(created), len(errors), admin.username,
    )
    return BatchImportResponse(created=created, errors=errors)


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run30-A 删除用户（生命周期管理最后缺口）：级联删除该用户拥有的资源。

    - 防自删：user_id == 当前管理员 → 400「不能删除自己」；
    - 防删最后管理员：目标是管理员且库中管理员仅此一人 → 400（防御性兜底——
      require_admin 下调用者必是管理员，库中仅一名管理员时该管理员必是自己、
      已被自删拦截；保留此闸门防未来其它删除路径把系统锁死）；
    - 级联删除：flows（ORM 级联 versions/shares/webhook+deliveries/testcases/
      schedules/api_keys）、datasources、api_keys、schedules、shares（创建者）、
      testcases、file_assets、notifications；
    - 保留：flow_runs 运行历史（解除 flow/api_key/schedule 引用后行不删）与
      audit_logs 审计日志（user_id 置空，username 冗余在 detail 仍可追溯）。
    生产 PostgreSQL 开启外键约束：必须先断子表引用再删父行，否则 IntegrityError。
    """
    # 先稳定账号归属，避免核查后又有新流程转入该账号。
    query = db.query(User).filter(User.id == user_id)
    if db.get_bind().dialect.name == "sqlite":
        query.update({User.is_active: User.is_active}, synchronize_session=False)
    target = query.with_for_update().populate_existing().first()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target.id == admin.id:
        raise HTTPException(status_code=400, detail="不能删除自己")
    if target.is_admin:
        admin_count = db.query(User).filter(User.is_admin.is_(True)).count()
        if admin_count <= 1:
            raise HTTPException(status_code=400, detail="不能删除最后一个管理员")

    # ---- 收集该用户拥有的资源 id（审计计数；随后一并删除） ----
    flow_ids = [row[0] for row in db.query(Flow.id).filter(Flow.owner_id == user_id).all()]
    owned = lock_deletion_flows(db, set(flow_ids))
    if len(owned) != len(flow_ids) or any(flow.owner_id != user_id for flow in owned.values()):
        raise HTTPException(status_code=409, detail="流程归属已变化，请刷新用户资源后重试。")
    blocked = flow_delete_blockers(db, admin, set(owned))
    if blocked:
        fid = next(iter(blocked))
        raise HTTPException(
            status_code=409,
            detail=f"用户未删除，流程「{owned[fid].name}」仍被使用。{blocked[fid]}也可先转移该用户的资源。",
        )
    api_key_ids = [row[0] for row in db.query(ApiKey.id).filter(ApiKey.owner_id == user_id).all()]
    schedule_ids = [row[0] for row in db.query(FlowSchedule.id).filter(FlowSchedule.owner_id == user_id).all()]
    cascade = {
        "flows": len(flow_ids),
        "datasources": db.query(DataSource.id).filter(DataSource.owner_id == user_id).count(),
        "api_keys": len(api_key_ids),
        "schedules": len(schedule_ids),
        "shares": db.query(FlowShare.id).filter(FlowShare.created_by == user_id).count(),
        "testcases": db.query(FlowTestCase.id).filter(FlowTestCase.owner_id == user_id).count(),
        "file_assets": db.query(FileAsset.id).filter(FileAsset.owner_id == user_id).count(),
    }

    # ---- 运行历史保留：解除 flow/api_key/schedule 引用（FK 约束下先断链再删父行） ----
    # 注：除了「用户自己的」Key/调度，还有「他人 Key/调度挂在用户流程上」的情况
    # （flow 级联会一并删掉它们），所以按 flow_id 作用域再补一轮断链。
    if flow_ids:
        db.query(FlowRun).filter(FlowRun.flow_id.in_(flow_ids)).update(
            {FlowRun.flow_id: None}, synchronize_session=False
        )
        scoped_key_ids = [
            row[0] for row in db.query(ApiKey.id).filter(ApiKey.flow_id.in_(flow_ids)).all()
        ]
        if scoped_key_ids:
            db.query(FlowRun).filter(FlowRun.api_key_id.in_(scoped_key_ids)).update(
                {FlowRun.api_key_id: None}, synchronize_session=False
            )
        scoped_sched_ids = [
            row[0]
            for row in db.query(FlowSchedule.id).filter(FlowSchedule.flow_id.in_(flow_ids)).all()
        ]
        if scoped_sched_ids:
            db.query(FlowRun).filter(FlowRun.schedule_id.in_(scoped_sched_ids)).update(
                {FlowRun.schedule_id: None}, synchronize_session=False
            )
    if api_key_ids:
        db.query(FlowRun).filter(FlowRun.api_key_id.in_(api_key_ids)).update(
            {FlowRun.api_key_id: None}, synchronize_session=False
        )
    if schedule_ids:
        db.query(FlowRun).filter(FlowRun.schedule_id.in_(schedule_ids)).update(
            {FlowRun.schedule_id: None}, synchronize_session=False
        )

    # ---- 站内通知随账号删除；其它用户通知里引用本用户流程/任务的也一并删（防悬空 FK） ----
    db.query(Notification).filter(Notification.user_id == user_id).delete(synchronize_session=False)
    if flow_ids:
        db.query(Notification).filter(Notification.flow_id.in_(flow_ids)).delete(
            synchronize_session=False
        )
    if schedule_ids:
        db.query(Notification).filter(Notification.schedule_id.in_(schedule_ids)).delete(
            synchronize_session=False
        )

    # ---- 审计日志保留：解除 user_id 引用（AuditLog 设计：username 冗余进 detail，删后仍可追溯） ----
    db.query(AuditLog).filter(AuditLog.user_id == user_id).update(
        {AuditLog.user_id: None}, synchronize_session=False
    )

    # ---- 其余 owner 资源（先于流程 ORM 级联删除：用户自有的行由批量删除处理，
    #      避免与 flow 级联重复 DELETE 触发 SAWarning；流程级联只负责「挂在用户
    #      流程上但归他人所有」的残留子行） ----
    db.query(DataSource).filter(DataSource.owner_id == user_id).delete(synchronize_session=False)
    db.query(FileAsset).filter(FileAsset.owner_id == user_id).delete(synchronize_session=False)
    db.query(ApiKey).filter(ApiKey.owner_id == user_id).delete(synchronize_session=False)
    db.query(FlowSchedule).filter(FlowSchedule.owner_id == user_id).delete(synchronize_session=False)
    db.query(FlowTestCase).filter(FlowTestCase.owner_id == user_id).delete(synchronize_session=False)
    # 分享归创建者：其创建的分享一并删除；webhook 属于流程（一流程一个），仅解除创建者引用
    db.query(FlowShare).filter(FlowShare.created_by == user_id).delete(synchronize_session=False)
    db.query(FlowWebhook).filter(FlowWebhook.created_by == user_id).update(
        {FlowWebhook.created_by: None}, synchronize_session=False
    )

    # ---- 级联删除流程（ORM 级联：versions/shares/webhook+deliveries/testcases/schedules/
    #      api_keys；runs 已断链故不随删，运行历史保留） ----
    for flow in owned.values():
        db.delete(flow)

    # ---- 审计 + 删除用户（同一事务，随业务一起 commit） ----
    write_audit(
        db, admin, "delete", "user", target.id,
        {"username": target.username, "cascade": cascade}, ip=client_ip(request),
    )
    db.delete(target)
    db.commit()
    logger.info(
        "user deleted user_id=%s username=%r by=%s cascade=%s",
        user_id, target.username, admin.username, cascade,
    )
