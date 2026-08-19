"""公开表单端点：GET /form/{token} + POST /form/{token}/responses + POST /form/{token}/upload + GET /form/{token}/status。

无需鉴权，通过 token 哈希匹配 form_shares 表访问表单。
参考轨道文本 4.4-4.5 + 架构文档 5.2-5.3。
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form as FastAPIForm, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models.forms import Form, FormFile, FormResponse, FormShare
from ..share import hash_token

router = APIRouter(prefix="/form", tags=["form-public"])

# ── 常量 ──

_MAX_UPLOAD_SIZE_MB = 10
_MAX_UPLOAD_SIZE_BYTES = _MAX_UPLOAD_SIZE_MB * 1024 * 1024
_UPLOAD_DIR = Path("/tmp/datasail/form_uploads")
ALLOWED_MIME_PREFIXES = ("image/", "application/pdf", "text/", "application/msword",
                          "application/vnd.openxmlformats-", "application/vnd.ms-excel",
                          "application/vnd.ms-powerpoint")


# ── 请求/响应模型 ──


class ResponseSubmit(BaseModel):
    """提交回复请求体。"""
    answers: dict[str, Any]
    files: dict[str, list[int]] | None = None


class FormDefinition(BaseModel):
    """表单定义（公开）。"""
    title: str
    description: str
    fields: list[dict[str, Any]]
    layout: dict[str, Any]


class ResponseCreated(BaseModel):
    """回复创建成功响应。"""
    id: int
    created_at: str


class UploadResult(BaseModel):
    """文件上传成功响应。"""
    file_id: int
    field_id: str
    original_name: str


class FormStatus(BaseModel):
    """表单状态。"""
    fillable: bool
    reason: str | None = None


# ── 辅助函数 ──


def _resolve_share(token: str, db: Session) -> tuple[FormShare, Form]:
    """根据 token 查找活跃的分享链接，返回 (share, form)。"""
    token_hash = hash_token(token)
    share = db.query(FormShare).filter(FormShare.token_hash == token_hash).first()
    if not share or not share.is_active:
        raise HTTPException(status_code=404, detail="表单链接无效或已失效")
    form = db.get(Form, share.form_id)
    if not form:
        raise HTTPException(status_code=404, detail="表单不存在")
    return share, form


def _check_form_state(form: Form, share: FormShare, db: Session) -> None:
    """检查表单是否可填写：published + 未过期 + 未超最大回复数。"""
    if form.status != "published":
        raise HTTPException(status_code=410, detail="表单未发布或已关闭")

    # 过期时间检查（share.expires_at 或 form settings.deadline）
    settings_data = form.settings or {}
    deadline = settings_data.get("deadline")
    now = datetime.now(timezone.utc)

    if share.expires_at:
        exp = share.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            raise HTTPException(status_code=410, detail="表单链接已过期")

    if deadline:
        if isinstance(deadline, str):
            try:
                deadline_dt = datetime.fromisoformat(deadline)
            except ValueError:
                deadline_dt = None
        else:
            deadline_dt = deadline
        if deadline_dt:
            if deadline_dt.tzinfo is None:
                deadline_dt = deadline_dt.replace(tzinfo=timezone.utc)
            if deadline_dt < now:
                raise HTTPException(status_code=410, detail="表单已过截止时间")

    # 最大回复数
    max_responses = settings_data.get("max_responses", 0)
    if max_responses > 0:
        count = db.query(FormResponse).filter(FormResponse.form_id == form.id).count()
        if count >= max_responses:
            raise HTTPException(status_code=410, detail="表单已达到最大回复数上限")


def _validate_field_answer(field: dict, value: Any) -> str | None:
    """校验单个字段的答案，返回错误信息或 None（通过）。"""
    field_id = field.get("id", "")
    field_type = field.get("type", "text")
    label = field.get("label", field_id)
    config = field.get("config", {})

    # 必填检查
    if field.get("required", False):
        if value is None or (isinstance(value, str) and not value.strip()):
            return f"「{label}」为必填项"
        if isinstance(value, list) and len(value) == 0:
            return f"「{label}」为必填项"

    # 非必填且为空，跳过后续校验
    if value is None or (isinstance(value, str) and not value.strip()):
        return None

    # 类型校验
    if field_type == "number":
        if not isinstance(value, (int, float)):
            try:
                float(value)
            except (ValueError, TypeError):
                return f"「{label}」需要是数字"
        num = float(value)
        min_val = config.get("min")
        max_val = config.get("max")
        if min_val is not None and num < min_val:
            return f"「{label}」不能小于 {min_val}"
        if max_val is not None and num > max_val:
            return f"「{label}」不能大于 {max_val}"

    elif field_type in ("text", "textarea"):
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        max_len = config.get("max_length", 0)
        if max_len and len(value) > max_len:
            return f"「{label}」不能超过 {max_len} 个字符"
        pattern = config.get("pattern", "")
        if pattern:
            if not re.match(pattern, value):
                return f"「{label}」格式不正确"

    elif field_type == "select":
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        if value not in valid_values:
            return f"「{label}」的选项无效"

    elif field_type == "multiselect":
        if not isinstance(value, list):
            return f"「{label}」需要是列表"
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        for v in value:
            if v not in valid_values:
                return f"「{label}」包含无效选项: {v}"
        min_select = config.get("min_select", 0)
        max_select = config.get("max_select", 0)
        if min_select and len(value) < min_select:
            return f"「{label}」至少选择 {min_select} 项"
        if max_select and len(value) > max_select:
            return f"「{label}」最多选择 {max_select} 项"

    elif field_type == "rating":
        if not isinstance(value, (int, float)):
            try:
                value = int(value)
            except (ValueError, TypeError):
                return f"「{label}」需要是数字"
        r_min = config.get("min", 1)
        r_max = config.get("max", 5)
        if not (r_min <= int(value) <= r_max):
            return f"「{label}」需要在 {r_min}-{r_max} 之间"

    elif field_type == "email":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value):
            return f"「{label}」邮箱格式不正确"

    elif field_type == "date":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        try:
            datetime.fromisoformat(value)
        except ValueError:
            # 允许纯日期格式 YYYY-MM-DD
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", value):
                return f"「{label}」日期格式不正确"

    elif field_type == "radio":
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        if value not in valid_values:
            return f"「{label}」的选项无效"

    elif field_type == "checkbox":
        if not isinstance(value, list):
            return f"「{label}」需要是列表"
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        for v in value:
            if v not in valid_values:
                return f"「{label}」包含无效选项: {v}"

    elif field_type == "url":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        if not re.match(r"^https?://", value):
            return f"「{label}」需要是有效的 URL"

    elif field_type == "phone":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        if not re.match(r"^\+?[\d\s\-()]{7,}$", value):
            return f"「{label}」电话格式不正确"

    return None


def _evaluate_conditions(conditions: list[dict], logic: str, answers: dict[str, Any]) -> bool:
    """评估字段的条件显示规则。
    
    返回 True 表示字段应该显示（条件满足）。
    """
    if not conditions:
        return True
    
    results = []
    for cond in conditions:
        field_id = cond.get("field_id", "")
        operator = cond.get("operator", "eq")
        cond_val = cond.get("value")
        answer = answers.get(field_id)
        
        if operator == "eq":
            # 兼容数字和字符串比较
            if answer is None:
                results.append(False)
            else:
                results.append(str(answer) == str(cond_val))
        elif operator == "neq":
            if answer is None:
                results.append(True)
            else:
                results.append(str(answer) != str(cond_val))
        elif operator == "contains":
            if not answer:
                results.append(False)
            elif isinstance(answer, list):
                results.append(str(cond_val) in answer)
            else:
                results.append(str(cond_val) in str(answer))
        elif operator == "gt":
            try:
                results.append(float(answer) > float(cond_val))
            except (ValueError, TypeError):
                results.append(False)
        elif operator == "lt":
            try:
                results.append(float(answer) < float(cond_val))
            except (ValueError, TypeError):
                results.append(False)
        else:
            results.append(True)
    
    if logic == "and":
        return all(results)
    else:
        return any(results)


def _validate_answers(answers: dict[str, Any], definition: dict) -> list[str]:
    """校验所有字段的答案，返回错误列表。
    
    条件显示逻辑：当字段有条件时，根据当前 answers 评估条件，
    不满足条件的字段跳过校验（隐藏字段不需要提交/校验）。
    """
    errors = []
    fields = definition.get("fields", [])

    # 按字段定义校验
    for field in fields:
        if not field.get("visible", True):
            continue
        # 布局元素不校验
        if field.get("type") in ("section", "divider", "description", "hidden"):
            continue
        field_id = field.get("id", "")
        value = answers.get(field_id)
        
        # 条件显示评估：不满足条件的字段跳过校验
        conditions = field.get("conditions", [])
        if conditions:
            logic = field.get("condition_logic", "and")
            if not _evaluate_conditions(conditions, logic, answers):
                continue
        
        error = _validate_field_answer(field, value)
        if error:
            errors.append(error)

    # 检查回答中是否有不在定义中的字段（可选：忽略未知字段）
    defined_ids = {f.get("id") for f in fields}
    for answer_id in answers:
        if answer_id not in defined_ids:
            # 未知字段，忽略（不报错）
            pass

    return errors


# ── 端点 ──


@router.get("/{token}")
def get_form(token: str, db: Session = Depends(get_db)):
    """获取表单定义（公开填写入口）。"""
    share, form = _resolve_share(token, db)

    # 增加浏览计数
    share.view_count += 1
    db.commit()

    definition = form.definition or {}
    return {
        "title": form.title,
        "description": form.description,
        "fields": definition.get("fields", []),
        "layout": definition.get("layout", {}),
    }


@router.post("/{token}/responses", status_code=201)
def submit_response(
    token: str,
    body: ResponseSubmit,
    request: Request,
    db: Session = Depends(get_db),
):
    """提交表单回复（核心端点）。"""
    share, form = _resolve_share(token, db)
    _check_form_state(form, share, db)

    definition = form.definition or {}

    # 字段级校验
    errors = _validate_answers(body.answers, definition)
    if errors:
        raise HTTPException(status_code=400, detail={"errors": errors})

    # 处理文件引用
    file_refs = body.files or {}
    if file_refs:
        for field_id, file_ids in file_refs.items():
            for fid in file_ids:
                file_rec = db.query(FormFile).filter(FormFile.id == fid, FormFile.form_id == form.id).first()
                if not file_rec:
                    raise HTTPException(status_code=400, detail=f"文件 ID {fid} 不存在或不属于此表单")

    # 收集客户端信息
    ip = request.client.host if request.client else ""
    ua = request.headers.get("user-agent", "")

    # 保存回复
    response = FormResponse(
        form_id=form.id,
        share_token=token[:16],
        respondent_ip=ip,
        respondent_ua=ua,
        answers=body.answers,
        files=file_refs,
    )
    db.add(response)
    db.commit()
    db.refresh(response)

    return {"id": response.id, "created_at": response.created_at.isoformat()}


@router.post("/{token}/upload")
async def upload_file(
    token: str,
    file: UploadFile = File(...),
    field_id: str = FastAPIForm(""),
    db: Session = Depends(get_db),
):
    """上传文件到表单（返回 file_id，附带在 responses 提交时引用）。"""
    share, form = _resolve_share(token, db)
    _check_form_state(form, share, db)

    # MIME 校验
    content_type = file.content_type or ""
    if not any(content_type.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES):
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {content_type}")

    # 读取文件内容
    content = await file.read()
    if len(content) > _MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(status_code=413, detail=f"文件大小超过 {_MAX_UPLOAD_SIZE_MB}MB 限制")

    # 存储文件
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{file.filename}"
    stored_path = str(_UPLOAD_DIR / stored_name)
    with open(stored_path, "wb") as f:
        f.write(content)

    # 保存记录
    file_record = FormFile(
        form_id=form.id,
        field_id=field_id,
        original_name=file.filename or "unknown",
        stored_path=stored_path,
        mime_type=content_type,
        size_bytes=len(content),
    )
    db.add(file_record)
    db.commit()
    db.refresh(file_record)

    return {
        "file_id": file_record.id,
        "field_id": field_id,
        "original_name": file_record.original_name,
    }


@router.get("/{token}/status")
def get_form_status(token: str, db: Session = Depends(get_db)):
    """获取表单状态（是否可填写）。"""
    share, form = _resolve_share(token, db)

    if form.status != "published":
        return {"fillable": False, "reason": "表单未发布或已关闭"}

    # 检查过期
    settings_data = form.settings or {}
    deadline = settings_data.get("deadline")
    now = datetime.now(timezone.utc)

    if share.expires_at:
        exp = share.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            return {"fillable": False, "reason": "表单链接已过期"}

    if deadline:
        if isinstance(deadline, str):
            try:
                deadline_dt = datetime.fromisoformat(deadline)
            except ValueError:
                deadline_dt = None
        else:
            deadline_dt = deadline
        if deadline_dt:
            if deadline_dt.tzinfo is None:
                deadline_dt = deadline_dt.replace(tzinfo=timezone.utc)
            if deadline_dt < now:
                return {"fillable": False, "reason": "表单已过截止时间"}

    # 检查最大回复数
    max_responses = settings_data.get("max_responses", 0)
    if max_responses > 0:
        count = db.query(FormResponse).filter(FormResponse.form_id == form.id).count()
        if count >= max_responses:
            return {"fillable": False, "reason": "表单已达到最大回复数上限"}

    return {"fillable": True}
