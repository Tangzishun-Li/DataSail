"""组织服务层（orgspace P1-B）：建组 / 成员角色 / 邀请闭环的纯逻辑。

设计约定（契约冻结见 docs/iterations/orgspace/00-完整架构设计.md §4/§5/§9）：
- 纯逻辑层：只操作 Session 与模型，不 import fastapi——HTTP 语义（403/404/410）
  由 routers/orgs.py 把 ServiceError 映射成响应；
- 角色字面量冻结：owner/admin/editor/viewer（全小写），挂在 org_members 行上；
- 权限变更（改角色/移除/接受邀请）写 audit_logs + change_log 双轨
  （§9 安全设计；audit 由本层写行，commit 统一由调用方完成）;
- 邀请令牌仅存 sha256 哈希，明文只在创建响应里出现一次。
"""
from __future__ import annotations

import hashlib
import secrets
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..audit import RESOURCE_USER, write_audit
from ..models import ChangeLog, Organization, OrgInvite, OrgMember, User

# 请求级 Origin（X3 二维码基址推导用）：router 中间件写入，服务层读取；
# 无请求上下文（脚本/测试直调）时为空串，build_invite_url 回退默认基址。
request_origin: ContextVar[str] = ContextVar("request_origin", default="")

# ── 冻结字面量 ──
ROLES = ("owner", "admin", "editor", "viewer")
MANAGE_ROLES = ("owner", "admin")  # 成员/邀请管理
WRITE_ROLES = ("owner", "admin", "editor")
DEFAULT_INVITE_EXPIRES_HOURS = 168  # 7 天
INVITE_STATUS_PENDING = "pending"
INVITE_STATUS_ACCEPTED = "accepted"
INVITE_STATUS_REVOKED = "revoked"
INVITE_STATUS_EXPIRED = "expired"


class ServiceError(Exception):
    """服务层业务错误；router 层映射为 HTTPException(status_code, str(e))。"""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ── 基础查询 ──

def get_org_or_404(db: Session, org_id: int) -> Organization:
    """按 id 取组织；不存在抛 ServiceError(404)（不泄露存在性语义同 deps.get_owned_or_404）。"""
    org = db.get(Organization, org_id)
    if not org:
        raise ServiceError(404, "组织不存在")
    return org


def get_membership(db: Session, org_id: int, user_id: int) -> OrgMember | None:
    """某用户在某组织的成员行；非成员返回 None。"""
    return (
        db.query(OrgMember)
        .filter(OrgMember.org_id == org_id, OrgMember.user_id == user_id)
        .first()
    )


def require_member(db: Session, org_id: int, user_id: int) -> OrgMember:
    """必须已是组织成员（X-Org-Id 伪造/未入组一律 404，不泄露存在性）。"""
    member = get_membership(db, org_id, user_id)
    if not member:
        raise ServiceError(404, "组织不存在")
    return member


def require_manage_role(member: OrgMember) -> None:
    """成员/邀请管理权限门槛：owner/admin。其余角色 403。"""
    if member.role not in MANAGE_ROLES:
        raise ServiceError(403, "需要管理员及以上角色")


# ── 组织 CRUD ──

def _slugify(name: str) -> str:
    """name → URL 友好 slug：保留字母数字连字符，中文等转连字符；空串回退 'org'。"""
    out = "".join(c.lower() if c.isalnum() else "-" for c in name)
    out = "-".join(p for p in out.split("-") if p)
    return out[:64] or "org"


def create_org(db: Session, *, creator: User, name: str, description: str = "") -> Organization:
    """创建组织：创建者自动成为 owner（§6 POST /api/orgs 契约）。

    slug 唯一冲突时追加 -2/-3… 后缀重试（slug 仅是 URL 标识，不要求与 name 一致）。
    """
    base = _slugify(name)
    slug = base
    suffix = 2
    while db.query(Organization).filter(Organization.slug == slug).first():
        slug = f"{base}-{suffix}"
        suffix += 1
        if suffix > 100:
            slug = f"{base}-{secrets.token_hex(4)}"
            break
    now = datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC 同全库口径
    org = Organization(
        name=name,
        slug=slug,
        description=description or "",
        created_by=creator.id,
        created_at=now,
        updated_at=now,
    )
    db.add(org)
    db.flush()  # 拿 org.id
    db.add(
        OrgMember(
            org_id=org.id, user_id=creator.id, role="owner",
            invited_by=None, created_at=now, updated_at=now,
        )
    )
    record_change(
        db, org_id=org.id, actor_id=creator.id,
        entity_type="org", entity_id=org.id, action="create",
        summary=f"创建组织「{org.name}」",
    )
    return org


