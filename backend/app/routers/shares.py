"""公开只读分享视图：GET /share/{token}（不鉴权）。

返回脱敏后的流程视图（数据源引用置空 + 敏感配置键擦除），
供他人查看 / 复制为自己的流程（复制走 /api/flows/import）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Flow, FlowShare
from ..share import hash_token, is_expired, sanitize_for_share

router = APIRouter(prefix="/share", tags=["share"])


@router.get("/{token}")
def view_shared_flow(token: str, db: Session = Depends(get_db)):
    share = db.query(FlowShare).filter(FlowShare.token_hash == hash_token(token)).first()
    if share is None or is_expired(share.expires_at):
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    flow = db.get(Flow, share.flow_id)
    if flow is None or flow.archived:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    dsl, warnings = sanitize_for_share(flow.dsl)
    return {
        "name": flow.name,
        "description": flow.description,
        "dsl": dsl,
        "current_version": flow.current_version,
        "warnings": warnings,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "created_at": share.created_at.isoformat() if share.created_at else None,
    }
