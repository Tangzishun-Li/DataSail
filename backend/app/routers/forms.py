"""表单 CRUD API（Run65-P1-2）。

12 个端点覆盖表单生命周期：
  CRUD  ·  状态流转 ·  分享管理 ·  回复查询 ·  绑定流程
参照 01-轨道文本.md 第四节 API 契约 4.1-4.3 + 5.1。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Flow, Form, FormResponse, FormShare, User, _now
from ..models.forms import FormFile
from .deps import can_access, get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["forms"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class _FieldDef(BaseModel):
    """单个表单字段定义（校验用）。"""
    id: str = Field(..., min_length=1)
    type: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)


class _Definition(BaseModel):
    """表单 definition JSON 校验结构。"""
    fields: list[_FieldDef] = Field(..., min_length=1)
    layout: dict[str, Any] = Field(default_factory=dict)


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
        FormResponse.form_id == f.id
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


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

@router.post("", status_code=201)
def create_form(
    body: FormCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms — 创建表单。"""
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


@router.get("")
def list_forms(
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms — 列表（分页、状态筛选、关键词搜索）。"""
    query = db.query(Form)
    if status:
        query = query.filter(Form.status == status)
    if q:
        query = query.filter(Form.name.contains(q) | Form.title.contains(q))
    # 归属隔离：管理员可见全部；普通用户仅见自己的
    if not user.is_admin:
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
    return _form_response(form, db)


@router.delete("/{form_id}", status_code=204)
def delete_form(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/forms/{id} — 删除表单（ORM 级联删除子表）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    db.delete(form)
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
    db.refresh(form)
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
    db.commit()


# ---------------------------------------------------------------------------
# 回复查询 + 导出
# ---------------------------------------------------------------------------

@router.get("/{form_id}/responses")
def list_responses(
    form_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/responses — 回复列表（分页）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    query = db.query(FormResponse).filter(FormResponse.form_id == form.id)
    total = query.count()
    items = query.order_by(FormResponse.created_at.desc()).offset(
        (page - 1) * page_size
    ).limit(page_size).all()
    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "answers": r.answers,
                "files": r.files,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in items
        ],
    }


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
        .filter(FormResponse.form_id == form.id)
        .all()
    )
    total_responses = len(responses)

    # Pre-extract answers for each response
    answers_list: list[dict] = []
    for r in responses:
        ans = r.answers if isinstance(r.answers, dict) else {}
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
    format: Literal["csv", "json"] = Query(default="json"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """GET /api/forms/{id}/responses/export — 导出回复（CSV/JSON）。"""
    form = get_owned_or_404(db, Form, form_id, user)
    responses = (
        db.query(FormResponse)
        .filter(FormResponse.form_id == form.id)
        .order_by(FormResponse.created_at)
        .all()
    )
    if format == "json":
        return [
            {
                "id": r.id,
                "answers": r.answers,
                "files": r.files,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in responses
        ]
    # CSV export
    if not responses:
        return StreamingResponse(
            io.BytesIO(b"id,answers,files,status,created_at\n"),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=form_{form_id}_responses.csv"},
        )
    # Collect all field ids across responses
    all_fields: list[str] = []
    for r in responses:
        for k in r.answers:
            if k not in all_fields:
                all_fields.append(k)
    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["id", "status", "created_at"] + [f"field:{f}" for f in all_fields]
    writer.writerow(header)
    for r in responses:
        row = [r.id, r.status, r.created_at.isoformat()]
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