def update_org(
    db: Session, *, org: Organization, operator: User,
    name: str | None = None, description: str | None = None,
) -> Organization:
    """组织改名/描述（owner/admin）。变更记 change_log(update)。"""
    changes: dict[str, list] = {}
    if name is not None and name != org.name:
        changes["name"] = [org.name, name]
        org.name = name
    if description is not None and description != org.description:
        changes["description"] = [org.description, description]
        org.description = description
    if changes:
        summary = "更新组织设置" if len(changes) > 1 else (
            f"把组织名称从「{changes['name'][0]}」改为「{changes['name'][1]}」"
            if "name" in changes else "更新组织描述"
        )
        record_change(
            db, org_id=org.id, actor_id=operator.id,
            entity_type="org", entity_id=org.id, action="update",
            summary=summary, diff=changes,
        )
    return org


def delete_org(db: Session, *, org: Organization, operator: User, confirm: str) -> None:
    """删除组织（仅 owner）：confirm 参数必须等于当前名称（二次确认）。

    org_members/org_invites 靠 ORM cascade 清理；资源表 org_id 归还 NULL 的
    动作在 P2-D 资源归属卡落地（本卡阶段尚无资源挂组织）。
    """
    if confirm != org.name:
        raise ServiceError(400, "确认参数 confirm 必须等于组织名称")
    name, oid = org.name, org.id
    db.delete(org)
    db.flush()
    record_change(
        db, org_id=None, actor_id=operator.id,
        entity_type="org", entity_id=oid, action="delete",
        summary=f"删除组织「{name}」",
    )


# ── 成员管理 ──

def list_members(db: Session, org_id: int) -> list[OrgMember]:
    return (
        db.query(OrgMember)
        .filter(OrgMember.org_id == org_id)
        .order_by(OrgMember.id)
        .all()
    )


def update_member_role(
    db: Session, *, org_id: int, member_row: OrgMember, new_role: str,
    operator_member: OrgMember,
) -> OrgMember:
    """改成员角色（owner/admin 发起）。校验规则：

    - 新角色必须是冻结字面量之一（422）；
    - 不能修改 owner 行——所有权转移走专门通道，本卡不开放（403）；
    - admin 只能操作普通成员，不能动其他 admin（403）；owner 全权；
    - 降级最后一个 owner 不允许（组织不能无主）——因 owner 行本身禁改，
      此规则兜底防未来放开 owner 转让后漏检。
    """
    if new_role not in ROLES:
        raise ServiceError(422, f"非法角色 {new_role}（可选 {'/'.join(ROLES)}）")
    old_role = member_row.role
    if old_role == "owner":
        raise ServiceError(403, "不能修改所有者角色（所有权转让另行处理）")
    if operator_member.role != "owner" and old_role == "admin":
        raise ServiceError(403, "管理员不能修改其他管理员的角色")
    if new_role == old_role:
        return member_row
    member_row.role = new_role
    member_row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    target_user = db.get(User, member_row.user_id)
    _dual_log_permission(
        db, org_id=org_id, operator_id=operator_member.user_id,
        summary=f"把成员 {target_user.username if target_user else member_row.user_id} "
                f"的角色从 {old_role} 改为 {new_role}",
        detail={"target": member_row.user_id, "from": old_role, "to": new_role},
    )
    return member_row


def remove_member(
    db: Session, *, org_id: int, member_row: OrgMember, operator_member: OrgMember,
) -> None:
    """移除成员（owner/admin 发起）。保护规则：

    - owner 行不可移除（§6 DELETE members/{mid}：「不能动 owner」→ 403）；
    - admin 不能移除其他 admin（403）；
    - 最后一个 owner 由上一条自然覆盖（owner 不可移除 → 组织永有主）。
    """
    if member_row.role == "owner":
        raise ServiceError(403, "不能移除组织所有者")
    if operator_member.role != "owner" and member_row.role == "admin":
        raise ServiceError(403, "管理员不能移除其他管理员")
    target_user_id = member_row.user_id  # delete 后对象属性不可再读，先捕获
    target_user = db.get(User, target_user_id)
    username = target_user.username if target_user else str(target_user_id)
    db.delete(member_row)
    db.flush()
    _dual_log_permission(
        db, org_id=org_id, operator_id=operator_member.user_id,
        summary=f"移除成员 {username}",
        detail={"target": target_user_id, "removed": True},
    )


