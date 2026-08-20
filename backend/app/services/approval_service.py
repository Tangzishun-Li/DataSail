"""审批服务（Run65 Phase 9-4）。

核心业务逻辑：创建审批、批准/驳回步骤、查询待审批/历史。
参照 01-轨道文本.md Phase 9 P9-4 实现细节。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models.form_approval import (
    FormApprovalChain,
    FormApprovalRecord,
    FormApprovalStep,
    FormResponseApproval,
)
from ..models.forms import FormResponse


def create_approval_for_response(
    response: FormResponse,
    chain: FormApprovalChain,
    db: Session,
) -> FormResponseApproval:
    """为回复创建审批实例（提交回复时调用）。

    Returns: FormResponseApproval 实例（已提交到 DB）。
    """
    approval = FormResponseApproval(
        response_id=response.id,
        chain_id=chain.id,
        current_step=1,
        status="pending",
    )
    db.add(approval)
    db.commit()
    db.refresh(approval)
    return approval


def approve_step(
    approval_id: int,
    approver_id: int,
    comment: str,
    db: Session,
) -> FormResponseApproval:
    """审批人批准当前步骤。

    - 验证审批实例存在且为 pending
    - 验证当前步骤的 approver_id 匹配
    - 记录操作到 FormApprovalRecord
    - 若为最后一步 → 整体 approved，回复状态 → submitted
    - 否则 current_step + 1

    Raises: ValueError 如果审批无效。
    """
    approval = db.query(FormResponseApproval).filter(
        FormResponseApproval.id == approval_id
    ).first()
    if not approval:
        raise ValueError("审批实例不存在")
    if approval.status != "pending":
        raise ValueError(f"审批已结束，当前状态: {approval.status}")

    # 获取当前步骤定义
    chain = db.query(FormApprovalChain).filter(
        FormApprovalChain.id == approval.chain_id
    ).first()
    if not chain:
        raise ValueError("审批链不存在")

    steps = (
        db.query(FormApprovalStep)
        .filter(FormApprovalStep.chain_id == chain.id)
        .order_by(FormApprovalStep.step_order)
        .all()
    )
    current_step_def = None
    for s in steps:
        if s.step_order == approval.current_step:
            current_step_def = s
            break
    if not current_step_def:
        raise ValueError(f"审批步骤 {approval.current_step} 不存在")

    # 验证审批人匹配
    if current_step_def.approver_type == "user":
        if current_step_def.approver_id != approver_id:
            raise ValueError("您不是该步骤的审批人")

    # 验证 require_comment
    if current_step_def.require_comment and not comment.strip():
        raise ValueError("该步骤要求填写审批意见")

    # 记录操作
    record = FormApprovalRecord(
        approval_id=approval.id,
        step_order=approval.current_step,
        approver_id=approver_id,
        action="approve",
        comment=comment,
    )
    db.add(record)

    # 判断是否为最后一步
    max_step = max(s.step_order for s in steps) if steps else 1
    if approval.current_step >= max_step:
        # 全部通过 → approved
        approval.status = "approved"
        approval.updated_at = datetime.now(timezone.utc)
        # 更新回复状态为 submitted
        response = db.query(FormResponse).filter(
            FormResponse.id == approval.response_id
        ).first()
        if response:
            response.status = "submitted"
    else:
        # 推进到下一步
        approval.current_step += 1
        approval.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(approval)
    return approval


def reject_step(
    approval_id: int,
    approver_id: int,
    comment: str,
    db: Session,
) -> FormResponseApproval:
    """审批人驳回当前步骤。

    任何一步 reject → 整体 rejected，回复状态 → rejected。
    """
    approval = db.query(FormResponseApproval).filter(
        FormResponseApproval.id == approval_id
    ).first()
    if not approval:
        raise ValueError("审批实例不存在")
    if approval.status != "pending":
        raise ValueError(f"审批已结束，当前状态: {approval.status}")

    # 获取当前步骤定义
    chain = db.query(FormApprovalChain).filter(
        FormApprovalChain.id == approval.chain_id
    ).first()
    if not chain:
        raise ValueError("审批链不存在")

    steps = (
        db.query(FormApprovalStep)
        .filter(FormApprovalStep.chain_id == chain.id)
        .order_by(FormApprovalStep.step_order)
        .all()
    )
    current_step_def = None
    for s in steps:
        if s.step_order == approval.current_step:
            current_step_def = s
            break
    if not current_step_def:
        raise ValueError(f"审批步骤 {approval.current_step} 不存在")

    # 验证审批人匹配
    if current_step_def.approver_type == "user":
        if current_step_def.approver_id != approver_id:
            raise ValueError("您不是该步骤的审批人")

    # 记录操作
    record = FormApprovalRecord(
        approval_id=approval.id,
        step_order=approval.current_step,
        approver_id=approver_id,
        action="reject",
        comment=comment,
    )
    db.add(record)

    # 驳回 → 整体 rejected
    approval.status = "rejected"
    approval.updated_at = datetime.now(timezone.utc)

    # 更新回复状态为 rejected
    response = db.query(FormResponse).filter(
        FormResponse.id == approval.response_id
    ).first()
    if response:
        response.status = "rejected"

    db.commit()
    db.refresh(approval)
    return approval


def get_pending_approvals(user_id: int, db: Session) -> list[dict]:
    """获取当前用户待审批列表。"""
    # 查找所有步骤审批人为当前用户且处于 pending 的审批实例
    approvals = (
        db.query(FormResponseApproval)
        .join(FormApprovalChain, FormResponseApproval.chain_id == FormApprovalChain.id)
        .join(FormApprovalStep, FormApprovalStep.chain_id == FormApprovalChain.id)
        .filter(
            FormResponseApproval.status == "pending",
            FormApprovalStep.approver_type == "user",
            FormApprovalStep.approver_id == user_id,
            FormApprovalStep.step_order == FormResponseApproval.current_step,
        )
        .all()
    )

    results = []
    for a in approvals:
        response = db.query(FormResponse).filter(
            FormResponse.id == a.response_id
        ).first()
        chain = db.query(FormApprovalChain).filter(
            FormApprovalChain.id == a.chain_id
        ).first()
        results.append({
            "id": a.id,
            "response_id": a.response_id,
            "chain_name": chain.name if chain else "",
            "current_step": a.current_step,
            "status": a.status,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "answers": response.answers if response else {},
            "form_id": response.form_id if response else 0,
        })
    return results


def get_approval_history(response_id: int, db: Session) -> dict | None:
    """获取回复的审批历史。"""
    approval = db.query(FormResponseApproval).filter(
        FormResponseApproval.response_id == response_id
    ).first()
    if not approval:
        return None

    records = (
        db.query(FormApprovalRecord)
        .filter(FormApprovalRecord.approval_id == approval.id)
        .order_by(FormApprovalRecord.step_order, FormApprovalRecord.created_at)
        .all()
    )

    chain = db.query(FormApprovalChain).filter(
        FormApprovalChain.id == approval.chain_id
    ).first()
    steps = []
    if chain:
        steps = (
            db.query(FormApprovalStep)
            .filter(FormApprovalStep.chain_id == chain.id)
            .order_by(FormApprovalStep.step_order)
            .all()
        )

    return {
        "id": approval.id,
        "response_id": approval.response_id,
        "chain_name": chain.name if chain else "",
        "current_step": approval.current_step,
        "status": approval.status,
        "created_at": approval.created_at.isoformat() if approval.created_at else None,
        "updated_at": approval.updated_at.isoformat() if approval.updated_at else None,
        "steps": [
            {
                "step_order": s.step_order,
                "approver_id": s.approver_id,
                "approver_type": s.approver_type,
                "require_comment": s.require_comment,
            }
            for s in steps
        ],
        "records": [
            {
                "step_order": r.step_order,
                "approver_id": r.approver_id,
                "action": r.action,
                "comment": r.comment,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in records
        ],
    }


def get_active_chain(form_id: int, db: Session) -> FormApprovalChain | None:
    """获取表单当前启用的审批链。"""
    return db.query(FormApprovalChain).filter(
        FormApprovalChain.form_id == form_id,
        FormApprovalChain.is_active == True,  # noqa: E712
    ).first()
