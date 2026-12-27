"""表单 CRUD API（Run65-P1-2 + P2-6 增强）。

15 个端点覆盖表单生命周期：
  CRUD  ·  状态流转 ·  分享管理 ·  回复查询/导出(CSV/XLSX) ·  绑定流程
参照 01-轨道文本.md 第四节 API 契约 4.1-4.3 + 5.1。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
import httpx
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ..config import DATA_DIR
from ..db import get_db
from ..export import XLSX_MEDIA_TYPE, cell_value, records_to_xlsx
from ..models import Flow, Form, FormResponse, FormShare, User, _now
from ..models.forms import FormFile, FormTemplate
from ..services.audit_service import get_logs as get_form_audit_logs
from ..services.audit_service import log_action as log_form_audit
from ..services.change_log import diff_dicts, record_change
from .deps import (
    can_access,
    get_current_user,
    get_owned_or_404,
    org_ids_of,
    resolve_org_id,
)
from ..services.encryption_service import decrypt_dict_answers, mask_dict_answers

router = APIRouter(prefix="/api/forms", tags=["forms"])

# P11-4：回收站保留天数（软删除 → 彻底删除的宽限期）
TRASH_RETENTION_DAYS = 30

# ---------------------------------------------------------------------------
# Form Templates — 6 个预置模板
# ---------------------------------------------------------------------------

SYSTEM_TEMPLATES = [
    {
        "name": "客户满意度调查",
        "description": "收集客户对产品/服务的满意度评价",
        "category": "system",
        "icon": "⭐",
        "definition": {
            "fields": [
                {"id": "name", "type": "text", "label": "姓名", "config": {}},
                {"id": "email", "type": "email", "label": "邮箱", "config": {}},
                {"id": "satisfaction", "type": "rating", "label": "满意度", "config": {"min": 1, "max": 5}},
                {"id": "product_review", "type": "textarea", "label": "产品评价", "config": {}},
                {"id": "suggestion", "type": "textarea", "label": "建议", "config": {}},
            ],
            "layout": {},
        },
        "settings": {},
    },
    {
        "name": "活动报名表",
        "description": "线下活动/培训报名信息收集",
        "category": "system",
        "icon": "📝",
        "definition": {
            "fields": [
                {"id": "name", "type": "text", "label": "姓名", "config": {}},
                {"id": "phone", "type": "phone", "label": "手机号", "config": {"format": "cn"}},
                {"id": "email", "type": "email", "label": "邮箱", "config": {}},
                {"id": "company", "type": "text", "label": "公司", "config": {}},
                {"id": "attendees", "type": "number", "label": "参与人数", "config": {"min": 1}},
                {"id": "remark", "type": "textarea", "label": "备注", "config": {}},
            ],
            "layout": {},
        },
        "settings": {},
    },
    {
        "name": "客户反馈表",
        "description": "收集客户问题反馈和建议",
        "category": "system",
        "icon": "💬",
        "definition": {
            "fields": [
                {"id": "contact", "type": "text", "label": "联系方式", "config": {}},
                {"id": "feedback_type", "type": "select", "label": "反馈类型", "config": {
                    "options": [
                        {"label": "产品问题", "value": "product_issue"},
                        {"label": "服务建议", "value": "service_suggestion"},
                        {"label": "投诉", "value": "complaint"},
                        {"label": "其他", "value": "other"},
                    ]
                }},
                {"id": "description", "type": "textarea", "label": "问题描述", "config": {"required": True}},
                {"id": "attachment", "type": "file", "label": "附件", "config": {}},
            ],
            "layout": {},
        },
        "settings": {},
    },
    {
        "name": "质量巡检表",
        "description": "现场质量巡检记录",
        "category": "system",
        "icon": "🔍",
        "definition": {
            "fields": [
                {"id": "inspect_date", "type": "date", "label": "巡检日期", "config": {"required": True}},
                {"id": "inspector", "type": "text", "label": "巡检员", "config": {"required": True}},
                {"id": "area", "type": "text", "label": "巡检区域", "config": {}},
                {"id": "check_result", "type": "select", "label": "检查项", "config": {
                    "options": [
                        {"label": "合格", "value": "pass"},
                        {"label": "不合格", "value": "fail"},
                        {"label": "待确认", "value": "pending"},
                    ]
                }},
                {"id": "issue_desc", "type": "textarea", "label": "问题描述", "config": {}},
                {"id": "signature", "type": "signature", "label": "签名", "config": {}},
            ],
            "layout": {},
        },
        "settings": {},
    },
    {
        "name": "物资领用登记",
        "description": "办公物资/设备领用登记",
        "category": "system",
        "icon": "📦",
        "definition": {
            "fields": [
                {"id": "applicant", "type": "text", "label": "领用人", "config": {"required": True}},
                {"id": "department", "type": "text", "label": "部门", "config": {}},
                {"id": "item_name", "type": "text", "label": "物资名称", "config": {"required": True}},
                {"id": "quantity", "type": "number", "label": "数量", "config": {"min": 1, "required": True}},
                {"id": "spec", "type": "text", "label": "规格型号", "config": {}},
                {"id": "receive_date", "type": "date", "label": "领用日期", "config": {}},
                {"id": "remark", "type": "textarea", "label": "备注", "config": {}},
            ],
            "layout": {},
        },
        "settings": {},
    },
    {
        "name": "信息采集表",
        "description": "人员基础信息采集",
        "category": "system",
        "icon": "📋",
        "definition": {
            "fields": [
                {"id": "full_name", "type": "text", "label": "姓名", "config": {"required": True}},
                {"id": "gender", "type": "radio", "label": "性别", "config": {
                    "options": [
                        {"label": "男", "value": "male"},
                        {"label": "女", "value": "female"},
                    ]
                }},
                {"id": "id_card", "type": "id_card", "label": "身份证号", "config": {}},
                {"id": "phone", "type": "phone", "label": "手机号", "config": {"format": "cn"}},
                {"id": "address", "type": "address", "label": "地址", "config": {"levels": ["province", "city", "district"]}},
                {"id": "email", "type": "email", "label": "邮箱", "config": {}},
            ],
            "layout": {},
        },
        "settings": {},
    },
]


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class _FieldDef(BaseModel):
    """单个表单字段定义（校验用）。

    P7-1 修复：此前仅保留 id/type/label，编辑器保存的 required/config/
    placeholder/description/conditions 在 create/update 后被静默丢弃，
    导致公开端校验与 OpenAPI 文档拿不到真实字段配置。改为透传保留。
    """
    id: str = Field(..., min_length=1)
    type: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    placeholder: str | None = None
    description: str | None = None
    required: bool = False
    order: int | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    visible: bool = True
    sensitive: bool = False
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    condition_logic: str | None = None  # and / or
    options: list[dict[str, Any]] | None = None  # 兼容旧定义（options 直接挂字段）


class _Definition(BaseModel):
    """表单 definition JSON 校验结构。"""
    fields: list[_FieldDef] = Field(..., min_length=1)
    layout: dict[str, Any] = Field(default_factory=dict)
    i18n: dict[str, Any] | None = None  # 多语言配置


class FormCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=256)
    description: str = ""
    definition: _Definition
    settings: dict[str, Any] = Field(default_factory=dict)
    theme: str = "default"


class FormUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    title: str | None = Field(default=None, max_length=256)
    description: str | None = None
    definition: _Definition | None = None
    settings: dict[str, Any] | None = None
    theme: str | None = None


class ShareCreate(BaseModel):
    expires_at: str | None = None  # ISO datetime or null
    max_views: int = 0


class LinkFlowRequest(BaseModel):
    flow_id: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _validate_definition(defn: dict) -> None:
    """校验 definition JSON Schema：fields 非空，每字段有 id/type/label。"""
    fields = defn.get("fields")
    if not isinstance(fields, list) or len(fields) == 0:
        raise HTTPException(422, "definition.fields 必须是非空数组")
    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            raise HTTPException(422, f"definition.fields[{i}] 必须是对象")
        for key in ("id", "type", "label"):
            if not f.get(key):
                raise HTTPException(422, f"definition.fields[{i}].{key} 不能为空")


def _form_response(f: Form, db: Session) -> dict:
    """构建 GET /api/forms/{id} 的返回体。"""
    resp_count = db.query(func.count(FormResponse.id)).filter(
        FormResponse.form_id == f.id,
        FormResponse.deleted_at.is_(None),
        FormResponse.archived_at.is_(None),
    ).scalar()
    share_count = db.query(func.count(FormShare.id)).filter(
        FormShare.form_id == f.id, FormShare.is_active == 1  # noqa: E712
    ).scalar()
    return {
        "id": f.id,
        "name": f.name,
        "title": f.title,
        "description": f.description,
        "definition": f.definition,
        "status": f.status,
        "settings": f.settings,
        "theme": f.theme,
        "linked_flow_id": f.linked_flow_id,
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
        "published_at": f.published_at.isoformat() if f.published_at else None,
        "closed_at": f.closed_at.isoformat() if f.closed_at else None,
        "response_count": resp_count or 0,
        "share_count": share_count or 0,
    }


def _share_token_pair() -> tuple[str, str]:
    """生成 token 明文和 SHA256 哈希。"""
    token = secrets.token_urlsafe(32)
    h = hashlib.sha256(token.encode()).hexdigest()
    return token, h


def _field_label_map(form: Form) -> dict[str, str]:
    """从 form.definition 提取 field_id → label 映射，用于导出列名。"""
    fields = (form.definition or {}).get("fields") or []
    return {f["id"]: f["label"] for f in fields if f.get("id") and f.get("label")}


def _collect_all_field_ids(responses: list[FormResponse]) -> list[str]:
    """按首次出现顺序收集所有回复中出现的 field_id。"""
    seen: set[str] = set()
    order: list[str] = []
    for r in responses:
        for k in r.answers:
            if k not in seen:
                seen.add(k)
                order.append(k)
    return order


def _build_export_rows(
    responses: list[FormResponse],
    all_fields: list[str],
) -> list[dict]:
    """将回复列表转为导出行列表（列名用 field_id，调用方决定 label 映射）。"""
    rows: list[dict] = []
    for r in responses:
        row: dict[str, Any] = {
            "id": r.id,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
        }
        for f in all_fields:
            val = r.answers.get(f, "")
            row[f] = cell_value(val)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Form Templates — schemas, seed, endpoints
# ---------------------------------------------------------------------------

from ..models.forms import FormTemplate  # noqa: E402


class TemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = ""
    icon: str = "📋"
    definition: _Definition
    settings: dict[str, Any] = Field(default_factory=dict)


class TemplateApply(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    title: str | None = Field(default=None, max_length=256)


def _seed_system_templates(db: Session) -> None:
    """插入预置模板（INSERT OR IGNORE 语义，无则创建，有则跳过）。"""
    existing = db.query(FormTemplate.name).filter(FormTemplate.is_system == 1).count()  # noqa: E712
    if existing >= len(SYSTEM_TEMPLATES):
        return
    existing_names = {t[0] for t in db.query(FormTemplate.name).filter(FormTemplate.is_system == 1).all()}  # noqa: E712
    for tmpl in SYSTEM_TEMPLATES:
        if tmpl["name"] not in existing_names:
            db.add(FormTemplate(
                name=tmpl["name"],
                description=tmpl["description"],
                category=tmpl["category"],
                icon=tmpl["icon"],
                definition=tmpl["definition"],
                settings=tmpl["settings"],
                is_system=1,
            ))
    db.commit()


@router.get("/templates")
def list_templates(
    category: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """GET /api/forms/templates — 列出模板（支持 ?category=system|custom）。"""
    _seed_system_templates(db)
    query = db.query(FormTemplate)
    if category == "system":
        query = query.filter(FormTemplate.is_system == 1)  # noqa: E712
    elif category == "custom":
        query = query.filter(FormTemplate.is_system == 0, FormTemplate.owner_id == user.id)  # noqa: E712
    else:
        from sqlalchemy import or_
        query = query.filter(
            or_(FormTemplate.is_system == 1, FormTemplate.owner_id == user.id)  # noqa: E712
        )
    items = query.order_by(FormTemplate.id).all()
    return [
        {
            "id": t.id,
            "name": t.name,
            "description": t.description,
            "category": t.category,
            "icon": t.icon,
            "field_count": len((t.definition or {}).get("fields", [])),
            "is_system": bool(t.is_system),
        }
        for t in items
    ]


@router.post("/templates", status_code=201)
def create_template(
    body: TemplateCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/templates — 创建自定义模板（需登录）。"""
    _validate_definition(body.definition.model_dump())
    tmpl = FormTemplate(
        name=body.name,
        description=body.description,
        category="custom",
        icon=body.icon,
        definition=body.definition.model_dump(),
        settings=body.settings,
        is_system=0,
        owner_id=user.id,
    )
    db.add(tmpl)
    db.commit()
    db.refresh(tmpl)
    return {
        "id": tmpl.id,
        "name": tmpl.name,
        "description": tmpl.description,
        "category": tmpl.category,
        "icon": tmpl.icon,
        "field_count": len((tmpl.definition or {}).get("fields", [])),
        "is_system": bool(tmpl.is_system),
    }


