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


def can_access(user: User, resource) -> bool:
    """管理员可见全部；普通用户仅可见自己创建的资源。"""
    if user.is_admin:
        return True
    return resource.owner_id is not None and resource.owner_id == user.id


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
    """
    resource = db.get(model, resource_id)
    if not resource or not can_access(user, resource):
        raise HTTPException(status_code=404, detail="资源不存在")
    if not include_deleted and getattr(resource, "deleted_at", None) is not None:
        raise HTTPException(status_code=404, detail="资源不存在")
    return resource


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
