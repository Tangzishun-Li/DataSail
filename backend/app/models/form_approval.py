"""表单审批流 ORM 模型（Run65 Phase 9-4）。

四张新表：approval_chains / approval_steps / response_approvals / approval_records。
"""
from __future__ import annotations
from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from ..db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class FormApprovalChain(Base):
    """审批链定义：一个表单可以关联多条审批链，启用一条。"""
    __tablename__ = "approval_chains"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    steps: Mapped[list["FormApprovalStep"]] = relationship(
        back_populates="chain", cascade="all, delete-orphan",
        order_by="FormApprovalStep.step_order",
    )

    __table_args__ = (
        Index("idx_approval_chains_form", "form_id"),
    )


class FormApprovalStep(Base):
    """审批步骤：审批链中的一步，按 step_order 顺序执行。"""
    __tablename__ = "approval_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chain_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("approval_chains.id", ondelete="CASCADE"), nullable=False
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    approver_type: Mapped[str] = mapped_column(
        String(16), default="user", nullable=False
    )
    approver_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    require_comment: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    chain: Mapped[FormApprovalChain] = relationship(back_populates="steps")

    __table_args__ = (
        Index("idx_approval_steps_chain", "chain_id"),
    )


class FormResponseApproval(Base):
    """回复审批实例：提交回复后若有关联审批链则创建。"""
    __tablename__ = "response_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    response_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("form_responses.id", ondelete="CASCADE"), nullable=False
    )
    chain_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("approval_chains.id"), nullable=False
    )
    current_step: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="pending", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    records: Mapped[list["FormApprovalRecord"]] = relationship(
        back_populates="approval", cascade="all, delete-orphan",
        order_by="FormApprovalRecord.step_order",
    )

    __table_args__ = (
        Index("idx_response_approvals_response", "response_id"),
        Index("idx_response_approvals_status", "status"),
    )


class FormApprovalRecord(Base):
    """审批操作记录。"""
    __tablename__ = "approval_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    approval_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("response_approvals.id", ondelete="CASCADE"), nullable=False
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    approver_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)

    approval: Mapped[FormResponseApproval] = relationship(back_populates="records")

    __table_args__ = (
        Index("idx_approval_records_approval", "approval_id"),
    )
