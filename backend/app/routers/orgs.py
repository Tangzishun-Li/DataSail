"""组织空间 API（orgspace P1-B）：/api/orgs + /api/invites 全端点。

契约依据 docs/iterations/orgspace/00-完整架构设计.md §6（字段级冻结）：
- 错误形状沿用现有 {detail}；权限不足 403，未入组织/不存在统一 404；
- 角色字面量 owner/admin/editor/viewer；
- /api/invites/{token} 预览公开、accept 登录即可；
- 权限变更写 audit_logs + change_log 双轨（服务层完成，本层只管事务边界）。

鉴权用最简 get_current_user + 手工查 org_members 判权——不 import P1-C 的
org_context 符号（INTEG-P1 统一接线；deps.py 属主是 P1-C，本卡只读）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Organization, OrgInvite, OrgMember, User
from ..services import org_service
from ..services.org_service import (
    ServiceError,
    accept_invite,
    build_invite_qrcode_png,
    create_invite,
    create_org,
    delete_org,
    effective_status,
    get_membership,
    get_org_or_404,
    list_members,
    preview_invite,
    remove_member,
    require_manage_role,
    require_member,
    request_origin,
    resolve_invite,
    revoke_invite,
    transfer_org,
    update_member_role,
    update_org,
)
from .deps import get_current_user

router = APIRouter(prefix="/api/orgs", tags=["orgs"])
invites_router = APIRouter(prefix="/api/invites", tags=["orgs"])

# change_log 端点允许的 entity_type 过滤值（P2-E 资源类型接入后无需改此处）
_ENTITY_TYPES = {
    "flow", "datasource", "form", "api_key", "schedule",
    "testcase", "org", "member",
}


def _member_or_404(db: Session, org_id: int, user: User) -> OrgMember:
    """必须已是组织成员（X-Org-Id 伪造/未入组一律 404，不泄露存在性）。"""
    return _svc(require_member, db, org_id, user.id)


def _require_manage(db: Session, org_id: int, user: User) -> OrgMember:
    """成员 + 管理角色双门槛：非成员 404，非 owner/admin 403。"""
    member = _svc(require_member, db, org_id, user.id)  # 404
    _svc(require_manage_role, member)  # 403
    return member


def _svc(fn, *args, **kwargs):
    """ServiceError → HTTPException 包装：保持 {detail} 错误形状与语义状态码。"""
    try:
        return fn(*args, **kwargs)
    except ServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e


class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)


class OrgPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)


class MemberRolePatch(BaseModel):
    role: str


class InviteCreate(BaseModel):
    role: str
    expires_hours: int = Field(default=168, ge=1, le=720)


class TransferBody(BaseModel):
    to_user_id: int


def _org_out(db: Session, org: Organization, user: User) -> dict:
    member = get_membership(db, org.id, user.id)
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "description": org.description,
        "created_by": org.created_by,
        "created_at": org.created_at.isoformat() if org.created_at else None,
        "my_role": member.role if member else None,
    }


def _member_out(row: OrgMember, user_map: dict[int, User]) -> dict:
    u = user_map.get(row.user_id)
    return {
        "id": row.id,
        "user": {
            "id": row.user_id,
            "username": u.username if u else str(row.user_id),
            "nickname": (u.nickname or "") if u else "",
        },
        "role": row.role,
        "joined_at": row.created_at.isoformat() if row.created_at else None,
    }


def _invite_out(invite: OrgInvite, inviter_map: dict[int, User], *, with_token: str | None = None) -> dict:
    u = inviter_map.get(invite.created_by)
    out = {
        "id": invite.id,
        "org_id": invite.org_id,
        "role": invite.role,
        "status": invite.status,
        "created_by": invite.created_by,
        "inviter": u.username if u else "",
        "expires_at": invite.expires_at.isoformat(),
        "accepted_by": invite.accepted_by,
        "created_at": invite.created_at.isoformat() if invite.created_at else None,
    }
    if with_token is not None:
        out["invite_url"] = f"/invite/{with_token}"
    return out


# ── 组织 CRUD ──

@router.post("", status_code=201)
def create_my_org(
    body: OrgCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """登录即可建组，创建者自动成为 owner。"""
    org = create_org(db, creator=user, name=body.name.strip(), description=body.description)
    db.commit()
    return _org_out(db, org, user)


@router.get("")
def list_my_orgs(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """我参与的组织列表（§6：→ {orgs: [...]}）。"""
    rows = (
        db.query(OrgMember, Organization)
        .join(Organization, OrgMember.org_id == Organization.id)
        .filter(OrgMember.user_id == user.id)
        .order_by(Organization.id)
        .all()
    )
    return {
        "orgs": [
            {
                "id": org.id, "name": org.name, "slug": org.slug,
                "description": org.description, "my_role": m.role,
            }
            for m, org in rows
        ],
    }


@router.get("/{org_id}")
def get_org_detail(
    org_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _member_or_404(db, org_id, user)  # 非成员 404（不泄露存在性）
    org = _svc(get_org_or_404, db, org_id)
    return _org_out(db, org, user)


@router.patch("/{org_id}")
def patch_org(
    org_id: int,
    body: OrgPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    member = _require_manage(db, org_id, user)
    org = _svc(get_org_or_404, db, org_id)
    update_org(db, org=org, operator=user, name=body.name, description=body.description)
    db.commit()
    return _org_out(db, org, user)


@router.delete("/{org_id}", status_code=204)
def remove_org(
    org_id: int,
    confirm: str = Query(..., description="二次确认：必须等于组织名称"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    member = _member_or_404(db, org_id, user)  # 404
    if member.role != "owner":
        raise HTTPException(status_code=403, detail="仅所有者可删除组织")
    org = _svc(get_org_or_404, db, org_id)
    _svc(delete_org, db, org=org, operator=user, confirm=confirm)
    db.commit()


@router.post("/{org_id}/transfer")
def transfer_my_org(
    org_id: int,
    body: TransferBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """转让组织所有权（orgspace X5，§6 组织内交接场景）。

    仅 owner 可发起；body {to_user_id} 目标须已是成员且 admin 及以上；
    成功后原 owner 降 admin。双轨留痕在服务层完成，本层只管事务边界。
    """
    operator_member = _member_or_404(db, org_id, user)  # 非成员 404
    org = _svc(get_org_or_404, db, org_id)
    to_user = db.get(User, body.to_user_id)
    if not to_user:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    _svc(transfer_org, db, org=org, operator_member=operator_member, to_user=to_user)
    db.commit()
    return _org_out(db, org, user)


# ── 成员管理 ──

@router.get("/{org_id}/members")
def list_org_members(
    org_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    _member_or_404(db, org_id, user)  # 404
    rows = list_members(db, org_id)
    users = {
        u.id: u
        for u in db.query(User).filter(User.id.in_([r.user_id for r in rows] or [0])).all()
    }
    return [_member_out(r, users) for r in rows]


@router.patch("/{org_id}/members/{member_id}")
def patch_org_member(
    org_id: int,
    member_id: int,
    body: MemberRolePatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    operator = _require_manage(db, org_id, user)  # 非 404 即 403
    target = next((m for m in list_members(db, org_id) if m.id == member_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="成员不存在")
    updated = _svc(
        update_member_role,
        db, org_id=org_id, member_row=target, new_role=body.role, operator_member=operator,
    )
    db.commit()
    u = db.get(User, updated.user_id)
    return _member_out(updated, {updated.user_id: u} if u else {})


@router.delete("/{org_id}/members/{member_id}", status_code=204)
def remove_org_member(
    org_id: int,
    member_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    operator = _require_manage(db, org_id, user)
    target = next((m for m in list_members(db, org_id) if m.id == member_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="成员不存在")
    _svc(remove_member, db, org_id=org_id, member_row=target, operator_member=operator)
    db.commit()


# ── 邀请管理 ──

@router.post("/{org_id}/invites", status_code=201)
def post_invite(
    org_id: int,
    body: InviteCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    operator = _require_manage(db, org_id, user)
    invite, raw_token = _svc(
        create_invite,
        db, org_id=org_id, role=body.role,
        expires_hours=body.expires_hours, inviter_member=operator,
    )
    db.commit()
    inviter = {invite.created_by: user}
    return _invite_out(invite, inviter, with_token=raw_token)


@router.get("/{org_id}/invites")
def list_invites(
    org_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    _require_manage(db, org_id, user)  # 404 / 403
    rows = (
        db.query(OrgInvite)
        .filter(OrgInvite.org_id == org_id)
        .order_by(OrgInvite.id.desc())
        .all()
    )
    inviter_ids = {r.created_by for r in rows}
    inviter_map = (
        {u.id: u for u in db.query(User).filter(User.id.in_(inviter_ids or {0})).all()}
    )
    return [
        {
            **_invite_out(r, inviter_map),
            # 展示口径用惰性过期判定：pending 但已过期的显示/返回 expired
            # （accept 失败事务会回滚，落库不能依赖请求路径，见 effective_status）
            "status": effective_status(r),
        }
        for r in rows
    ]


@router.delete("/{org_id}/invites/{invite_id}", status_code=204)
def delete_invite(
    org_id: int,
    invite_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    operator = _require_manage(db, org_id, user)
    invite = (
        db.query(OrgInvite)
        .filter(OrgInvite.id == invite_id, OrgInvite.org_id == org_id)
        .first()
    )
    if not invite:
        raise HTTPException(status_code=404, detail="邀请不存在")
    _svc(revoke_invite, db, invite=invite, operator_member=operator)
    db.commit()


@router.get("/{org_id}/invites/{invite_id}/qrcode.png")
def get_invite_qrcode(
    request: Request,
    org_id: int,
    invite_id: int,
    token: str = Query(..., description="创建邀请响应返回的一次性明文 token"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """邀请落地页 URL 的二维码 PNG（owner/admin）。

    权限与列表端点同门槛（非成员 404 / viewer 403）。token 必须匹配该组织下
    的 pending 邀请——§9「令牌仅存哈希」意味着库里无法事后取明文，历史/已失效
    邀请不能补画二维码（410）；伪造 token 404。
    """
    request_origin.set(request.headers.get("origin", ""))
    _require_manage(db, org_id, user)  # 404 / 403
    invite = (
        db.query(OrgInvite)
        .filter(OrgInvite.id == invite_id, OrgInvite.org_id == org_id)
        .first()
    )
    if not invite:
        raise HTTPException(status_code=404, detail="邀请不存在")
    try:
        png = build_invite_qrcode_png(db, org_id=org_id, raw_token=token)
    except ServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return Response(content=png, media_type="image/png")


# ── 公开邀请预览 / 接受 ──

@invites_router.get("/{token}")
def preview_public_invite(token: str, db: Session = Depends(get_db)) -> dict:
    """公开预览（无需登录）：只暴露展示字段。无效 token 统一 404。"""
    try:
        return preview_invite(db, token)
    except ServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e


@invites_router.post("/{token}/accept")
def accept_public_invite(
    token: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """接受邀请（登录即可）→ {org_id, my_role}。"""
    try:
        org_id, my_role = accept_invite(db, raw_token=token, user=user)
    except ServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    db.commit()
    return {"org_id": org_id, "my_role": my_role}


# ── 改动记录（P2-E 挂钩前的最小读端点，契约形状按 §6 表格先行） ──

@router.get("/{org_id}/changes")
def list_org_changes(
    org_id: int,
    entity_type: str | None = Query(default=None),
    actor_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _member_or_404(db, org_id, user)  # 404
    from ..models import ChangeLog

    q = db.query(ChangeLog).filter(ChangeLog.org_id == org_id)
    if entity_type:
        if entity_type not in _ENTITY_TYPES:
            raise HTTPException(status_code=422, detail=f"非法 entity_type={entity_type}")
        q = q.filter(ChangeLog.entity_type == entity_type)
    if actor_id:
        q = q.filter(ChangeLog.actor_id == actor_id)
    rows = q.order_by(ChangeLog.id.desc()).limit(limit).all()
    # P2-E：批量取操作者展示名（人话时间线直接可用；actor_id=0 匿名哨兵 → null）
    actor_map = {
        u.id: u
        for u in db.query(User).filter(
            User.id.in_([r.actor_id for r in rows if r.actor_id] or [0])
        ).all()
    }
    return {
        "items": [
            {
                "id": r.id,
                "actor_id": r.actor_id or None,
                "actor_username": (
                    actor_map[r.actor_id].username
                    if r.actor_id and r.actor_id in actor_map else None
                ),
                "actor_nickname": (
                    actor_map[r.actor_id].nickname
                    if r.actor_id and r.actor_id in actor_map else None
                ),
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "action": r.action,
                "summary": r.summary,
                "diff": r.diff,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }
