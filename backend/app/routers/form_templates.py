"""表单模板 CRUD API（Run65 P4-1 + P4-2）+ 模板市场（P11-1）。

端点：
  GET    /api/form-templates          — 列出模板（支持 ?category=system|custom）
  POST   /api/form-templates          — 创建自定义模板
  DELETE /api/form-templates/{id}     — 删除自定义模板（系统模板不可删）
  POST   /api/form-templates/{id}/apply — 从模板创建表单

P11-1 模板市场（发布/发现/安装社区模板）：
  POST   /api/form-templates/{id}/publish    — 发布到市场
  POST   /api/form-templates/{id}/unpublish  — 从市场下架
  GET    /api/form-templates/marketplace     — 公开模板列表（q/sort）
  GET    /api/form-templates/{id}/detail     — 完整定义（public 或 owner）
  POST   /api/form-templates/{id}/install    — 复制为本人自定义模板
"""
from __future__ import annotations

from datetime import datetime, timezone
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
        "is_public": bool(t.is_public),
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


# ---------------------------------------------------------------------------
# P11-1 模板市场（发布 / 发现 / 安装）
# ---------------------------------------------------------------------------

class TemplatePublishRequest(BaseModel):
    """发布到市场时的可选简介（≤500 字，覆盖模板 description 展示）。"""
    summary: str | None = Field(default=None, max_length=500)


def _market_item(t: FormTemplate, publisher: User | None) -> dict:
    """市场列表返回体（含 field_count/downloads/发布者昵称）。"""
    fields = (t.definition or {}).get("fields") or []
    pname = None
    if publisher is not None:
        pname = publisher.nickname if publisher.nickname else publisher.username
    return {
        "id": t.id,
        "name": t.name,
        "description": t.description,
        "icon": t.icon,
        "category": t.category,
        "field_count": len(fields),
        "downloads": t.downloads or 0,
        "publisher_name": pname,
        "published_at": t.published_at.isoformat() if t.published_at else None,
    }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@router.post("/{template_id}/publish")
def publish_template(
    template_id: int,
    body: TemplatePublishRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/form-templates/{id}/publish — 发布到市场。

    仅 owner 本人且非系统模板；否则 403。置 is_public=1、published_at=now。
    """
    tpl = db.query(FormTemplate).filter(FormTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(404, "模板不存在")
    # 管理员可发布自己的（owner 校验按 can_access 同口径：管理员可见全部，
    # 但「仅 owner 本人」语义要求归属——系统模板一律不可发布）
    if tpl.is_system:
        raise HTTPException(403, "系统模板不可发布到市场")
    if tpl.owner_id != user.id:
        raise HTTPException(403, "无权发布他人模板")
    if body and body.summary is not None:
        tpl.description = body.summary
    tpl.is_public = 1
    if not tpl.published_at:
        tpl.published_at = _utcnow()
    db.commit()
    db.refresh(tpl)
    return {
        "id": tpl.id,
        "is_public": bool(tpl.is_public),
        "published_at": tpl.published_at.isoformat() if tpl.published_at else None,
    }


@router.post("/{template_id}/unpublish")
def unpublish_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/form-templates/{id}/unpublish — 从市场下架（同 publish 权限）。"""
    tpl = db.query(FormTemplate).filter(FormTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(404, "模板不存在")
    if tpl.is_system:
        raise HTTPException(403, "系统模板不可操作")
    if tpl.owner_id != user.id:
        raise HTTPException(403, "无权下架他人模板")
    tpl.is_public = 0
    db.commit()
    return {"id": tpl.id, "is_public": False}


@router.get("/marketplace")
def marketplace(
    q: str | None = Query(default=None),
    sort: str = Query(default="latest", pattern="^(latest|downloads)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/form-templates/marketplace — 公开模板列表。

    仅 is_public=1；q 对 name/description 模糊过滤；
    sort=latest（默认，按 published_at 倒序）| downloads（按 downloads 倒序）。
    """
    query = db.query(FormTemplate).filter(FormTemplate.is_public == 1)
    if q:
        like = f"%{q}%"
        query = query.filter((FormTemplate.name.like(like)) | (FormTemplate.description.like(like)))
    if sort == "downloads":
        items = query.order_by(FormTemplate.downloads.desc(), FormTemplate.id.desc()).all()
    else:
        items = query.order_by(FormTemplate.published_at.desc(), FormTemplate.id.desc()).all()
    # 发布者昵称（nickname 优先，回退 username；owner 已删则 None）
    owner_ids = {t.owner_id for t in items if t.owner_id is not None}
    owners = {}
    if owner_ids:
        for u in db.query(User).filter(User.id.in_(owner_ids)).all():
            owners[u.id] = u
    return {"items": [_market_item(t, owners.get(t.owner_id)) for t in items]}


@router.get("/{template_id}/detail")
def template_detail(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/form-templates/{id}/detail — 完整定义+设置。

    仅 is_public=1 或 owner 本人（管理员同 owner 口径）；否则 403。
    """
    tpl = db.query(FormTemplate).filter(FormTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(404, "模板不存在")
    if not tpl.is_public and tpl.owner_id != user.id and not user.is_admin:
        raise HTTPException(403, "无权查看此模板详情")
    fields = (tpl.definition or {}).get("fields") or []
    return {
        "id": tpl.id,
        "name": tpl.name,
        "description": tpl.description,
        "icon": tpl.icon,
        "category": tpl.category,
        "field_count": len(fields),
        "definition": tpl.definition,
        "settings": tpl.settings or {},
        "is_public": bool(tpl.is_public),
        "downloads": tpl.downloads or 0,
        "owner_id": tpl.owner_id,
        "created_at": tpl.created_at.isoformat() if tpl.created_at else None,
    }


@router.post("/{template_id}/install", status_code=201)
def install_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/form-templates/{id}/install — 安装为本人自定义模板副本。

    把公共模板复制一份为当前用户自定义模板：name=f"{tpl.name} 的副本"，
    与本人已有模板重名时追加时间戳后缀；downloads+=1；返回新模板 201。
    非 public 且非 owner → 403。
    """
    tpl = db.query(FormTemplate).filter(FormTemplate.id == template_id).first()
    if not tpl:
        raise HTTPException(404, "模板不存在")
    if not tpl.is_public and tpl.owner_id != user.id and not user.is_admin:
        raise HTTPException(403, "无权安装此模板")

    new_name = f"{tpl.name} 的副本"
    if db.query(FormTemplate).filter(FormTemplate.name == new_name, FormTemplate.owner_id == user.id).first():
        stamp = _utcnow().strftime("%Y%m%d%H%M%S")
        new_name = f"{new_name}_{stamp}"

    copy = FormTemplate(
        name=new_name,
        description=tpl.description,
        category="custom",
        icon=tpl.icon,
        definition=tpl.definition,
        settings=tpl.settings or {},
        is_system=0,
        owner_id=user.id,
        is_public=0,
        published_at=None,
        downloads=0,
    )
    tpl.downloads = (tpl.downloads or 0) + 1
    db.add(copy)
    db.commit()
    db.refresh(copy)
    resp = _template_response(copy)
    resp["downloads"] = tpl.downloads
    return resp
