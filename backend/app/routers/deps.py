"""共享依赖：当前用户、数据源引擎映射、资源归属校验、公开触发端点请求体上限。"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import ApiKey, User
from ..security import decode_token


def check_trigger_body(request: Request, body: Any = None) -> None:
    """公开触发端点（API Key / Webhook）请求体大小检查（P3 DoS 防护）。

    优先读 Content-Length 头（body 未解析前即可快速拒绝）；头缺失
    （chunked 等）时用已解析 body 的 JSON 序列化字节数兜底。超限抛
    413 Payload Too Large，detail 说明上限。与限流（429）区分：
    413 是体量、429 是频率。

    上限来自 settings.max_trigger_body_bytes（环境变量
    DATASAIL_MAX_TRIGGER_BODY_BYTES 可调，0 = 不限）。
    """
    limit = settings.max_trigger_body_bytes
    if limit <= 0:
        return
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"触发请求体超过上限 {limit} 字节（{limit // (1024 * 1024)} MB），请减小请求体或调整 DATASAIL_MAX_TRIGGER_BODY_BYTES",
        )
    if body is None:
        return
    try:
        size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        size = len(str(body).encode("utf-8"))
    if size > limit:
        raise HTTPException(
            status_code=413,
            detail=f"触发请求体超过上限 {limit} 字节（{limit // (1024 * 1024)} MB），请减小请求体或调整 DATASAIL_MAX_TRIGGER_BODY_BYTES",
        )


def get_current_user(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    payload = decode_token(authorization[7:])
    if not payload:
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    # Run41-A：2FA 临时票据（purpose=2fa）不是正式登录凭证，一律拒绝——
    # 杜绝「密码正确后拿临时票据当正式 token 调业务接口」
    # Run45-D：2FA 绑定临时票据（purpose=2fa_setup）同口径拒绝（仅绑定端点接受）
    if payload.get("purpose") in ("2fa", "2fa_setup"):
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    user = db.get(User, int(payload["sub"]))
    if not user:
        raise HTTPException(status_code=401, detail="用户不存在")
    if not user.is_active:
        raise HTTPException(status_code=401, detail="账号已被禁用")
    # Run36-A token 撤销校验：JWT 携带的签发时版本（tv）与 DB 当前版本不一致
    # → 该 token 已被强制下线（未过期也失效）。旧格式 token 无 tv claim → 0，
    # 未撤销过的用户（版本 0）正常放行。
    if payload.get("tv", 0) != (user.token_version or 0):
        raise HTTPException(status_code=401, detail="登录会话已被强制下线，请重新登录")
    # Run41-A 会话行校验：token 携带 sid 时该行必须存在（登出/自助下线/管理员
    # 清会话后行被删 = 该设备下线，立即 401）。无 sid 的旧格式 token 不查表，
    # 保持升级兼容（仅能按 tv 整体撤销，无法单设备下线）。
    sid = payload.get("sid")
    if sid is not None:
        from ..models import UserSession

        row = (
            db.query(UserSession)
            .filter(UserSession.id == sid, UserSession.user_id == user.id)
            .first()
        )
        if row is None:
            raise HTTPException(status_code=401, detail="登录会话已失效，请重新登录")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def can_access(user: User, resource, db: Session = None, need: str | None = None) -> bool:
    """资源可见性判定（orgspace P1-C 扩展点，00 文档 §5 归属规则冻结）。

    四分支：
    1) 平台超管：可见全部（现状语义不变）；
    2) 组织资源（resource.org_id 非空）：成员即可见（owner/admin/editor/viewer
       四角色读权一致；写/删权由 need="write"/"delete" 收口，viewer 拒绝）；
    3) 个人空间（org_id 为空）：仅创建者本人可见（存量路径行为完全不变）；
    4) need 判定：显式传 "read"/"write"/"delete" 按对应口径；缺省时按 db 是否
       提供推断——传了 db 即组织感知读判定（P1-C 原语义，探针端点兼容），
       未传 db 走个人空间旧口径（存量调用方零改动，不查成员关系）。

    P2-D 读路径接线约定：六路由读端点传 db（need 缺省或 "read"）；写/删路径
    必须显式传 need="write"/"delete"（viewer 拒绝），由 P2-E 落地。

    org_id 属性按 00 文档 §5 契约先行读取（getattr 容缺）：模型无该属性 →
    None → 走个人空间原语义，零破坏。
    """
    if user.is_admin:
        return True
    if need is None:
        need = "read" if db is not None else "legacy"
    if need == "legacy":
        # 存量兼容口径：不查组织成员关系，维持「仅本人资源」旧语义
        return resource.owner_id is not None and resource.owner_id == user.id
    org_id = getattr(resource, "org_id", None)
    if org_id is not None:
        role = org_role(db, user.id, org_id)
        if need == "read":
            return role is not None
        if need == "write":
            return role in ("owner", "admin", "editor")
        if need == "delete":
            return role in ("owner", "admin") or (
                role == "editor"
                and resource.owner_id is not None
                and resource.owner_id == user.id
            )
        return False
    return resource.owner_id is not None and resource.owner_id == user.id


def can_write(user: User, resource, db: Session = None) -> bool:
    """资源写权判定（orgspace P1-C 新增，与 can_access 同点扩展）。

    组织资源（org_id 非空）：viewer 只读 → False，owner/admin/editor 可写；
    个人空间（org_id 空）：仅创建者本人（存量语义）；超管恒 True。
    db 供成员角色查询；契约先行期 resource 无 org_id 属性时走个人空间原语义。

    P2-D 起与 can_access(need="write") 等价，保留为独立别名供 P2-E 写路径
    挂钩使用（语义命名更直白）。
    """
    return can_access(user, resource, db=db, need="write")


def org_role(
    db: Session | None,
    user_id: int,
    org_id: int,
) -> str | None:
    """查用户在某组织内的成员角色（00 文档 §5：角色挂成员关系行而非用户上）。

    返回 'owner'/'admin'/'editor'/'viewer' 或 None（非成员）。db=None 时
    直接返回 None（无会话即无从校验，按非成员处理——不信任调用方自证）。
    """
    if db is None:
        return None
    from ..models import OrgMember

    row = (
        db.query(OrgMember.role)
        .filter(OrgMember.org_id == org_id, OrgMember.user_id == user_id)
        .first()
    )
    return row[0] if row else None


def org_context(
    x_org_id: str = Header(default=""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> tuple[Any | None, str | None]:
    """组织上下文依赖（X-Org-Id 请求头解析，00 文档 §7 关键决策冻结）。

    - 头缺省/空 = 个人空间 → (None, None)，存量行为完全不变；
    - 带头 = 必须是当前用户已入的组织，返回 (org, role)；
      伪造 id / 非成员 / 组织不存在一律 404（不泄露存在性）;
    - 非法格式（非正整数）同 404 口径。每次请求实查 org_members 表，
      不信任前端缓存状态（§9 伪造防御）。

    用法：def endpoint(ctx=Depends(org_context)): org, role = ctx
    """
    from ..models import Organization

    raw = (x_org_id or "").strip()
    if not raw:
        return (None, None)
    try:
        org_id = int(raw)
    except ValueError:
        raise HTTPException(status_code=404, detail="组织不存在")
    if org_id <= 0 or str(org_id) != raw:
        raise HTTPException(status_code=404, detail="组织不存在")
    org = db.get(Organization, org_id)
    role = org_role(db, user.id, org_id)
    if org is None or role is None:
        # 非成员与不存在统一 404——不区分「组织在但没资格」与「组织不在」
        raise HTTPException(status_code=404, detail="组织不存在")
    return (org, role)


def get_owned_or_404(
    db: Session,
    model,
    resource_id: int,
    user: User,
    include_deleted: bool = False,
):
    """按 id 取资源并做归属校验：不存在或无权访问统一 404（不泄露存在性）。

    include_deleted=False（默认）：带 deleted_at 字段的模型（H6 流程软删除），
    已软删除的资源同样 404——回收站之外的引用语义（详情/运行/分享/定时任务）一致。

    orgspace P2-D：归属校验走 can_access(need="read", db=db)——组织资源
    （org_id 非空）对全体成员可见（viewer 只读，写/删由 P2-E 收口），个人
    空间资源仅创建者本人。get 详情类端点全部经由此函数，无需逐点改造。
    """
    resource = db.get(model, resource_id)
    if not resource or not can_access(user, resource, db=db, need="read"):
        raise HTTPException(status_code=404, detail="资源不存在")
    if not include_deleted and getattr(resource, "deleted_at", None) is not None:
        raise HTTPException(status_code=404, detail="资源不存在")
    return resource


def org_ids_of(db: Session, user: User) -> list[int]:
    """用户已入组织 id 集合（orgspace P2-D 列表过滤辅助）。

    空列表 = 用户未入任何组织，调用方据此跳过 OR 分支（IN () 空集在
    SQLAlchemy 里恒 False，行为正确但显式短路更省一次查询拼接）。
    """
    from ..models import OrgMember

    return [
        row[0]
        for row in db.query(OrgMember.org_id)
        .filter(OrgMember.user_id == user.id)
        .all()
    ]


def resolve_org_id(x_org_id: str, db: Session, user: User) -> int | None:
    """X-Org-Id 头 → 组织 id 或 None（个人空间）。伪造/非成员/非法格式 404。

    列表端点专用的 org_context 轻量版（org_context 返回完整组织对象+角色，
    列表过滤只需要 id）。校验口径与 org_context 完全一致：非正整数/带前导零
    等非法格式、组织不存在、非成员一律 404 不泄露存在性；每次请求实查
    org_members 表，不信任前端缓存状态（00 文档 §9）。
    """
    raw = (x_org_id or "").strip()
    if not raw:
        return None
    try:
        org_id = int(raw)
    except ValueError:
        raise HTTPException(status_code=404, detail="组织不存在")
    if org_id <= 0 or str(org_id) != raw:
        raise HTTPException(status_code=404, detail="组织不存在")
    from ..models import Organization

    if (
        db.get(Organization, org_id) is None
        or org_role(db, user.id, org_id) is None
    ):
        raise HTTPException(status_code=404, detail="组织不存在")
    return org_id


def resolve_api_key(
    authorization: str = Header(default=""),
    x_api_key: str = Header(default=""),
    db: Session = Depends(get_db),
) -> ApiKey:
    token = ""
    if authorization.startswith("Bearer "):
        token = authorization[7:]
    elif x_api_key:
        token = x_api_key
    if not token:
        raise HTTPException(status_code=401, detail="缺少 API Key")
    key_hash = hashlib.sha256(token.encode()).hexdigest()
    api_key = db.query(ApiKey).filter(ApiKey.key_hash == key_hash).first()
    if not api_key:
        raise HTTPException(status_code=401, detail="API Key 无效")
    # 归属账号校验：账号被删除/禁用后，其 API Key 必须一并失效（否则禁用用户
    # 仍能通过 Key 调开放端口，形成越权通道）
    owner = db.get(User, api_key.owner_id) if api_key.owner_id is not None else None
    if owner is None or not owner.is_active:
        raise HTTPException(status_code=403, detail="API Key 已失效（所属账号被禁用）")
    return api_key


def resolve_open_caller(
    authorization: str = Header(default=""),
    x_api_key: str = Header(default=""),
    db: Session = Depends(get_db),
    request: Request = None,  # noqa: ANN001 — FastAPI 注入；旧版不支持 Request | None 依赖
    flow_id: int | None = None,
) -> tuple[str, ApiKey | User]:
    """开放端口调用方：API Key 或登录态（JWT）均可，返回 ("key", ApiKey) 或 ("user", User)。

    外部调用方用 API Key（与账号完全隔离）；站内「调试台」用登录态直接调，
    流程归属校验由调用方负责（与 debug-run 同级权限，不越权）。
    Run32-D：鉴权失败（缺凭证/无效 Key/JWT）在此落审计（action=open_auth_fail，
    IP 必记），失败发生在依赖解析期、路由体不会执行，审计行独立 commit。
    """
    token = ""
    if authorization.startswith("Bearer "):
        token = authorization[7:]
    elif x_api_key:
        token = x_api_key
    if not token:
        _audit_open_auth_fail(db, request, flow_id, "缺少 API Key 或登录凭证")
        raise HTTPException(status_code=401, detail="缺少 API Key 或登录凭证")
    # 1) API Key 优先（哈希查找）
    key_hash = hashlib.sha256(token.encode()).hexdigest()
    api_key = db.query(ApiKey).filter(ApiKey.key_hash == key_hash).first()
    if api_key:
        return ("key", api_key)
    # 2) 登录态 JWT
    payload = decode_token(token)
    if payload:
        user = db.get(User, int(payload["sub"]))
        # Run36-A：被强制下线的用户 JWT 同样失效（tv 与 DB 版本不一致即拒绝），
        # 避免「禁用/踢人后仍可经开放端口用旧 token 调流程」的越权通道
        # Run41-A：2FA 临时票据（purpose=2fa）拒绝；携带 sid 的 token 需会话行
        # 存在（登出/自助下线后开放端口同步失效），无 sid 旧 token 保持兼容
        # Run45-D：2FA 绑定临时票据（purpose=2fa_setup）同口径拒绝
        if (
            user
            and user.is_active
            and payload.get("purpose") not in ("2fa", "2fa_setup")
            and payload.get("tv", 0) == (user.token_version or 0)
        ):
            sid = payload.get("sid")
            session_ok = True
            if sid is not None:
                from ..models import UserSession

                session_ok = (
                    db.query(UserSession)
                    .filter(UserSession.id == sid, UserSession.user_id == user.id)
                    .first()
                    is not None
                )
            if session_ok:
                return ("user", user)
    _audit_open_auth_fail(db, request, flow_id, "API Key 无效或登录已过期")
    raise HTTPException(status_code=401, detail="API Key 无效或登录已过期")


def _audit_open_auth_fail(
    db: Session, request: Request | None, flow_id: int | None, reason: str
) -> None:
    """开放端口鉴权失败审计：action=open_auth_fail，resource_id=flow_id，IP 必记。

    Run32-D 节流设计：失败时 Key 未知（哈希未命中），无法按 Key 归类，
    按 IP 节流（同 IP 每分钟最多 1 条）——恶意探测（错 Key 轮换）不会撑爆
    audit_logs，而每次探测的 IP/时间/原因故事首条即被记录，配合登录限速兜底。
    独立 commit：依赖解析失败的请求路由体不会执行，不 commit 审计行会随
    session 关闭丢失。
    """
    from ..audit import RESOURCE_OPEN, client_ip, write_audit_throttled

    ip = client_ip(request)
    write_audit_throttled(
        db,
        bucket=f"open:authfail:{ip}",
        user=None,
        action="open_auth_fail",
        resource_type=RESOURCE_OPEN,
        resource_id=flow_id,
        detail={"ip": ip, "reason": reason},
        ip=ip,
    )
    db.commit()