@router.post("/templates/{template_id}/apply", status_code=201)
def apply_template(
    template_id: int,
    body: TemplateApply | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/templates/{id}/apply — 从模板创建表单（返回新表单 ID）。"""
    tmpl = db.query(FormTemplate).filter(FormTemplate.id == template_id).first()
    if not tmpl:
        raise HTTPException(404, "模板不存在")

    form_name = (body.name if body and body.name else tmpl.name).strip()
    form_title = (body.title if body and body.title else tmpl.name).strip()

    # name 唯一性（自动生成后缀避免冲突）
    if db.query(Form).filter(Form.name == form_name).first():
        i = 2
        while db.query(Form).filter(Form.name == f"{form_name}_{i}").first():
            i += 1
        form_name = f"{form_name}_{i}"

    form = Form(
        name=form_name,
        title=form_title,
        description=tmpl.description,
        definition=tmpl.definition,
        settings=tmpl.settings,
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
# CRUD
# ---------------------------------------------------------------------------

@router.post("", status_code=201)
def create_form(
    body: FormCreate,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms — 创建表单。

    orgspace P2-F：带 X-Org-Id 头创建即落组织归属（伪造/非成员头
    resolve_org_id 统一 404）；不带头 NULL 个人空间存量行为不变。
    """
    # orgspace P2-F：先解析组织上下文（非法头 404 不泄露存在性）
    org_id = resolve_org_id(x_org_id, db, user)
    from .flows import org_write_role_or_403

    org_write_role_or_403(db, user, org_id)
    # name 唯一性
    if db.query(Form).filter(Form.name == body.name).first():
        raise HTTPException(409, f"表单名称 '{body.name}' 已存在")
    _validate_definition(body.definition.model_dump())
    form = Form(
        name=body.name,
        title=body.title,
        description=body.description,
        definition=body.definition.model_dump(),
        settings=body.settings,
        theme=body.theme,
        status="draft",
        owner_id=user.id,
        org_id=org_id,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    record_change(db, actor=user, entity=form, action="create", entity_type="form")
    # P6-5: 审计日志
    log_form_audit(db, form_id=form.id, user_id=user.id, action="created",
                    detail={"name": form.name, "title": form.title},
                    ip_address="")
    db.commit()
    return {
        "id": form.id,
        "name": form.name,
        "title": form.title,
        "status": form.status,
        "created_at": form.created_at.isoformat(),
    }


@router.get("")
def list_forms(
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms — 列表（分页、状态筛选、关键词搜索）。

    orgspace P2-D：带 X-Org-Id 头时返回「组织资源集 ∪ 个人资源集」；
    不带头 = 个人空间存量行为不变。伪造/非成员头 404（resolve_org_id）。
    """
    org_id = resolve_org_id(x_org_id, db, user)
    query = db.query(Form)
    # P11-4：回收站中的表单不在常规列表可见
    query = query.filter(Form.deleted_at.is_(None))
    if status:
        query = query.filter(Form.status == status)
    if q:
        query = query.filter(Form.name.contains(q) | Form.title.contains(q))
    # 归属隔离：管理员可见全部；普通用户仅见自己的 + 组织上下文时并入组织资源
    if not user.is_admin:
        if org_id is not None:
            my_orgs = org_ids_of(db, user)
            query = query.filter(
                or_(
                    Form.org_id.in_(my_orgs),
                    and_(Form.org_id.is_(None), Form.owner_id == user.id),
                )
            )
        else:
            query = query.filter(Form.owner_id == user.id)
    total = query.count()
    items = query.order_by(Form.created_at.desc()).offset(
        (page - 1) * page_size
    ).limit(page_size).all()
    return {
        "total": total,
        "items": [_form_response(f, db) for f in items],
    }


@router.get("/{form_id}")
def get_form(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id} — 详情（含完整定义 + 回复统计摘要）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    return _form_response(form, db)


@router.put("/{form_id}")
def update_form(
    form_id: int,
    body: FormUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """PUT /api/forms/{id} — 更新表单定义。"""
    form = get_owned_or_404(db, Form, form_id, user)
    # P2-E：字段级 diff 跟踪元数据关键字段（definition 大对象只记是否变更，§5 口径）
    change_diff = diff_dicts(
        {"name": form.name, "title": form.title,
         "definition": "<changed>" if body.definition is not None else form.definition},
        {"name": body.name if body.name is not None else form.name,
         "title": body.title if body.title is not None else form.title,
         "definition": "<changed>" if body.definition is not None else form.definition},
    )
    if body.name is not None:
        dup = db.query(Form).filter(
            Form.name == body.name, Form.id != form_id
        ).first()
        if dup:
            raise HTTPException(409, f"表单名称 '{body.name}' 已存在")
        form.name = body.name
    if body.title is not None:
        form.title = body.title
    if body.description is not None:
        form.description = body.description
    if body.definition is not None:
        _validate_definition(body.definition.model_dump())
        form.definition = body.definition.model_dump()
    if body.settings is not None:
        form.settings = body.settings
    if body.theme is not None:
        form.theme = body.theme
    form.updated_at = _now()
    db.commit()
    db.refresh(form)
    record_change(
        db, actor=user, entity=form, action="update", entity_type="form",
        diff=change_diff or None,
    )
    db.commit()
    return _form_response(form, db)


@router.delete("/{form_id}", status_code=204)
def delete_form(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/forms/{id} — 移入回收站（P11-4 软删除）。

    置 deleted_at=now、purge_at=now+30d、status=closed；不触发 ORM 级联，
    回复/分享等子记录原地保留（恢复即完整）。30 天后由回收站 purge 彻底
    删除。注意：软删表单的 name 仍占用 forms.name 唯一约束，期间新建/改名
    撞名会 409——恢复时自动加「(恢复)」后缀，见 form_trash.py。
    """
    form = get_owned_or_404(db, Form, form_id, user)
    now = _now()
    form.deleted_at = now
    form.purge_at = now + timedelta(days=TRASH_RETENTION_DAYS)
    form.status = "closed"
    record_change(
        db, actor=user, entity=form, action="delete", entity_type="form",
        summary=f"{user.nickname or user.username} 删除了 表单《{form.name}》（移入回收站）",
    )
    # P6-5: 审计日志（action 由 deleted 改为 soft_deleted）
    log_form_audit(db, form_id=form.id, user_id=user.id, action="soft_deleted",
                    detail={"name": form.name, "purge_at": form.purge_at.isoformat()},
                    ip_address="")
    db.commit()


# ---------------------------------------------------------------------------
# 状态流转
# ---------------------------------------------------------------------------

@router.post("/{form_id}/publish")
def publish_form(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/publish — 发布（draft→published）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    if form.status != "draft":
        raise HTTPException(400, f"当前状态 '{form.status}' 不允许发布，仅 draft 可发布")
    form.status = "published"
    form.published_at = _now()
    form.updated_at = _now()
    db.commit()
    db.refresh(form)
    # 发布时自动生成一个分享 token
    token, token_hash = _share_token_pair()
    share = FormShare(
        form_id=form.id,
        token_hash=token_hash,
        token_prefix=token[:8],
        created_by=user.id,
    )
    db.add(share)
    db.commit()
    # P6-5: 审计日志
    log_form_audit(db, form_id=form.id, user_id=user.id, action="published",
                    detail={"share_token_prefix": token[:8]},
                    ip_address="")
    db.commit()
    return {
        "id": form.id,
        "status": form.status,
        "published_at": form.published_at.isoformat(),
        "share_token": token,
    }


@router.post("/{form_id}/close")
def close_form(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/close — 关闭（published→closed）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    if form.status != "published":
        raise HTTPException(400, f"当前状态 '{form.status}' 不允许关闭，仅 published 可关闭")
    form.status = "closed"
    form.closed_at = _now()
    form.updated_at = _now()
    db.commit()
    # P6-5: 审计日志
    log_form_audit(db, form_id=form.id, user_id=user.id, action="closed",
                    ip_address="")
    db.commit()
    return {"id": form.id, "status": form.status, "closed_at": form.closed_at.isoformat()}


@router.post("/{form_id}/reopen")
def reopen_form(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/reopen — 重新打开（closed→published）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    if form.status != "closed":
        raise HTTPException(400, f"当前状态 '{form.status}' 不允许重新打开，仅 closed 可打开")
    form.status = "published"
    form.closed_at = None
    form.updated_at = _now()
    db.commit()
    db.refresh(form)
    return {"id": form.id, "status": form.status}


# ---------------------------------------------------------------------------
# 分享管理
# ---------------------------------------------------------------------------

@router.post("/{form_id}/share", status_code=201)
def create_share(
    form_id: int,
    body: ShareCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/share — 创建分享链接（生成 SHA256 token）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    token, token_hash = _share_token_pair()
    expires_at = None
    if body.expires_at:
        try:
            expires_at = datetime.fromisoformat(body.expires_at)
        except ValueError:
            raise HTTPException(422, "expires_at 格式无效，需 ISO 8601")
    share = FormShare(
        form_id=form.id,
        token_hash=token_hash,
        token_prefix=token[:8],
        expires_at=expires_at,
        max_views=body.max_views,
        created_by=user.id,
    )
    db.add(share)
    db.commit()
    db.refresh(share)
    record_change(db, actor=user, entity=form, action="share", entity_type="form")
    return {
        "id": share.id,
        "token": token,
        "token_prefix": share.token_prefix,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "max_views": share.max_views,
    }


@router.get("/{form_id}/shares")
def list_shares(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/shares — 查看所有分享链接。"""
    form = get_owned_or_404(db, Form, form_id, user)
    shares = (
        db.query(FormShare)
        .filter(FormShare.form_id == form.id, FormShare.is_active == 1)  # noqa: E712
        .order_by(FormShare.created_at.desc())
        .all()
    )
    return {
        "items": [
            {
                "id": s.id,
                "token_prefix": s.token_prefix,
                "expires_at": s.expires_at.isoformat() if s.expires_at else None,
                "max_views": s.max_views,
                "view_count": s.view_count,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "is_active": bool(s.is_active),
            }
            for s in shares
        ]
    }


@router.delete("/{form_id}/shares/{share_id}", status_code=204)
def revoke_share(
    form_id: int,
    share_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/forms/{id}/shares/{sid} — 撤销分享（软删除）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    share = db.query(FormShare).filter(
        FormShare.id == share_id, FormShare.form_id == form.id
    ).first()
    if not share:
        raise HTTPException(404, "分享链接不存在")
    share.is_active = 0
    record_change(
        db, actor=user, entity=form, action="share", entity_type="form",
        summary=f"{user.nickname or user.username} 撤销了 表单《{form.name}》的一条分享链接",
    )
    db.commit()


@router.get("/{form_id}/reference-data")
def get_reference_data(
    form_id: int,
    field_id: str = Query(..., description="reference 字段 ID"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/reference-data?field_id=f_xxx — 引用字段数据源。

    读取指定 reference 字段的 config（source_form_id / source_field_id /
    display_field_id），查询来源表单的所有回复，提取去重后的选项列表。
    """
    form = get_owned_or_404(db, Form, form_id, user)
    definition = form.definition or {}
    fields = definition.get("fields", [])

    # 找到指定的 reference 字段
    target_field = None
    for f in fields:
        if f.get("id") == field_id and f.get("type") == "reference":
            target_field = f
            break

    if not target_field:
        raise HTTPException(404, f"字段 {field_id} 不存在或不是 reference 类型")

    config = target_field.get("config", {})
    source_form_id = config.get("source_form_id")
    source_field_id = config.get("source_field_id")
    display_field_id = config.get("display_field_id")

    if not source_form_id or not source_field_id:
        raise HTTPException(422, "reference 字段配置不完整：缺少 source_form_id 或 source_field_id")

    # 查询来源表单
    source_form = db.get(Form, source_form_id)
    if not source_form:
        raise HTTPException(404, f"来源表单 {source_form_id} 不存在")

    # 查询来源表单的所有回复（排除已删除）
    responses = (
        db.query(FormResponse)
        .filter(FormResponse.form_id == source_form_id, FormResponse.deleted_at.is_(None))
        .all()
    )

    # 提取选项：source_field_id 的值作为 value，display_field_id 的值作为 label
    seen: set[str] = set()
    options: list[dict[str, str]] = []
    for r in responses:
        answers = r.answers if isinstance(r.answers, dict) else {}
        value = str(answers.get(source_field_id, "")).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        if display_field_id:
            label = str(answers.get(display_field_id, value)).strip()
        else:
            label = value
        options.append({"value": value, "label": label})

    return {"options": options}


# ---------------------------------------------------------------------------
# 回复查询 + 导出
# ---------------------------------------------------------------------------

class ResponseEdit(BaseModel):
    """编辑回复请求体。"""
    answers: dict[str, Any]


class BatchDeleteRequest(BaseModel):
    """批量删除请求体。"""
    response_ids: list[int]


@router.get("/{form_id}/responses")
def list_responses(
    form_id: int,
    # 原有分页（保留兼容）
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    # 新增高级筛选
    q: str | None = Query(default=None, description="全文搜索（answers JSON 值）"),
    status: str | None = Query(default=None, description="按状态筛选"),
    date_from: str | None = Query(default=None, description="起始时间 ISO 8601"),
    date_to: str | None = Query(default=None, description="截止时间 ISO 8601"),
    # 新增分页（limit/offset 与 page/page_size 二选一，limit 优先）
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0),
    # P9-5 部门筛选（NULL=全部；0=未关联部门）
    department_id: int | None = Query(default=None, description="按部门筛选"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    request: Request = None,  # type: ignore[assignment]
) -> dict:
    """GET /api/forms/{id}/responses — 回复列表（支持高级筛选 + 分页 + 匿名 + 加密）。

    筛选参数:
    - q: 全文搜索（搜索 answers JSON 中任意字段值）
    - field_<field_id>: 按特定字段值精确匹配（动态 Query 参数）
    - status: 按状态筛选（submitted/approved/rejected/pending_approval）
    - date_from / date_to: 时间范围筛选（ISO 8601）
    - limit / offset: 分页（limit 默认 20，最大 100）
    匿名模式下不返回 respondent_ip / respondent_ua / respondent_info。
    """
    form = get_owned_or_404(db, Form, form_id, user)
    is_anonymous = (form.settings or {}).get("anonymous_mode", False)
    # P6-5: 审计日志
    log_form_audit(db, form_id=form.id, user_id=user.id, action="viewed_responses",
                    ip_address="")
    db.commit()
    query = db.query(FormResponse).filter(
        FormResponse.form_id == form.id,
        FormResponse.deleted_at.is_(None),  # P5-3：排除已删除
        FormResponse.archived_at.is_(None),  # P5-6：排除已归档
    )

    # ── 全文搜索 ──
    if q:
        fields = (form.definition or {}).get("fields", [])
        field_conditions = []
        for fdef in fields:
            fid = fdef.get("id", "")
            if fid:
                field_conditions.append(
                    func.json_extract(FormResponse.answers, f"$.{fid}").like(f"%{q}%")
                )
        if field_conditions:
            from sqlalchemy import or_
            query = query.filter(or_(*field_conditions))
        else:
            query = query.filter(
                func.json_extract(FormResponse.answers, "$").like(f"%{q}%")
            )

    # ── 按状态筛选 ──
    if status:
        query = query.filter(FormResponse.status == status)

    # ── 按部门筛选（P9-5）──
    if department_id is not None:
        query = query.filter(FormResponse.department_id == department_id)

    # ── 时间范围筛选 ──
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from)
            query = query.filter(FormResponse.created_at >= dt_from)
        except ValueError:
            raise HTTPException(422, "date_from 格式无效，需 ISO 8601")
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
            query = query.filter(FormResponse.created_at <= dt_to)
        except ValueError:
            raise HTTPException(422, "date_to 格式无效，需 ISO 8601")

    # ── 按字段精确匹配（field_<field_id> 动态参数）──
    if request is not None:
        from sqlalchemy import func as _func, JSON
        for key, value in request.query_params.items():
            if key.startswith("field_") and value:
                field_id = key[len("field_"):]
                query = query.filter(
                    _func.json_extract(FormResponse.answers, f"$.{field_id}") == value
                )

    # ── 分页 ──
    if limit is not None:
        _offset = offset or 0
    else:
        _offset = (page - 1) * page_size
        limit = page_size

    total = query.count()
    items = query.order_by(FormResponse.created_at.desc(), FormResponse.id.desc()).offset(_offset).limit(limit).all()

    # 敏感字段处理（Run65 P6-4）：admin 解密，非 admin 遮蔽
    fields_def = (form.definition or {}).get("fields", [])
    result_items = []
    for r in items:
        if user.is_admin:
            display_answers = decrypt_dict_answers(r.answers, fields_def)
        else:
            display_answers = mask_dict_answers(r.answers, fields_def)
        item: dict[str, Any] = {
            "id": r.id,
            "answers": display_answers,
            "files": r.files,
            "status": r.status,
            "department_id": r.department_id,  # P9-5
            "created_at": r.created_at.isoformat(),
        }
        # 匿名模式（Run65 P6-1）：不暴露 IP/UA
        if not is_anonymous:
            item["respondent_ip"] = r.respondent_ip
            item["respondent_ua"] = r.respondent_ua
            item["respondent_info"] = r.respondent_info
        result_items.append(item)
    return {
        "items": result_items,
        "meta": {
            "total_count": total,
            "limit": limit,
            "offset": _offset,
        },
        # 向后兼容：保留 total 字段
        "total": total,
    }


@router.put("/{form_id}/responses/{response_id}")
def edit_response(
    form_id: int,
    response_id: int,
    body: ResponseEdit,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """PUT /api/forms/{id}/responses/{rid} — 编辑回复（仅 submitted 可编辑）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    resp = db.query(FormResponse).filter(
        FormResponse.id == response_id,
        FormResponse.form_id == form.id,
        FormResponse.deleted_at.is_(None),
    ).first()
    if not resp:
        raise HTTPException(404, "回复不存在")
    if resp.status != "submitted":
        raise HTTPException(400, f"当前状态 '{resp.status}' 不允许编辑，仅 submitted 可编辑")
    resp.answers = body.answers
    db.commit()
    db.refresh(resp)
    return {
        "id": resp.id,
        "answers": resp.answers,
        "status": resp.status,
        "created_at": resp.created_at.isoformat(),
    }


@router.delete("/{form_id}/responses/{response_id}", status_code=200)
def delete_response(
    form_id: int,
    response_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """DELETE /api/forms/{id}/responses/{rid} — 软删除单条回复。"""
    form = get_owned_or_404(db, Form, form_id, user)
    resp = db.query(FormResponse).filter(
        FormResponse.id == response_id,
        FormResponse.form_id == form.id,
        FormResponse.deleted_at.is_(None),
    ).first()
    if not resp:
        raise HTTPException(404, "回复不存在")
    resp.deleted_at = _now()
    db.commit()
    return {"id": resp.id, "deleted": True}


@router.post("/{form_id}/responses/batch-delete")
def batch_delete_responses(
    form_id: int,
    body: BatchDeleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/responses/batch-delete — 批量软删除回复。"""
    form = get_owned_or_404(db, Form, form_id, user)
    if not body.response_ids:
        raise HTTPException(422, "response_ids 不能为空")
    now = _now()
    deleted_count = 0
    failed_ids: list[int] = []
    for rid in body.response_ids:
        resp = db.query(FormResponse).filter(
            FormResponse.id == rid,
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),
        ).first()
        if resp:
            resp.deleted_at = now
            deleted_count += 1
        else:
            failed_ids.append(rid)
    db.commit()
    return {"deleted_count": deleted_count, "failed_ids": failed_ids}


@router.get("/{form_id}/responses/stats")
def response_stats(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/responses/stats — 每字段分布统计。

    返回结构:
      total: int
      fields: [
        { id, label, type, stats: <per-type> }
      ]

    stats 形状:
      select/radio       → { distribution: { label: count }, answered, total }
      multiselect/checkbox → { distribution: { option_label: count }, answered, total }
      number             → { min, max, avg, median, distribution: [ {range, count} ], answered, total }
      rating             → { distribution: { "1": n, ..., "5": n }, avg, answered, total }
      text/textarea/email/phone/url/id_card/date/datetime → { top: [ {value, count} ], answered, total }
      其他               → { answered, total }
    """
    form = get_owned_or_404(db, Form, form_id, user)
    fields: list[dict] = form.definition.get("fields", []) if isinstance(form.definition, dict) else []

    responses = (
        db.query(FormResponse)
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),  # P5-3：排除已删除
            FormResponse.archived_at.is_(None),  # P5-6：排除已归档
        )
        .all()
    )
    total_responses = len(responses)

    # Pre-extract answers for each response（Run65 P6-4：admin 解密敏感字段）
    answers_list: list[dict] = []
    for r in responses:
        ans = r.answers if isinstance(r.answers, dict) else {}
        if user.is_admin:
            ans = decrypt_dict_answers(ans, fields)
        answers_list.append(ans)

    field_stats: list[dict] = []
    for fdef in fields:
        fid = fdef.get("id", "")
        ftype = fdef.get("type", "")
        flabel = fdef.get("label", fid)

        # Collect all non-None values for this field
        values: list[Any] = []
        for ans in answers_list:
            v = ans.get(fid)
            if v is not None and v != "":
                values.append(v)

        answered = len(values)

        if ftype in ("select", "radio"):
            # { label: count }
            dist: dict[str, int] = {}
            # Also map value→label from options if available
            options = fdef.get("config", {}).get("options", [])
            val_to_label: dict[str, str] = {}
            for opt in options:
                if isinstance(opt, dict):
                    val_to_label[opt.get("value", "")] = opt.get("label", opt.get("value", ""))
            for v in values:
                key = val_to_label.get(str(v), str(v))
                dist[key] = dist.get(key, 0) + 1
            field_stats.append({
                "id": fid, "label": flabel, "type": ftype,
                "stats": {"distribution": dist, "answered": answered, "total": total_responses},
            })

        elif ftype in ("multiselect", "checkbox"):
            # Each value may be a list; flatten to per-option counts
            option_counts: dict[str, int] = {}
            options = fdef.get("config", {}).get("options", [])
            val_to_label_ms: dict[str, str] = {}
            for opt in options:
                if isinstance(opt, dict):
                    val_to_label_ms[opt.get("value", "")] = opt.get("label", opt.get("value", ""))
            for v in values:
                items = v if isinstance(v, list) else [v]
                for item in items:
                    key = val_to_label_ms.get(str(item), str(item))
                    option_counts[key] = option_counts.get(key, 0) + 1
            field_stats.append({
                "id": fid, "label": flabel, "type": ftype,
                "stats": {"distribution": option_counts, "answered": answered, "total": total_responses},
            })

        elif ftype == "number":
            nums: list[float] = []
            for v in values:
                try:
                    nums.append(float(v))
                except (ValueError, TypeError):
                    pass
            if nums:
                nums_sorted = sorted(nums)
                n = len(nums_sorted)
                min_val = nums_sorted[0]
                max_val = nums_sorted[-1]
                avg_val = sum(nums_sorted) / n
                if n % 2 == 1:
                    median_val = nums_sorted[n // 2]
                else:
                    median_val = (nums_sorted[n // 2 - 1] + nums_sorted[n // 2]) / 2
                # 5-bucket histogram
                bucket_size = (max_val - min_val) / 5 if max_val > min_val else 1
                if bucket_size == 0:
                    bucket_size = 1
                buckets: list[dict] = []
                for i in range(5):
                    lo = min_val + i * bucket_size
                    hi = lo + bucket_size if i < 4 else max_val + 0.001
                    label = f"{lo:.1f}~{hi:.1f}"
                    if i < 4:
                        count = sum(1 for x in nums if lo <= x < hi)
                    else:
                        count = sum(1 for x in nums if lo <= x <= max_val)
                    buckets.append({"range": label, "count": count})
                field_stats.append({
                    "id": fid, "label": flabel, "type": ftype,
                    "stats": {
                        "min": min_val, "max": max_val,
                        "avg": round(avg_val, 2), "median": median_val,
                        "distribution": buckets, "answered": answered, "total": total_responses,
                    },
                })
            else:
                field_stats.append({
                    "id": fid, "label": flabel, "type": ftype,
                    "stats": {"min": None, "max": None, "avg": None, "median": None, "distribution": [], "answered": 0, "total": total_responses},
                })

        elif ftype == "rating":
            dist_r: dict[str, int] = {str(i): 0 for i in range(1, 6)}
            for v in values:
                try:
                    iv = int(float(v))
                    if 1 <= iv <= 5:
                        dist_r[str(iv)] = dist_r.get(str(iv), 0) + 1
                except (ValueError, TypeError):
                    pass
            avg_r = 0.0
            if answered:
                rsum = sum(int(float(v)) for v in values if v is not None)
                avg_r = round(rsum / answered, 2)
            field_stats.append({
                "id": fid, "label": flabel, "type": ftype,
                "stats": {"distribution": dist_r, "avg": avg_r, "answered": answered, "total": total_responses},
            })

        else:
            # text, textarea, email, phone, url, id_card, date, datetime, etc.
            # Word frequency for text-like, or top values
            str_vals = [str(v) for v in values]
            freq: dict[str, int] = {}
            for s in str_vals:
                freq[s] = freq.get(s, 0) + 1
            top = sorted(freq.items(), key=lambda x: -x[1])[:20]
            field_stats.append({
                "id": fid, "label": flabel, "type": ftype,
                "stats": {"top": [{"value": k, "count": c} for k, c in top], "answered": answered, "total": total_responses},
            })

    return {"total": total_responses, "fields": field_stats}


@router.get("/{form_id}/responses/export")
def export_responses(
    form_id: int,
    format: Literal["csv", "json", "xlsx"] = Query(default="json"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """GET /api/forms/{id}/responses/export — 导出回复（CSV/JSON/XLSX）。

    匿名模式下自动脱敏：移除 respondent_ip / respondent_ua / respondent_info 列。
    - json: 返回 JSON 数组（默认）。
    - csv: UTF-8 BOM CSV 下载，列名优先使用表单字段 label（fallback field_id）。
    - xlsx: openpyxl 单 sheet「回复」下载，表头加粗，列名同 CSV。
    """
    if format not in ("csv", "json", "xlsx"):
        raise HTTPException(422, "format 仅支持 csv / json / xlsx")

    form = get_owned_or_404(db, Form, form_id, user)
    is_anonymous = (form.settings or {}).get("anonymous_mode", False)
    # P6-5: 审计日志
    log_form_audit(db, form_id=form.id, user_id=user.id, action="exported",
                    detail={"format": format}, ip_address="")
    db.commit()
    responses = (
        db.query(FormResponse)
        .filter(
            FormResponse.form_id == form.id,
            FormResponse.deleted_at.is_(None),  # P5-3：排除已删除
            FormResponse.archived_at.is_(None),  # P5-6：排除已归档
        )
        .order_by(FormResponse.created_at)
        .all()
    )

    # Run65 P6-4：导出时 admin 解密敏感字段
    fields_def = (form.definition or {}).get("fields", [])
    if user.is_admin:
        for r in responses:
            r.answers = decrypt_dict_answers(r.answers, fields_def)

    # --- JSON ---
    if format == "json":
        items = []
        for r in responses:
            item: dict[str, Any] = {
                "id": r.id,
                "answers": r.answers,
                "files": r.files,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            if not is_anonymous:
                item["respondent_ip"] = r.respondent_ip
                item["respondent_ua"] = r.respondent_ua
                item["respondent_info"] = r.respondent_info
            items.append(item)
        return items

    # --- CSV / XLSX 共用预处理 ---
    label_map = _field_label_map(form)
    all_fields = _collect_all_field_ids(responses)
    # 回退：无回复时用表单定义的字段（确保 CSV/XLSX 表头仍含列名）
    if not all_fields:
        all_fields = [
            f["id"]
            for f in (form.definition or {}).get("fields") or []
            if f.get("id") and f.get("type") not in ("section",)
        ]
    rows = _build_export_rows(responses, all_fields)

    # 列名：label 映射存在时用 label，否则回退 field_id
    meta_cols = ["id", "status", "created_at"]
    meta_labels = ["回复ID", "状态", "提交时间"]
    # 匿名模式下不导出敏感列
    if not is_anonymous:
        meta_cols += ["respondent_ip", "respondent_ua", "respondent_info"]
        meta_labels += ["IP地址", "浏览器", "用户信息"]
    field_headers = [label_map.get(f, f) for f in all_fields]
    full_header = meta_labels + field_headers
    full_keys = meta_cols + all_fields

    # --- XLSX ---
    if format == "xlsx":
        # 将 rows 的 key 替换为 label 后再传给 records_to_xlsx
        labeled_rows = []
        for row in rows:
            labeled = {}
            for k, h in zip(full_keys, full_header):
                labeled[h] = row.get(k, "")
            labeled_rows.append(labeled)
        xlsx_bytes = records_to_xlsx(labeled_rows)
        # 重命名 sheet 为「回复」（覆盖 export.py 默认的「结果」）
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(xlsx_bytes))
        ws = wb.active
        if ws is not None:
            ws.title = "回复"
        buf = io.BytesIO()
        wb.save(buf)
        return StreamingResponse(
            io.BytesIO(buf.getvalue()),
            media_type=XLSX_MEDIA_TYPE,
            headers={
                "Content-Disposition": f'attachment; filename="form_{form_id}_responses.xlsx"'
            },
        )

    # --- CSV ---
    if not responses:
        return StreamingResponse(
            io.BytesIO((",".join(full_header) + "\n").encode("utf-8-sig")),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=form_{form_id}_responses.csv"},
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(full_header)
    for r in responses:
        row = [r.id, r.status, r.created_at.isoformat()]
        if not is_anonymous:
            row += [r.respondent_ip, r.respondent_ua, json.dumps(r.respondent_info, ensure_ascii=False) if r.respondent_info else ""]
        for f in all_fields:
            val = r.answers.get(f, "")
            row.append(json.dumps(val, ensure_ascii=False) if isinstance(val, (list, dict)) else str(val))
        writer.writerow(row)
    buf.seek(0)
    return StreamingResponse(
        io.BytesIO(buf.getvalue().encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=form_{form_id}_responses.csv"},
    )


# ---------------------------------------------------------------------------
# 签名上传
# ---------------------------------------------------------------------------

class SignatureUpload(BaseModel):
    """签名上传请求。"""
    field_id: str
    data_url: str  # data:image/png;base64,...


@router.post("/{form_id}/upload-signature", status_code=201)
def upload_signature(
    form_id: int,
    body: SignatureUpload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/upload-signature — 上传签名图片。

    接收 base64 data URL，解码后存储到 uploads/signatures/{form_id}/ 目录。
    """
    import base64 as b64mod
    import re as _re

    form = get_owned_or_404(db, Form, form_id, user)

    # 校验 data URL 格式
    match = _re.match(r"^data:image/(png|jpeg|jpg);base64,(.+)$", body.data_url)
    if not match:
        raise HTTPException(400, "签名格式无效，需为 data:image/png;base64,... 或 data:image/jpeg;base64,...")

    img_format = match.group(1)
    img_data = match.group(2)

    try:
        img_bytes = b64mod.b64decode(img_data)
    except Exception:
        raise HTTPException(400, "签名数据解码失败")

    # 存储
    sig_dir = DATA_DIR / "uploads" / "signatures" / str(form_id)
    sig_dir.mkdir(parents=True, exist_ok=True)
    timestamp = int(datetime.now(timezone.utc).timestamp())
    filename = f"{body.field_id}_{timestamp}.{img_format if img_format != 'jpg' else 'jpeg'}"
    stored_path = sig_dir / filename
    stored_path.write_bytes(img_bytes)

    # 保存到 form_files
    file_record = FormFile(
        form_id=form.id,
        field_id=body.field_id,
        original_name=filename,
        stored_path=str(stored_path),
        mime_type=f"image/{img_format if img_format != 'jpg' else 'jpeg'}",
        size_bytes=len(img_bytes),
    )
    db.add(file_record)
    db.commit()
    db.refresh(file_record)

    return {
        "file_id": file_record.id,
        "field_id": body.field_id,
        "file_path": str(stored_path),
    }


# ---------------------------------------------------------------------------
# 数据同步配置（P7-5）
# ---------------------------------------------------------------------------

from ..models.form_sync import FormSyncConfig, FormSyncLog  # noqa: E402


class SyncConfigIn(BaseModel):
    """同步配置请求体。"""
    platform: str = Field(..., pattern="^(feishu|airtable|google_sheets)$")
    config_json: dict = Field(default_factory=dict)
    field_mapping: dict = Field(default_factory=dict)
    enabled: bool = True
    sync_interval_minutes: int = Field(default=15, ge=5, le=1440)


@router.put("/{form_id}/sync-config")
def save_sync_config(
    form_id: int,
    body: SyncConfigIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """PUT /api/forms/{id}/sync-config — 保存/更新同步配置。"""
    form = get_owned_or_404(db, Form, form_id, user)

    config = db.query(FormSyncConfig).filter(FormSyncConfig.form_id == form_id).first()
    if not config:
        config = FormSyncConfig(form_id=form_id)
        db.add(config)

    config.platform = body.platform
    config.config_json = body.config_json
    config.field_mapping = body.field_mapping
    config.enabled = body.enabled
    config.sync_interval_minutes = body.sync_interval_minutes
    config.updated_at = _now()
    db.commit()
    db.refresh(config)

    return {
        "id": config.id,
        "form_id": config.form_id,
        "platform": config.platform,
        "config_json": config.config_json,
        "field_mapping": config.field_mapping,
        "enabled": bool(config.enabled),
        "sync_interval_minutes": config.sync_interval_minutes,
        "last_synced_at": config.last_synced_at.isoformat() if config.last_synced_at else None,
        "last_sync_status": config.last_sync_status,
        "last_sync_count": config.last_sync_count,
    }


@router.get("/{form_id}/sync-config")
def get_sync_config(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict | None:
    """GET /api/forms/{id}/sync-config — 查询同步配置。"""
    form = get_owned_or_404(db, Form, form_id, user)
    config = db.query(FormSyncConfig).filter(FormSyncConfig.form_id == form_id).first()
    if not config:
        return None
    return {
        "id": config.id,
        "form_id": config.form_id,
        "platform": config.platform,
        "config_json": config.config_json,
        "field_mapping": config.field_mapping,
        "enabled": bool(config.enabled),
        "sync_interval_minutes": config.sync_interval_minutes,
        "last_synced_at": config.last_synced_at.isoformat() if config.last_synced_at else None,
        "last_sync_status": config.last_sync_status,
        "last_sync_count": config.last_sync_count,
    }


@router.post("/{form_id}/sync/trigger")
def trigger_sync(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/sync/trigger — 手动触发一次同步。"""
    form = get_owned_or_404(db, Form, form_id, user)

    from ..services.form_sync_service import sync_form_responses
    result = sync_form_responses(form_id, db)

    return {
        "success": result.success,
        "record_count": result.record_count,
        "error": result.error,
        "duration_ms": result.duration_ms,
    }


@router.get("/{form_id}/sync/logs")
def get_sync_logs(
    form_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """GET /api/forms/{id}/sync/logs — 同步日志（最近 N 条）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    config = db.query(FormSyncConfig).filter(FormSyncConfig.form_id == form_id).first()
    if not config:
        return []
    logs = (
        db.query(FormSyncLog)
        .filter(FormSyncLog.sync_config_id == config.id)
        .order_by(FormSyncLog.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": log.id,
            "status": log.status,
            "record_count": log.record_count,
            "error_message": log.error_message,
            "duration_ms": log.duration_ms,
            "created_at": log.created_at.isoformat(),
        }
        for log in logs
    ]


# ── P7-5 补充：多配置管理 + 测试连接（卡面端点契约） ──


def _sync_config_response(c: FormSyncConfig) -> dict:
    """同步配置统一序列化。"""
    return {
        "id": c.id,
        "form_id": c.form_id,
        "platform": c.platform,
        "config_json": c.config_json,
        "field_mapping": c.field_mapping,
        "enabled": bool(c.enabled),
        "sync_interval_minutes": c.sync_interval_minutes,
        "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
        "last_sync_status": c.last_sync_status,
        "last_sync_count": c.last_sync_count,
        "last_sync_error": c.last_sync_error,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("/{form_id}/sync/configs")
def list_sync_configs(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/sync/configs — 列出同步配置（本实现每表单一条，返回数组形状以对齐契约）。"""
    get_owned_or_404(db, Form, form_id, user)
    configs = db.query(FormSyncConfig).filter(FormSyncConfig.form_id == form_id).all()
    return {"total": len(configs), "items": [_sync_config_response(c) for c in configs]}


@router.post("/{form_id}/sync/configs", status_code=201)
def create_sync_config(
    form_id: int,
    body: SyncConfigIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/sync/configs — 创建同步配置（201）。

    本实现 FormSyncConfig 与表单一对一（form_id UNIQUE）：已有配置时返回 409，
    引导走 PUT /sync-config 更新（与面板 upsert 语义一致）。
    """
    get_owned_or_404(db, Form, form_id, user)
    if db.query(FormSyncConfig).filter(FormSyncConfig.form_id == form_id).first():
        raise HTTPException(409, "该表单已存在同步配置，请使用 PUT /sync-config 更新")
    config = FormSyncConfig(
        form_id=form_id,
        platform=body.platform,
        config_json=body.config_json,
        field_mapping=body.field_mapping,
        enabled=1 if body.enabled else 0,
        sync_interval_minutes=body.sync_interval_minutes,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return _sync_config_response(config)


@router.delete("/{form_id}/sync/configs/{config_id}", status_code=204)
def delete_sync_config(
    form_id: int,
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/forms/{id}/sync/configs/{cid} — 删除同步配置（日志随 ORM 级联清理）。"""
    get_owned_or_404(db, Form, form_id, user)
    config = (
        db.query(FormSyncConfig)
        .filter(FormSyncConfig.id == config_id, FormSyncConfig.form_id == form_id)
        .first()
    )
    if not config:
        raise HTTPException(404, "同步配置不存在")
    db.delete(config)
    db.commit()


def _test_platform_connection(platform: str, config_json: dict) -> dict:
    """按平台做轻量连通性测试（只读探活，不写数据）。

    - feishu: tenant_access_token 换取成功即连通
    - airtable: meta/tables 表级读取（验证 key + base + table 三者）
    - google_sheets: JWT 换 access_token + spreadsheet metadata 读取
    """
    try:
        if platform == "feishu":
            app_id = config_json.get("app_id", "")
            app_secret = config_json.get("app_secret", "")
            if not app_id or not app_secret:
                return {"ok": False, "error": "缺少 app_id/app_secret"}
            resp = httpx.post(
                "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                json={"app_id": app_id, "app_secret": app_secret},
                timeout=10.0,
            )
            data = resp.json()
            if data.get("code") != 0:
                return {"ok": False, "error": f"飞书鉴权失败: {data.get('msg', '')}"}
            return {"ok": True, "detail": "tenant_access_token 获取成功"}

        if platform == "airtable":
            api_key = config_json.get("api_key", "")
            base_id = config_json.get("base_id", "")
            if not api_key or not base_id:
                return {"ok": False, "error": "缺少 api_key/base_id"}
            resp = httpx.get(
                f"https://api.airtable.com/v0/meta/bases/{base_id}/tables",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10.0,
            )
            if resp.status_code != 200:
                return {"ok": False, "error": f"Airtable 返回 {resp.status_code}"}
            tables = resp.json().get("tables", [])
            return {"ok": True, "detail": f"连接成功，base 含 {len(tables)} 张表"}

        if platform == "google_sheets":
            sa_json = config_json.get("service_account_json", "")
            spreadsheet_id = config_json.get("spreadsheet_id", "")
            if not sa_json or not spreadsheet_id:
                return {"ok": False, "error": "缺少 service_account_json/spreadsheet_id"}
            sa_info = json.loads(sa_json) if isinstance(sa_json, str) else sa_json
            import jwt as pyjwt

            now = int(time.time())
            signed = pyjwt.encode(
                {
                    "iss": sa_info["client_email"],
                    "scope": "https://www.googleapis.com/auth/spreadsheets.readonly",
                    "aud": "https://oauth2.googleapis.com/token",
                    "iat": now,
                    "exp": now + 3600,
                },
                sa_info["private_key"],
                algorithm="RS256",
            )
            token_resp = httpx.post(
                "https://oauth2.googleapis.com/token",
                data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": signed},
                timeout=10.0,
            )
            if token_resp.status_code != 200:
                return {"ok": False, "error": f"Google 鉴权失败: {token_resp.status_code}"}
            access_token = token_resp.json()["access_token"]
            meta_resp = httpx.get(
                f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}?fields=properties.title",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10.0,
            )
            if meta_resp.status_code != 200:
                return {"ok": False, "error": f"Spreadsheet 读取失败: {meta_resp.status_code}"}
            title = meta_resp.json().get("properties", {}).get("title", "")
            return {"ok": True, "detail": f"连接成功：{title}"}

        return {"ok": False, "error": f"不支持的平台: {platform}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}


@router.post("/{form_id}/sync/configs/{config_id}/test")
def test_sync_connection(
    form_id: int,
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/sync/configs/{cid}/test — 测试目标平台连通性（只读探活）。"""
    get_owned_or_404(db, Form, form_id, user)
    config = (
        db.query(FormSyncConfig)
        .filter(FormSyncConfig.id == config_id, FormSyncConfig.form_id == form_id)
        .first()
    )
    if not config:
        raise HTTPException(404, "同步配置不存在")
    result = _test_platform_connection(config.platform, config.config_json or {})
    return {"platform": config.platform, **result}


# ---------------------------------------------------------------------------
# 绑定流程
# ---------------------------------------------------------------------------

@router.post("/{form_id}/link-flow")
def link_flow(
    form_id: int,
    body: LinkFlowRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/link-flow — 绑定数据流程。"""
    form = get_owned_or_404(db, Form, form_id, user)
    flow = db.get(Flow, body.flow_id)
    if not flow:
        raise HTTPException(404, "流程不存在")
    if not can_access(user, flow):
        raise HTTPException(403, "无权绑定该流程")
    form.linked_flow_id = flow.id
    form.updated_at = _now()
    db.commit()
    return {"id": form.id, "linked_flow_id": form.linked_flow_id}


# ---------------------------------------------------------------------------
# 保存为模板（P4-2）
# ---------------------------------------------------------------------------

class SaveAsTemplateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = ""


@router.post("/{form_id}/save-as-template", status_code=201)
def save_as_template(
    form_id: int,
    body: SaveAsTemplateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/save-as-template — 保存当前表单为自定义模板。"""
    form = get_owned_or_404(db, Form, form_id, user)
    tpl = FormTemplate(
        name=body.name,
        description=body.description,
        category="custom",
        icon="📋",
        definition=form.definition,
        settings=form.settings,
        is_system=0,
        owner_id=user.id,
    )
    db.add(tpl)
    db.commit()
    db.refresh(tpl)
    return {
        "id": tpl.id,
        "name": tpl.name,
        "description": tpl.description,
        "is_system": False,
    }


@router.delete("/{form_id}/link-flow")
def unlink_flow(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """DELETE /api/forms/{id}/link-flow — 解绑流程。"""
    form = get_owned_or_404(db, Form, form_id, user)
    form.linked_flow_id = None
    form.updated_at = _now()
    db.commit()
    return {"id": form.id, "linked_flow_id": None}


# ---------------------------------------------------------------------------
# P6-5: 审计日志查询
# ---------------------------------------------------------------------------

@router.get("/{form_id}/audit-logs")
def list_audit_logs(
    form_id: int,
    action: str | None = Query(default=None),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/audit-logs — 分页查询表单审计日志。"""
    form = get_owned_or_404(db, Form, form_id, user)
    return get_form_audit_logs(
        db,
        form.id,
        action=action,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# 数据保留策略（Run65-P6-2）
# ---------------------------------------------------------------------------

@router.post("/retention/cleanup")
def trigger_retention_cleanup(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/retention/cleanup — 手动触发过期回复清理（测试用）。"""
    from ..services.retention_service import cleanup_expired_responses

    count = cleanup_expired_responses(db)
    return {"expired_count": count}
