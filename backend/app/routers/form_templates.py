"""表单模板 CRUD API（Run65 P4-1 + P4-2）。

端点：
  GET    /api/form-templates          — 列出模板（支持 ?category=system|custom）
  POST   /api/form-templates          — 创建自定义模板
  DELETE /api/form-templates/{id}     — 删除自定义模板（系统模板不可删）
  POST   /api/form-templates/{id}/apply — 从模板创建表单
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, FormTemplate, User, _now
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/form-templates", tags=["form-templates"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class TemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = ""
    definition: dict[str, Any]
    settings: dict[str, Any] = Field(default_factory=dict)
    icon: str = "📋"


class ApplyTemplateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=256)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _template_response(t: FormTemplate) -> dict:
    """构建模板列表返回体。"""
    fields = (t.definition or {}).get("fields") or []
    return {
        "id": t.id,
        "name": t.name,
        "description": t.description,
        "category": t.category,
        "icon": t.icon,
        "field_count": len(fields),
        "is_system": bool(t.is_system),
        "owner_id": t.owner_id,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------

@router.get("")
def list_templates(
    category: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/form-templates — 列出模板。"""
    query = db.query(FormTemplate)
    if category:
        query = query.filter(FormTemplate.category == category)
    else:
        # 默认：系统模板 + 当前用户的自定义模板
        query = query.filter(
            (FormTemplate.is_system == 1) | (FormTemplate.owner_id == user.id)
        )
    items = query.order_by(FormTemplate.created_at.desc()).all()
    return {"items": [_template_response(t) for t in items]}


@router.post("", status_code=201)
def create_template(
    body: TemplateCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/form-templates — 创建自定义模板。"""
    # 校验 definition
    fields = body.definition.get("fields")
    if not isinstance(fields, list) or len(fields) == 0:
        raise HTTPException(422, "definition.fields 必须是非空数组")
    tpl = FormTemplate(
        name=body.name,
        description=body.description,
        category="custom",
        icon=body.icon,
        definition=body.definition,
        settings=body.settings,
        is_system=0,
        owner_id=user.id,
    )
    db.add(tpl)
    db.commit()
    db.refresh(tpl)
    return _template_response(tpl)


@router.delete("/{template_id}", status_code=204)
def delete_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/form-templates/{id} — 删除自定义模板。"""
    tpl = get_owned_or_404(db, FormTemplate, template_id, user)
    if tpl.is_system:
        raise HTTPException(400, "系统模板不可删除")
    db.delete(tpl)
    db.commit()


@router.post("/{template_id}/apply", status_code=201)
def apply_template(
    template_id: int,
    body: ApplyTemplateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/form-templates/{id}/apply — 从模板创建新表单。"""
    tpl = db.query(FormTemplate).filter(FormTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(404, "模板不存在")
    # 检查权限：系统模板所有人可用，自定义模板仅 owner 可用
    if not tpl.is_system and tpl.owner_id != user.id:
        raise HTTPException(403, "无权使用此模板")

    # name 唯一性
    if db.query(Form).filter(Form.name == body.name).first():
        raise HTTPException(409, f"表单名称 '{body.name}' 已存在")

    form = Form(
        name=body.name,
        title=body.title,
        description=tpl.description,
        definition=tpl.definition,
        settings=tpl.settings,
        status="draft",
        owner_id=user.id,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return {
        "id": form.id,
        "name": form.name,
        "title": form.title,
        "status": form.status,
        "created_at": form.created_at.isoformat(),
    }
