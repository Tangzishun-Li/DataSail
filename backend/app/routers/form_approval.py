"""表单审批流端点（Run65 Phase 9-4）。

11 个端点：审批链 CRUD + 审批步骤 CRUD + 审批操作。
参照 01-轨道文本.md Phase 9 P9-4。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..models.form_approval import (
    FormApprovalChain,
    FormApprovalRecord,
    FormApprovalStep,
    FormResponseApproval,
)
from ..models.forms import Form, FormResponse
from ..services import approval_service
from .deps import get_current_user, get_owned_or_404

router = APIRouter(tags=["form-approval"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class ChainCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    is_active: bool = True


class ChainUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    is_active: bool | None = None


class StepCreate(BaseModel):
    step_order: int = Field(..., ge=1)
    approver_type: Literal["user", "role", "department"] = "user"
    approver_id: int | None = None
    require_comment: bool = False


class StepUpdate(BaseModel):
    step_order: int | None = Field(default=None, ge=1)
    approver_type: Literal["user", "role", "department"] | None = None
    approver_id: int | None = None
    require_comment: bool | None = None


class ApproveRequest(BaseModel):
    comment: str = ""


class RejectRequest(BaseModel):
    comment: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _chain_to_dict(c: FormApprovalChain, db: Session) -> dict:
    steps = (
        db.query(FormApprovalStep)
        .filter(FormApprovalStep.chain_id == c.id)
        .order_by(FormApprovalStep.step_order)
        .all()
    )
    return {
        "id": c.id,
        "form_id": c.form_id,
        "name": c.name,
        "is_active": c.is_active,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "step_count": len(steps),
        "steps": [
            {
                "id": s.id,
                "step_order": s.step_order,
                "approver_type": s.approver_type,
                "approver_id": s.approver_id,
                "require_comment": s.require_comment,
            }
            for s in steps
        ],
    }


# ---------------------------------------------------------------------------
# 审批链 CRUD
# ---------------------------------------------------------------------------

@router.post("/api/forms/{form_id}/approval-chains", status_code=201)
def create_approval_chain(
    form_id: int,
    body: ChainCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """创建审批链。"""
    get_owned_or_404(db, Form, form_id, user)

    # 如果 is_active=True，取消同表单其他启用的链
    if body.is_active:
        db.query(FormApprovalChain).filter(
            FormApprovalChain.form_id == form_id,
            FormApprovalChain.is_active == True,  # noqa: E712
        ).update({"is_active": False})

    chain = FormApprovalChain(
        form_id=form_id,
        name=body.name,
        is_active=body.is_active,
    )
    db.add(chain)
    db.commit()
    db.refresh(chain)
    return _chain_to_dict(chain, db)


@router.get("/api/forms/{form_id}/approval-chains")
def list_approval_chains(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """列出表单的所有审批链。"""
    get_owned_or_404(db, Form, form_id, user)
    chains = (
        db.query(FormApprovalChain)
        .filter(FormApprovalChain.form_id == form_id)
        .order_by(FormApprovalChain.id)
        .all()
    )
    return [_chain_to_dict(c, db) for c in chains]


@router.put("/api/forms/{form_id}/approval-chains/{chain_id}")
def update_approval_chain(
    form_id: int,
    chain_id: int,
    body: ChainUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """更新审批链。"""
    get_owned_or_404(db, Form, form_id, user)
    chain = db.query(FormApprovalChain).filter(
        FormApprovalChain.id == chain_id,
        FormApprovalChain.form_id == form_id,
    ).first()
    if not chain:
        raise HTTPException(404, "审批链不存在")

    if body.name is not None:
        chain.name = body.name
    if body.is_active is not None:
        if body.is_active:
            # 取消同表单其他启用的链
            db.query(FormApprovalChain).filter(
                FormApprovalChain.form_id == form_id,
                FormApprovalChain.id != chain_id,
                FormApprovalChain.is_active == True,  # noqa: E712
            ).update({"is_active": False})
        chain.is_active = body.is_active

    db.commit()
    db.refresh(chain)
    return _chain_to_dict(chain, db)


@router.delete("/api/forms/{form_id}/approval-chains/{chain_id}")
def delete_approval_chain(
    form_id: int,
    chain_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """删除审批链（级联删除步骤）。"""
    get_owned_or_404(db, Form, form_id, user)
    chain = db.query(FormApprovalChain).filter(
        FormApprovalChain.id == chain_id,
        FormApprovalChain.form_id == form_id,
    ).first()
    if not chain:
        raise HTTPException(404, "审批链不存在")

    db.delete(chain)
    db.commit()
    return {"id": chain_id, "deleted": True}


# ---------------------------------------------------------------------------
# 审批步骤 CRUD
# ---------------------------------------------------------------------------

@router.post(
    "/api/forms/{form_id}/approval-chains/{chain_id}/steps",
    status_code=201,
)
def create_approval_step(
    form_id: int,
    chain_id: int,
    body: StepCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """添加审批步骤。"""
    get_owned_or_404(db, Form, form_id, user)
    chain = db.query(FormApprovalChain).filter(
        FormApprovalChain.id == chain_id,
        FormApprovalChain.form_id == form_id,
    ).first()
    if not chain:
        raise HTTPException(404, "审批链不存在")

    # 检查 step_order 不重复
    existing = db.query(FormApprovalStep).filter(
        FormApprovalStep.chain_id == chain_id,
        FormApprovalStep.step_order == body.step_order,
    ).first()
    if existing:
        raise HTTPException(409, f"步骤序号 {body.step_order} 已存在")

    step = FormApprovalStep(
        chain_id=chain_id,
        step_order=body.step_order,
        approver_type=body.approver_type,
        approver_id=body.approver_id,
        require_comment=body.require_comment,
    )
    db.add(step)
    db.commit()
    db.refresh(step)
    return {
        "id": step.id,
        "chain_id": step.chain_id,
        "step_order": step.step_order,
        "approver_type": step.approver_type,
        "approver_id": step.approver_id,
        "require_comment": step.require_comment,
    }


@router.put(
    "/api/forms/{form_id}/approval-chains/{chain_id}/steps/{step_id}"
)
def update_approval_step(
    form_id: int,
    chain_id: int,
    step_id: int,
    body: StepUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """更新审批步骤。"""
    get_owned_or_404(db, Form, form_id, user)
    step = db.query(FormApprovalStep).filter(
        FormApprovalStep.id == step_id,
        FormApprovalStep.chain_id == chain_id,
    ).first()
    if not step:
        raise HTTPException(404, "审批步骤不存在")

    if body.step_order is not None:
        existing = db.query(FormApprovalStep).filter(
            FormApprovalStep.chain_id == chain_id,
            FormApprovalStep.step_order == body.step_order,
            FormApprovalStep.id != step_id,
        ).first()
        if existing:
            raise HTTPException(409, f"步骤序号 {body.step_order} 已存在")
        step.step_order = body.step_order
    if body.approver_type is not None:
        step.approver_type = body.approver_type
    if body.approver_id is not None:
        step.approver_id = body.approver_id
    if body.require_comment is not None:
        step.require_comment = body.require_comment

    db.commit()
    db.refresh(step)
    return {
        "id": step.id,
        "chain_id": step.chain_id,
        "step_order": step.step_order,
        "approver_type": step.approver_type,
        "approver_id": step.approver_id,
        "require_comment": step.require_comment,
    }


@router.delete(
    "/api/forms/{form_id}/approval-chains/{chain_id}/steps/{step_id}"
)
def delete_approval_step(
    form_id: int,
    chain_id: int,
    step_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """删除审批步骤。"""
    get_owned_or_404(db, Form, form_id, user)
    step = db.query(FormApprovalStep).filter(
        FormApprovalStep.id == step_id,
        FormApprovalStep.chain_id == chain_id,
    ).first()
    if not step:
        raise HTTPException(404, "审批步骤不存在")

    db.delete(step)
    db.commit()
    return {"id": step_id, "deleted": True}


# ---------------------------------------------------------------------------
# 审批操作
# ---------------------------------------------------------------------------

@router.get("/api/approvals/pending")
def list_pending_approvals(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """当前用户待审批列表。"""
    return approval_service.get_pending_approvals(user.id, db)


@router.get("/api/approvals/{approval_id}")
def get_approval_detail(
    approval_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """审批详情（含审批历史）。"""
    approval = db.query(FormResponseApproval).filter(
        FormResponseApproval.id == approval_id,
    ).first()
    if not approval:
        raise HTTPException(404, "审批实例不存在")
    history = approval_service.get_approval_history(approval.response_id, db)
    if not history:
        raise HTTPException(404, "审批历史不存在")
    return history


@router.post("/api/approvals/{approval_id}/approve")
def approve_approval(
    approval_id: int,
    body: ApproveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """批准当前步骤。"""
    try:
        approval = approval_service.approve_step(
            approval_id=approval_id,
            approver_id=user.id,
            comment=body.comment,
            db=db,
        )
        return {
            "id": approval.id,
            "status": approval.status,
            "current_step": approval.current_step,
            "message": "审批通过" if approval.status == "approved" else "已批准，等待下一步",
        }
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/approvals/{approval_id}/reject")
def reject_approval(
    approval_id: int,
    body: RejectRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """驳回当前步骤。"""
    try:
        approval = approval_service.reject_step(
            approval_id=approval_id,
            approver_id=user.id,
            comment=body.comment,
            db=db,
        )
        return {
            "id": approval.id,
            "status": approval.status,
            "current_step": approval.current_step,
            "message": "已驳回",
        }
    except ValueError as e:
        raise HTTPException(400, str(e))
