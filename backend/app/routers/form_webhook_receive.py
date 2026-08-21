"""第三方表单 Webhook 接收路由（Run65 P7-2）。

接收外部表单平台（Typeform/JotForm/Tally）的 Webhook 推送，验签 → 解析 →
按 ExternalFormMapping.field_mapping 转换为 DataSail answers 格式 →
写入 form_responses（与 form_public 提交口径一致）+ SSE 事件。

端点：
  POST /api/forms/webhook/receive/typeform  — HMAC-SHA256（X-Typeform-Signature）
  POST /api/forms/webhook/receive/jotform   — 官方无签名；配置密钥时按自定义头校验
  POST /api/forms/webhook/receive/tally     — HMAC-SHA256（Tally-Signature）

管理端点（需登录，owner 校验同 forms.py）：
  GET    /api/forms/webhook/mappings              — 列出当前用户可见映射
  POST   /api/forms/webhook/mappings              — 创建映射
  PATCH  /api/forms/webhook/mappings/{id}         — 更新（字段映射/密钥/启停）
  DELETE /api/forms/webhook/mappings/{id}         — 删除
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..events import publish_form_response
from ..models import User, _now
from ..models.forms import Form, FormResponse
from ..models.form_webhook import ExternalFormMapping
from .deps import get_current_user
from ..services.webhook_receive_service import (
    SUPPORTED_PLATFORMS,
    apply_field_mapping,
    parse_payload,
)

router = APIRouter(prefix="/api/forms/webhook", tags=["form-webhook-receive"])

# 请求体上限（与 deps.check_trigger_body 同量级；webhook payload 不应过大）
_MAX_BODY_BYTES = 1024 * 1024


# ---------------------------------------------------------------------------
# 验签
# ---------------------------------------------------------------------------

def _verify_signature(
    platform: str, secret: str, raw_body: bytes, headers
) -> None:
    """按平台验证签名；失败抛 403。

    - Typeform: X-Typeform-Signature = "sha256=" + HMAC-SHA256(secret, raw_body)
    - Tally:    Tally-Signature     = HMAC-SHA256(secret, raw_body)（hex）
    - JotForm:  官方 Webhook 无签名。secret 为空 → 跳过；非空 → 要求
      X-DataSail-Webhook-Signature = "sha256=" + HMAC-SHA256(secret, raw_body)
      （自建代理/中转可加签的兜底方案）。
    """
    if not secret:
        return
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()

    if platform == "typeform":
        got = headers.get("x-typeform-signature", "")
        got_hex = got[7:] if got.lower().startswith("sha256=") else got
    elif platform == "tally":
        got = headers.get("tally-signature", "")
        got_hex = got[7:] if got.lower().startswith("sha256=") else got
    else:  # jotform 自定义头
        got = headers.get("x-datasail-webhook-signature", "")
        got_hex = got[7:] if got.lower().startswith("sha256=") else got

    if not got_hex or not hmac.compare_digest(got_hex, expected):
        raise HTTPException(status_code=403, detail="Webhook 签名校验失败")


# ---------------------------------------------------------------------------
# 接收端点
# ---------------------------------------------------------------------------

async def _receive(
    platform: str,
    request: Request,
    db: Session,
) -> dict:
    """三平台共用接收逻辑：定位映射 → 验签 → 解析 → 映射 → 落库 → SSE。"""
    if platform not in SUPPORTED_PLATFORMS:
        raise HTTPException(status_code=404, detail=f"不支持的平台: {platform}")

    # 1. 读取原始请求体（验签必须用原始字节）
    raw_body = await request.body()
    if len(raw_body) > _MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="请求体超过 1MB 上限")
    try:
        payload = json.loads(raw_body or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="请求体不是有效 JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    # 2. 按 external_form_id 定位映射（Typeform=form_response.form_id /
    #    JotForm=formID / Tally=data.formId；找不到时兜底 query 参数）
    external_form_id = _extract_external_form_id(platform, payload)
    if not external_form_id:
        external_form_id = request.query_params.get("form_id", "")

    mapping: ExternalFormMapping | None = None
    if external_form_id:
        mapping = (
            db.query(ExternalFormMapping)
            .filter(
                ExternalFormMapping.platform == platform,
                ExternalFormMapping.external_form_id == str(external_form_id),
                ExternalFormMapping.is_active.is_(True),
            )
            .first()
        )
    if not mapping:
        # 未配置映射：不暴露存在性细节，统一 404
        raise HTTPException(
            status_code=404,
            detail="未找到该外部表单的映射配置（或未启用）",
        )

    form = db.get(Form, mapping.form_id)
    if not form:
        raise HTTPException(status_code=404, detail="映射指向的表单不存在")
    if form.status != "published":
        raise HTTPException(status_code=410, detail="表单未发布或已关闭，无法接收回复")

    # 3. 验签
    _verify_signature(platform, mapping.signature_secret or "", raw_body, request.headers)

    # 4. 解析 payload → 统一格式 → 字段映射
    try:
        parsed = parse_payload(platform, payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"解析 webhook payload 失败: {e}")
    final = apply_field_mapping(parsed, mapping.field_mapping or {})

    # 5. 落库（share_token 标记来源平台，便于回复列表区分）
    # respondent_ip：解析器提取的填表人 IP（如 JotForm payload.ip）优先，
    # 缺失时回落到请求来源（平台服务器 IP）
    ip = final.get("respondent_ip") or (request.client.host if request.client else "")
    ua = request.headers.get("user-agent", "")
    response = FormResponse(
        form_id=form.id,
        share_token=f"inbound:{platform}",
        respondent_ip=ip,
        respondent_ua=ua,
        respondent_info={"platform": platform, "external_form_id": str(external_form_id)},
        answers=final["answers"],
        files={},
        status="submitted",
    )
    if final.get("created_at"):
        try:
            from datetime import datetime

            response.created_at = datetime.fromisoformat(final["created_at"])
        except ValueError:
            pass
    db.add(response)
    db.commit()
    db.refresh(response)

    # 6. SSE 事件（管理端实时可见）
    publish_form_response(form_id=form.id, form_owner_id=form.owner_id, response=response)

    return {
        "id": response.id,
        "created_at": response.created_at.isoformat() if response.created_at else None,
        "form_id": form.id,
        "platform": platform,
    }


def _extract_external_form_id(platform: str, payload: dict[str, Any]) -> str:
    """从 payload 提取外部表单 ID（按平台字段位置）。"""
    if platform == "typeform":
        fr = payload.get("form_response")
        if isinstance(fr, dict):
            return str(fr.get("form_id", "") or "")
        return ""
    if platform == "jotform":
        return str(payload.get("formID", "") or "")
    if platform == "tally":
        data = payload.get("data")
        if isinstance(data, dict):
            return str(data.get("formId", "") or "")
        return str(payload.get("formId", "") or "")
    return ""


@router.post("/receive/typeform", status_code=201)
async def receive_typeform(request: Request, db: Session = Depends(get_db)) -> dict:
    """POST /api/forms/webhook/receive/typeform — 接收 Typeform Webhook。"""
    return await _receive("typeform", request, db)


@router.post("/receive/jotform", status_code=201)
async def receive_jotform(request: Request, db: Session = Depends(get_db)) -> dict:
    """POST /api/forms/webhook/receive/jotform — 接收 JotForm Webhook。"""
    return await _receive("jotform", request, db)


@router.post("/receive/tally", status_code=201)
async def receive_tally(request: Request, db: Session = Depends(get_db)) -> dict:
    """POST /api/forms/webhook/receive/tally — 接收 Tally Webhook。"""
    return await _receive("tally", request, db)


# ---------------------------------------------------------------------------
# 映射管理端点（需登录）
# ---------------------------------------------------------------------------


class MappingCreate(BaseModel):
    """创建映射请求体。"""
    form_id: int
    platform: str = Field(pattern="^(typeform|jotform|tally)$")
    external_form_id: str = Field(min_length=1, max_length=128)
    field_mapping: dict[str, str] = Field(default_factory=dict)
    signature_secret: str = ""


class MappingUpdate(BaseModel):
    """更新映射请求体（字段缺省 = 不改）。"""
    field_mapping: dict[str, str] | None = None
    signature_secret: str | None = None
    is_active: bool | None = None


def _mapping_out(m: ExternalFormMapping, form: Form | None) -> dict:
    return {
        "id": m.id,
        "form_id": m.form_id,
        "form_name": form.name if form else "",
        "form_title": form.title if form else "",
        "platform": m.platform,
        "external_form_id": m.external_form_id,
        "field_mapping": m.field_mapping or {},
        "has_secret": bool(m.signature_secret),
        "webhook_url": f"/api/forms/webhook/receive/{m.platform}",
        "is_active": bool(m.is_active),
        "created_at": m.created_at.isoformat() if m.created_at else None,
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
    }


def _get_mapping_owned(db: Session, mapping_id: int, user: User) -> ExternalFormMapping:
    """按 id 取映射并校验表单归属（owner 或 admin，同 deps.get_owned_or_404 口径）。"""
    m = db.get(ExternalFormMapping, mapping_id)
    if not m:
        raise HTTPException(status_code=404, detail="映射不存在")
    form = db.get(Form, m.form_id)
    if not form:
        raise HTTPException(status_code=404, detail="映射指向的表单不存在")
    if form.owner_id is not None and form.owner_id != user.id and not user.is_admin:
        raise HTTPException(status_code=404, detail="映射不存在")
    return m


@router.get("/mappings")
def list_mappings(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/webhook/mappings — 当前用户可见的映射列表。"""
    query = db.query(ExternalFormMapping).join(Form, ExternalFormMapping.form_id == Form.id)
    if not user.is_admin:
        query = query.filter(Form.owner_id == user.id)
    items = query.order_by(ExternalFormMapping.id.desc()).all()
    forms_by_id = {f.id: f for f in db.query(Form).all()}
    return {"items": [_mapping_out(m, forms_by_id.get(m.form_id)) for m in items]}


