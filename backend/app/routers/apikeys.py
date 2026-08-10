"""API Key 管理：作用域（绑定流程）、过期、限流。审计只记名称不落 Key 明文。"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import ApiKey, Flow, User
from ..schemas import ApiKeyCreate, ApiKeyCreated, ApiKeyOut, ApiKeyUpdate
from ..security import generate_api_key
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/apikeys", tags=["apikeys"])


def _key_secret(raw: str) -> tuple[str, str]:
    """密钥体 → (sha256 哈希, 前 10 位前缀)。create / rotate 共用同一套生成逻辑。"""
    return hashlib.sha256(raw.encode()).hexdigest(), raw[:10]


def _issue_key_record(
    db: Session,
    *,
    name: str,
    flow_id: int | None,
    expires_at,
    rate_limit_per_minute: int,
    owner_id: int,
) -> tuple[ApiKey, str]:
    """生成新密钥体并构造 ApiKey 记录（明文仅本次返回，落库只存 sha256 哈希）。"""
    raw = generate_api_key()
    key_hash, key_prefix = _key_secret(raw)
    api_key = ApiKey(
        name=name,
        key_hash=key_hash,
        key_prefix=key_prefix,
        flow_id=flow_id,
        expires_at=expires_at,
        rate_limit_per_minute=rate_limit_per_minute,
        owner_id=owner_id,
    )
    db.add(api_key)
    db.flush()
    return api_key, raw


@router.get("", response_model=list[ApiKeyOut])
def list_api_keys(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(ApiKey)
    if not user.is_admin:
        q = q.filter(ApiKey.owner_id == user.id)
    return q.order_by(ApiKey.id.desc()).all()


@router.post("", response_model=ApiKeyCreated, status_code=201)
def create_api_key(body: ApiKeyCreate, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if body.flow_id is not None:
        # 绑定的流程必须在自己的可见范围内（管理员全量）
        get_owned_or_404(db, Flow, body.flow_id, user)
    api_key, raw = _issue_key_record(
        db,
        name=body.name,
        flow_id=body.flow_id,
        expires_at=body.expires_at,
        rate_limit_per_minute=body.rate_limit_per_minute,
        owner_id=user.id,
    )
    # 只记名称/作用域，Key 明文绝不落审计
    write_audit(
        db, user, "create", "api_key", api_key.id,
        {"name": api_key.name, "flow_id": api_key.flow_id}, ip=client_ip(request),
    )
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
        {"name": api_key.name, "flow_id": api_key.flow_id}, ip=client_ip(request),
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
        write_audit(
            db, user, "enable" if enabled else "disable", "api_key", api_key.id,
            {"name": api_key.name}, ip=client_ip(request),
        )
    if body is not None:
        updates = body.model_dump(exclude_unset=True)
        if updates.get("flow_id") is not None:
            # 绑定的流程必须在自己的可见范围内（管理员全量）
            get_owned_or_404(db, Flow, updates["flow_id"], user)
        for field, value in updates.items():
            setattr(api_key, field, value)
    db.commit()
    db.refresh(api_key)
    return api_key


@router.delete("/{key_id}", status_code=204)
def delete_api_key(key_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    api_key = get_owned_or_404(db, ApiKey, key_id, user)
    name = api_key.name
    db.delete(api_key)
    write_audit(db, user, "delete", "api_key", api_key.id, {"name": name}, ip=client_ip(request))
    db.commit()
