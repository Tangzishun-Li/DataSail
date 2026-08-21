"""表单数据开放 API（P5-5）。

管理端：CRUD 表单 API Key（/api/forms/{id}/apikeys）。
开放端：GET /api/open/form/{form_id}/data（Bearer Token 鉴权）。
"""
from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..models.api_key import FormApiKey
from ..models.forms import Form, FormResponse
from ..security import generate_api_key
from .deps import get_current_user, get_owned_or_404

# ── 管理端路由（需要登录态） ──

form_apikeys_router = APIRouter(
    prefix="/api/forms", tags=["form-apikeys"]
)

# ── 开放端路由（Bearer Token 鉴权） ──

form_open_data_router = APIRouter(
    prefix="/api/open/form", tags=["form-open-data"]
)


# ── 请求/响应模型 ──


class FormApiKeyCreate(BaseModel):
    name: str
    expires_at: str | None = None  # ISO datetime or None


class FormApiKeyOut(BaseModel):
    id: int
    name: str
    key_prefix: str
    form_id: int
    expires_at: str | None
    enabled: bool
    created_at: str
    last_used_at: str | None


class FormApiKeyCreated(FormApiKeyOut):
    key: str  # 明文，仅创建时返回一次


class OpenFormDataResponse(BaseModel):
    form_id: int
    total: int
    data: list[dict[str, Any]]


# ── 辅助函数 ──


def _hash_key(raw: str) -> tuple[str, str]:
    """plaintext → (sha256_hash, prefix)。"""
    return hashlib.sha256(raw.encode()).hexdigest(), raw[:8]


def _verify_form_key(
    form_id: int,
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> FormApiKey:
    """验证表单 API Key 并返回 FormApiKey 记录。

    用于 /api/open/form/{form_id}/data 端点。
    """
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    token = authorization[7:]
    key_hash = hashlib.sha256(token.encode()).hexdigest()
    api_key = db.query(FormApiKey).filter(FormApiKey.key_hash == key_hash).first()
    if not api_key:
        raise HTTPException(status_code=401, detail="API Key 无效")
    if not api_key.enabled:
        raise HTTPException(status_code=403, detail="API Key 已禁用")
    if api_key.expires_at:
        exp = api_key.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="API Key 已过期")
    if api_key.form_id != form_id:
        raise HTTPException(status_code=403, detail="API Key 无权访问此表单")
    # 更新 last_used_at
    api_key.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return api_key


# ── 管理端端点 ──


@form_apikeys_router.post(
    "/{form_id}/apikeys", response_model=FormApiKeyCreated, status_code=201
)
def create_form_apikey(
    form_id: int,
    body: FormApiKeyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """为表单创建数据开放 API Key（返回明文 key，仅显示一次）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    raw = generate_api_key()
    key_hash, key_prefix = _hash_key(raw)
    expires_at = None
    if body.expires_at:
        try:
            expires_at = datetime.fromisoformat(body.expires_at)
        except ValueError:
            raise HTTPException(status_code=422, detail="expires_at 格式无效")
    api_key = FormApiKey(
        form_id=form.id,
        name=body.name,
        key_hash=key_hash,
        key_prefix=key_prefix,
        expires_at=expires_at,
        enabled=True,
        owner_id=user.id,
    )
    db.add(api_key)
    db.commit()
    db.refresh(api_key)
    return FormApiKeyCreated(
        id=api_key.id,
        name=api_key.name,
        key_prefix=api_key.key_prefix,
        form_id=api_key.form_id,
        expires_at=api_key.expires_at.isoformat() if api_key.expires_at else None,
        enabled=api_key.enabled,
        created_at=api_key.created_at.isoformat(),
        last_used_at=None,
        key=raw,
    )


@form_apikeys_router.get(
    "/{form_id}/apikeys", response_model=list[FormApiKeyOut]
)
def list_form_apikeys(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列出表单的所有 API Key（显示 hash 前缀 + 创建时间）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    keys = (
        db.query(FormApiKey)
        .filter(FormApiKey.form_id == form.id)
        .order_by(FormApiKey.id.desc())
        .all()
    )
    return [
        FormApiKeyOut(
            id=k.id,
            name=k.name,
            key_prefix=k.key_prefix,
            form_id=k.form_id,
            expires_at=k.expires_at.isoformat() if k.expires_at else None,
            enabled=k.enabled,
            created_at=k.created_at.isoformat(),
            last_used_at=k.last_used_at.isoformat() if k.last_used_at else None,
        )
        for k in keys
    ]


@form_apikeys_router.delete(
    "/{form_id}/apikeys/{key_id}", status_code=204
)
def delete_form_apikey(
    form_id: int,
    key_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """删除表单 API Key。"""
    form = get_owned_or_404(db, Form, form_id, user)
    api_key = db.get(FormApiKey, key_id)
    if not api_key or api_key.form_id != form.id:
        raise HTTPException(status_code=404, detail="API Key 不存在")
    db.delete(api_key)
    db.commit()


# ── 开放端点 ──


@form_open_data_router.get("/{form_id}/data")
def get_form_open_data(
    form_id: int,
    format: str = Query(default="json", description="json 或 csv"),
    limit: int = Query(default=100, ge=1, le=10000),
    offset: int = Query(default=0, ge=0),
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
):
    """开放数据端点：通过 API Key 获取表单回复数据。

    Header: Authorization: Bearer <api_key>
    支持 format=json(默认)/csv，支持分页 limit/offset。
    返回: { form_id, total, data: [...responses...] }
    """
    _verify_form_key(form_id, authorization, db)

    form = db.get(Form, form_id)
    if not form:
        raise HTTPException(status_code=404, detail="表单不存在")

    q = db.query(FormResponse).filter(FormResponse.form_id == form_id)
    total = q.count()
    responses = (
        q.order_by(FormResponse.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    data = [
        {
            "id": r.id,
            "answers": r.answers,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in responses
    ]

    if format == "csv":
        return _build_csv_response(data, form)

    return {"form_id": form_id, "total": total, "data": data}


def _build_csv_response(data: list[dict], form: Form) -> StreamingResponse:
    """将回复数据转为 CSV StreamingResponse。"""
    # 收集所有字段名
    all_field_ids: list[str] = []
    seen: set[str] = set()
    for row in data:
        for fid in row.get("answers", {}):
            if fid not in seen:
                all_field_ids.append(fid)
                seen.add(fid)

    # 尝试从表单定义获取字段标签
    fields_def = (form.definition or {}).get("fields", [])
    label_map = {f.get("id", ""): f.get("label", f.get("id", "")) for f in fields_def}

    def generate():
        output = io.StringIO()
        writer = csv.writer(output)
        # 表头
        header = ["回复ID", "状态", "提交时间"]
        for fid in all_field_ids:
            header.append(label_map.get(fid, fid))
        writer.writerow(header)
        # 数据行
        for row in data:
            csv_row = [
                row.get("id", ""),
                row.get("status", ""),
                row.get("created_at", ""),
            ]
            answers = row.get("answers", {})
            for fid in all_field_ids:
                val = answers.get(fid, "")
                if isinstance(val, (dict, list)):
                    import json
                    val = json.dumps(val, ensure_ascii=False)
                csv_row.append(val)
            writer.writerow(csv_row)
            yield output.getvalue()
            output.truncate(0)
            output.seek(0)

    return StreamingResponse(
        generate(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=form_{form.id}_data.csv"},
    )