# ── 邀请闭环 ──

def create_invite(
    db: Session, *, org_id: int, role: str, expires_hours: int,
    inviter_member: OrgMember,
) -> tuple[OrgInvite, str]:
    """创建入组邀请（owner/admin 发起）：token 明文仅本次返回一次。

    token = secrets.token_urlsafe(32)，库里只存 sha256(token)；默认 7 天过期。
    """
    if role not in ROLES:
        raise ServiceError(422, f"非法角色 {role}（可选 {'/'.join(ROLES)}）")
    if role == "owner":
        raise ServiceError(422, "邀请角色不能是 owner（所有权不经邀请流转）")
    if expires_hours <= 0 or expires_hours > 24 * 30:
        raise ServiceError(422, "expires_hours 需在 1~720 之间")
    raw_token = secrets.token_urlsafe(32)
    invite = OrgInvite(
        org_id=org_id,
        token_hash=_hash_token(raw_token),
        role=role,
        created_by=inviter_member.user_id,
        status=INVITE_STATUS_PENDING,
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None)
        + timedelta(hours=expires_hours),
    )
    db.add(invite)
    db.flush()
    return invite, raw_token


def revoke_invite(db: Session, *, invite: OrgInvite, operator_member: OrgMember) -> None:
    """撤销 pending 邀请（owner/admin）。已终态（accepted/revoked/expired）幂等返回。"""
    if invite.status in (INVITE_STATUS_ACCEPTED, INVITE_STATUS_REVOKED, INVITE_STATUS_EXPIRED):
        return
    invite.status = INVITE_STATUS_REVOKED
    _dual_log_permission(
        db, org_id=invite.org_id, operator_id=operator_member.user_id,
        summary="撤销一条入组邀请",
        detail={"invite_id": invite.id},
    )


def effective_status(invite: OrgInvite) -> str:
    """展示口径的邀请状态：pending 但已过期的按 expired 显示（不落库）。

    列表页用这个而不是裸读 status——惰性落库只发生在有人 resolve 该 token 时，
    没人点过的过期链接在列表里也必须显示为 expired（口径准确）。
    """
    if (
        invite.status == INVITE_STATUS_PENDING
        and invite.expires_at <= datetime.now(timezone.utc).replace(tzinfo=None)
    ):
        return INVITE_STATUS_EXPIRED
    return invite.status


def preview_invite(db: Session, raw_token: str) -> dict:
    """公开预览（GET /api/invites/{token}，无需登录）：只暴露展示字段。"""
    invite = resolve_invite(db, raw_token)
    if invite is None:
        raise ServiceError(404, "邀请不存在或链接无效")  # 伪造/不存在统一口径
    org = get_org_or_404(db, invite.org_id)
    inviter = db.get(User, invite.created_by)
    return {
        "org_name": org.name,
        "inviter": inviter.username if inviter else "",
        "role": invite.role,
        "expires_at": invite.expires_at.isoformat(),
    }


def resolve_invite(db: Session, raw_token: str) -> OrgInvite | None:
    """按明文 token 取邀请行（sha256 查找）；无效返回 None。惰性落 expired 状态。"""
    invite = (
        db.query(OrgInvite).filter(OrgInvite.token_hash == _hash_token(raw_token)).first()
    )
    if invite is None:
        return None
    if (
        invite.status == INVITE_STATUS_PENDING
        and invite.expires_at <= datetime.now(timezone.utc).replace(tzinfo=None)
    ):
        invite.status = INVITE_STATUS_EXPIRED
        db.flush()
    return invite


