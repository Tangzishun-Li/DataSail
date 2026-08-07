"""API Key 管理：作用域（绑定流程）、过期、限流。"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ApiKey, Flow
from ..schemas import ApiKeyCreate, ApiKeyCreated, ApiKeyOut
from ..security import generate_api_key
from .deps import get_current_user

router = APIRouter(prefix="/api/apikeys", tags=["apikeys"])


@router.get("", response_model=list[ApiKeyOut])
def list_keys(db: Session = Depends(get_db), _=Depends(get_current_user)):
    return db.query(ApiKey).order_by(ApiKey.id.desc()).all()


@router.post("", response_model=ApiKeyCreated, status_code=201)
def create_key(body: ApiKeyCreate, db: Session = Depends(get_db), _=Depends(get_current_user)):
    if body.flow_id is not None:
        flow = db.get(Flow, body.flow_id)
        if not flow:
            raise HTTPException(status_code=404, detail="绑定的流程不存在")
    raw = generate_api_key()
    key_hash = hashlib.sha256(raw.encode()).hexdigest()
    api_key = ApiKey(
        name=body.name,
        key_hash=key_hash,
        key_prefix=raw[:10],
        flow_id=body.flow_id,
        expires_at=body.expires_at,
        rate_limit_per_minute=body.rate_limit_per_minute,
    )
    db.add(api_key)
    db.commit()
    db.refresh(api_key)
    return ApiKeyCreated(**ApiKeyOut.model_validate(api_key).model_dump(), key=raw)


@router.patch("/{key_id}", response_model=ApiKeyOut)
def toggle_key(key_id: int, enabled: bool, db: Session = Depends(get_db), _=Depends(get_current_user)):
    api_key = db.get(ApiKey, key_id)
    if not api_key:
        raise HTTPException(status_code=404, detail="API Key 不存在")
    api_key.enabled = enabled
    db.commit()
    db.refresh(api_key)
    return api_key


@router.delete("/{key_id}", status_code=204)
def delete_key(key_id: int, db: Session = Depends(get_db), _=Depends(get_current_user)):
    api_key = db.get(ApiKey, key_id)
    if not api_key:
        raise HTTPException(status_code=404, detail="API Key 不存在")
    db.delete(api_key)
    db.commit()
