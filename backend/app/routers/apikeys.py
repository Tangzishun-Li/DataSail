"""API Key 管理：作用域（绑定流程）、过期、限流。审计只记名称不落 Key 明文。"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import ApiKey, Flow, User
from ..schemas import ApiKeyBatchRequest, ApiKeyCreate, ApiKeyCreated, ApiKeyOut, ApiKeyUpdate
from ..security import generate_api_key
from .deps import can_access, get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/apikeys", tags=["apikeys"])
# Run23-E：批量操作按需求文档挂在 /api/keys 前缀（与 /api/apikeys 单条端点并存）
batch_router = APIRouter(prefix="/api/keys", tags=["apikeys"])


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
    raw = generate_api_key()
    key_hash = hashlib.sha256(raw.encode()).hexdigest()
    api_key = ApiKey(
        name=body.name,
        key_hash=key_hash,
        key_prefix=raw[:10],
        flow_id=body.flow_id,
        expires_at=body.expires_at,
        rate_limit_per_minute=body.rate_limit_per_minute,
        owner_id=user.id,
    )
    db.add(api_key)
    db.flush()
    # 只记名称/作用域，Key 明文绝不落审计
    write_audit(
        db, user, "create", "api_key", api_key.id,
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


@batch_router.post("/batch-delete")
def batch_delete_keys(
    body: ApiKeyBatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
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
    return {"updated": 0, "deleted": deleted, "skipped": skipped}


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