def accept_invite(db: Session, *, raw_token: str, user: User) -> tuple[int, str]:
    """接受邀请（登录即可）→ (org_id, my_role)。状态机校验顺序：

    1. token 无效 → 404（伪造/不存在统一口径）；
    2. 已撤销 → 410；已过期（含惰性判定）→ 410；已被本人接受过 → 幂等返回现角色；
    3. 已是成员但状态仍 pending（被直接拉群后又收到旧链接）→ 幂等标记 accepted 返回；
    4. 正常入组：插成员行 + 双轨留痕。
    """
    invite = resolve_invite(db, raw_token)
    if invite is None:
        raise ServiceError(404, "邀请不存在或链接无效")
    if invite.status == INVITE_STATUS_REVOKED:
        raise ServiceError(410, "邀请已被撤销")
    if invite.status == INVITE_STATUS_EXPIRED:
        raise ServiceError(410, "邀请已过期")
    existing = get_membership(db, invite.org_id, user.id)
    if invite.status == INVITE_STATUS_ACCEPTED:
        if existing:
            return invite.org_id, existing.role
        raise ServiceError(410, "邀请已被使用")
    # status == pending：
    if existing:
        invite.status = INVITE_STATUS_ACCEPTED
        invite.accepted_by = user.id
        return invite.org_id, existing.role
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(
        OrgMember(
            org_id=invite.org_id, user_id=user.id, role=invite.role,
            invited_by=invite.created_by, created_at=now, updated_at=now,
        )
    )
    invite.status = INVITE_STATUS_ACCEPTED
    invite.accepted_by = user.id
    org = db.get(Organization, invite.org_id)
    record_change(
        db, org_id=invite.org_id, actor_id=user.id,
        entity_type="member", entity_id=user.id, action="permission_change",
        summary=f"{user.username} 以 {invite.role} 角色加入组织"
        + (f"「{org.name}」" if org else ""),
    )
    write_audit(
        db, user, "member_join", RESOURCE_USER,
        resource_id=user.id,
        detail={"org_id": invite.org_id, "role": invite.role},
    )
    return invite.org_id, invite.role


# ── 留痕辅助 ──

def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode()).hexdigest()


def _dual_log_permission(
    db: Session, *, org_id: int, operator_id: int, summary: str, detail: dict,
) -> None:
    """权限变更双轨留痕：change_log(permission_change) + audit_logs。不 commit。"""
    record_change(
        db, org_id=org_id, actor_id=operator_id,
        entity_type="member", entity_id=detail.get("target") or detail.get("invite_id") or 0,
        action="permission_change", summary=summary,
    )
    write_audit(db, None, "org_permission_change", RESOURCE_USER,
                resource_id=detail.get("target"), detail={"org_id": org_id, **detail})


# ── 邀请二维码（X3）─────────────────────────────

def build_invite_qrcode_png(db: Session, *, org_id: int, raw_token: str) -> bytes:
    """生成邀请落地页 URL 的二维码 PNG（GET /api/orgs/{id}/invites/{iid}/qrcode.png）。

    安全设计（§9 冻结「令牌仅存哈希」）的直接推论：库里查不到明文 token，
    历史邀请无法事后补画二维码——所以本端点要求调用方出示创建响应里那次性的
    raw_token，按 sha256 反查邀请行校验归属（org 匹配 + pending 状态）后才渲染。

    内容 = 前端基址 + HashRouter 落地页路径 {base}/#/invite/{raw_token}；
    基址取 settings.public_base_url（DATASAIL_PUBLIC_BASE_URL 可覆盖），留空时
    由调用方传入请求自身 Origin 推导（同源部署零配置）。
    """
    invite = (
        db.query(OrgInvite)
        .filter(
            OrgInvite.token_hash == _hash_token(raw_token),
            OrgInvite.org_id == org_id,
        )
        .first()
    )
    if invite is None:
        raise ServiceError(404, "邀请不存在或链接无效")
    if effective_status(invite) != INVITE_STATUS_PENDING:
        raise ServiceError(410, "邀请已失效，无法生成二维码")

    # 延迟 import：qrcode/PIL 只在真正出图时加载（保持测试环境轻量）
    import io

    import qrcode

    img = qrcode.make(build_invite_url(db, org_id, raw_token))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_invite_url(db: Session, org_id: int, raw_token: str) -> str:
    """邀请落地页完整 URL：{前端基址}/#/invite/{token}（Web InviteAcceptPage 路由）。

    基址解析顺序：settings.public_base_url（DATASAIL_PUBLIC_BASE_URL 显式覆盖）
    → 请求 Origin（同源部署零配置，origin 为空时退回 http://localhost）。
    """
    from ..config import settings

    base = (settings.public_base_url or "").rstrip("/")
    if not base and request_origin.get():
        base = request_origin.get().rstrip("/")
    if not base:
        base = "http://localhost"
    return f"{base}/#/invite/{raw_token}"


def record_change(
    db: Session, *, org_id: int | None, actor_id: int,
    entity_type: str, entity_id: int, action: str,
    summary: str = "", diff: dict | None = None,
) -> ChangeLog:
    """追加一条改动记录（不 commit，随调用方事务提交）。action 用 §5 冻结字面量。"""
    row = ChangeLog(
        org_id=org_id, actor_id=actor_id, entity_type=entity_type,
        entity_id=entity_id, action=action, summary=summary[:256], diff=diff,
    )
    db.add(row)
    return row
