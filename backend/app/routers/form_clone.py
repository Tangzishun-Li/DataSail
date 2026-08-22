"""P11-2：表单克隆 — 一键复制表单（含字段定义+设置）。

POST /api/forms/{form_id}/clone 单一端点：

- 深拷贝 definition / settings / theme（copy.deepcopy，副本与源互不影响）；
- status 强制 "draft"；published_at / closed_at 置 NULL；openapi_enabled
  置模型默认 None（P7-1 开关不随源表单继承）；
- title = f"{src.title}（副本）"；name 缺省 f"{src.name} 的副本"，
  body 可传 {"name": str} 覆盖；name 与现有表单冲突 → 409
  （对齐 POST /api/forms 的行为与文案）；
- 只克隆表单本体：shares / responses / webhooks / sync / push /
  approval chains 一律不克隆（路线图措辞「含字段定义+设置」），
  linked_flow_id 同属运行链路绑定，亦不继承；description 属表单本体，
  随源复制；
- 审计：log_form_audit(action="cloned") 记在新表单上（创建类事件的
  记录口径与 "created" 一致），detail 带来源信息；
- 返回 201 {id, name, title, status: "draft"}；
- 权限：.deps.get_owned_or_404 惯例（不存在或无权统一 404）。

路由注册顺序：main.py 中本 router 必须在 forms.router 之前 include
（同 prefix 路由先注册先匹配，惯例同 P10 两卡）。
"""
from __future__ import annotations

import copy

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, User
from ..services.audit_service import log_action as log_form_audit
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-clone"])


class FormCloneRequest(BaseModel):
    """克隆入参：仅可覆盖新表单 name；其余字段由克隆语义决定。"""

    name: str | None = Field(default=None, max_length=128)


@router.post("/{form_id}/clone", status_code=201)
def clone_form(
    form_id: int,
    body: FormCloneRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/clone — 克隆表单（生成草稿副本）。"""
    src = get_owned_or_404(db, Form, form_id, user)

    new_name = (body.name if body else None) or f"{src.name} 的副本"
    if db.query(Form).filter(Form.name == new_name).first():
        raise HTTPException(409, f"表单名称 '{new_name}' 已存在")

    form = Form(
        name=new_name,
        title=f"{src.title}（副本）",
        description=src.description,
        definition=copy.deepcopy(src.definition),
        status="draft",
        settings=copy.deepcopy(src.settings),
        theme=src.theme,
        owner_id=user.id,
        # linked_flow_id 不继承：流程绑定属运行链路，不在「表单本体」范围内
        openapi_enabled=None,
    )
    db.add(form)
    db.commit()
    db.refresh(form)

    # P6-5 审计：克隆事件记在新表单上，detail 带来源
    log_form_audit(
        db,
        form_id=form.id,
        user_id=user.id,
        action="cloned",
        detail={
            "source_form_id": src.id,
            "source_name": src.name,
            "name": form.name,
            "title": form.title,
        },
        ip_address="",
    )
    db.commit()

    return {
        "id": form.id,
        "name": form.name,
        "title": form.title,
        "status": form.status,
    }