@router.post("/mappings", status_code=201)
def create_mapping(
    body: MappingCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/webhook/mappings — 创建外部表单映射。"""
    form = db.get(Form, body.form_id)
    if not form:
        raise HTTPException(status_code=404, detail=f"表单 {body.form_id} 不存在")
    if form.owner_id is not None and form.owner_id != user.id and not user.is_admin:
        raise HTTPException(status_code=404, detail="表单不存在")

    dup = (
        db.query(ExternalFormMapping)
        .filter(
            ExternalFormMapping.platform == body.platform,
            ExternalFormMapping.external_form_id == body.external_form_id,
        )
        .first()
    )
    if dup:
        raise HTTPException(
            status_code=409,
            detail=f"该平台已存在相同外部表单 ID 的映射（映射 #{dup.id}）",
        )

    m = ExternalFormMapping(
        form_id=body.form_id,
        platform=body.platform,
        external_form_id=body.external_form_id,
        field_mapping=body.field_mapping,
        signature_secret=body.signature_secret,
        is_active=True,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return _mapping_out(m, form)


@router.patch("/mappings/{mapping_id}")
def update_mapping(
    mapping_id: int,
    body: MappingUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """PATCH /api/forms/webhook/mappings/{id} — 更新字段映射/密钥/启停。"""
    m = _get_mapping_owned(db, mapping_id, user)
    if body.field_mapping is not None:
        m.field_mapping = body.field_mapping
    if body.signature_secret is not None:
        m.signature_secret = body.signature_secret
    if body.is_active is not None:
        m.is_active = body.is_active
    m.updated_at = _now()
    db.commit()
    db.refresh(m)
    return _mapping_out(m, db.get(Form, m.form_id))


@router.delete("/mappings/{mapping_id}")
def delete_mapping(
    mapping_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """DELETE /api/forms/webhook/mappings/{id} — 删除映射。"""
    m = _get_mapping_owned(db, mapping_id, user)
    db.delete(m)
    db.commit()
    return {"id": mapping_id, "deleted": True}
