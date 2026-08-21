"""表单审批流测试（Run65 Phase 9-4）。

覆盖：审批链 CRUD、审批步骤 CRUD、审批操作（批准/驳回）、回复提交触发审批。
使用内存 SQLite，不依赖外部库。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models import User
from app.models.form_approval import (
    FormApprovalChain,
    FormApprovalRecord,
    FormApprovalStep,
    FormResponseApproval,
)
from app.models.forms import Form, FormResponse
from app.services.approval_service import (
    approve_step,
    create_approval_for_response,
    get_active_chain,
    get_approval_history,
    get_pending_approvals,
    reject_step,
)


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_approval.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def user(db_session: Session) -> User:
    """创建测试用户。"""
    u = User(username="approver1", password_hash="fakehash", is_admin=False)
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


@pytest.fixture()
def user2(db_session: Session) -> User:
    """创建第二个测试用户。"""
    u = User(username="approver2", password_hash="fakehash", is_admin=False)
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


@pytest.fixture()
def form(db_session: Session) -> Form:
    """创建测试表单。"""
    f = Form(
        name="test_form",
        title="测试表单",
        definition={
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名", "required": True},
            ],
            "layout": {},
        },
    )
    db_session.add(f)
    db_session.commit()
    db_session.refresh(f)
    return f


@pytest.fixture()
def response(db_session: Session, form: Form) -> FormResponse:
    """创建测试回复。"""
    r = FormResponse(
        form_id=form.id,
        answers={"f1": "张三"},
        status="submitted",
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)
    return r


@pytest.fixture()
def chain(db_session: Session, form: Form) -> FormApprovalChain:
    """创建审批链。"""
    c = FormApprovalChain(form_id=form.id, name="两级审批", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


# ── 审批链 CRUD ──


def test_create_chain(db_session: Session, form: Form):
    c = FormApprovalChain(form_id=form.id, name="审批链1", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    assert c.id is not None
    assert c.name == "审批链1"
    assert c.is_active is True


def test_create_chain_with_steps(
    db_session: Session, form: Form, user: User, user2: User
):
    c = FormApprovalChain(form_id=form.id, name="两级审批", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s1 = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id, require_comment=False,
    )
    s2 = FormApprovalStep(
        chain_id=c.id, step_order=2, approver_type="user",
        approver_id=user2.id, require_comment=True,
    )
    db_session.add_all([s1, s2])
    db_session.commit()

    steps = (
        db_session.query(FormApprovalStep)
        .filter(FormApprovalStep.chain_id == c.id)
        .order_by(FormApprovalStep.step_order)
        .all()
    )
    assert len(steps) == 2
    assert steps[0].step_order == 1
    assert steps[1].step_order == 2
    assert steps[1].require_comment is True


def test_delete_chain_cascades_steps(
    db_session: Session, form: Form, user: User
):
    c = FormApprovalChain(form_id=form.id, name="审批链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    db_session.add(s)
    db_session.commit()

    db_session.delete(c)
    db_session.commit()

    remaining = db_session.query(FormApprovalStep).filter(
        FormApprovalStep.chain_id == c.id
    ).count()
    assert remaining == 0


def test_get_active_chain(db_session: Session, form: Form):
    c = FormApprovalChain(form_id=form.id, name="活跃链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    found = get_active_chain(form.id, db_session)
    assert found is not None
    assert found.id == c.id


def test_get_active_chain_none(db_session: Session, form: Form):
    found = get_active_chain(form.id, db_session)
    assert found is None


# ── 审批操作 ──


def test_single_step_approve(
    db_session: Session, form: Form, response: FormResponse,
    user: User,
):
    """单步审批：一步通过。"""
    c = FormApprovalChain(form_id=form.id, name="单步审批", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    db_session.add(s)
    db_session.commit()

    approval = create_approval_for_response(response, c, db_session)
    assert approval.status == "pending"
    assert approval.current_step == 1

    # 批准
    result = approve_step(approval.id, user.id, "同意", db_session)
    assert result.status == "approved"

    # 回复状态应变为 submitted
    db_session.refresh(response)
    assert response.status == "submitted"


def test_multi_step_approve(
    db_session: Session, form: Form, response: FormResponse,
    user: User, user2: User,
):
    """多步审批：两步依次通过。"""
    c = FormApprovalChain(form_id=form.id, name="两级审批", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s1 = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    s2 = FormApprovalStep(
        chain_id=c.id, step_order=2, approver_type="user",
        approver_id=user2.id,
    )
    db_session.add_all([s1, s2])
    db_session.commit()

    approval = create_approval_for_response(response, c, db_session)

    # 第一步批准
    r1 = approve_step(approval.id, user.id, "", db_session)
    assert r1.status == "pending"
    assert r1.current_step == 2

    # 第二步批准
    r2 = approve_step(approval.id, user2.id, "最终同意", db_session)
    assert r2.status == "approved"

    db_session.refresh(response)
    assert response.status == "submitted"


def test_reject_step(
    db_session: Session, form: Form, response: FormResponse,
    user: User,
):
    """驳回：整体 rejected。"""
    c = FormApprovalChain(form_id=form.id, name="审批链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    db_session.add(s)
    db_session.commit()

    approval = create_approval_for_response(response, c, db_session)
    result = reject_step(approval.id, user.id, "不通过", db_session)
    assert result.status == "rejected"

    db_session.refresh(response)
    assert response.status == "rejected"


def test_wrong_approver_rejected(
    db_session: Session, form: Form, response: FormResponse,
    user: User, user2: User,
):
    """非当前步骤审批人不能审批。"""
    c = FormApprovalChain(form_id=form.id, name="审批链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    db_session.add(s)
    db_session.commit()

    approval = create_approval_for_response(response, c, db_session)
    with pytest.raises(ValueError, match="您不是该步骤的审批人"):
        approve_step(approval.id, user2.id, "", db_session)


def test_require_comment_enforced(
    db_session: Session, form: Form, response: FormResponse,
    user: User,
):
    """require_comment=True 时必须填写意见。"""
    c = FormApprovalChain(form_id=form.id, name="审批链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id, require_comment=True,
    )
    db_session.add(s)
    db_session.commit()

    approval = create_approval_for_response(response, c, db_session)
    with pytest.raises(ValueError, match="该步骤要求填写审批意见"):
        approve_step(approval.id, user.id, "", db_session)

    # 填写意见后可以批准
    result = approve_step(approval.id, user.id, "通过", db_session)
    assert result.status == "approved"


# ── 查询 ──


def test_get_pending_approvals(
    db_session: Session, form: Form, response: FormResponse,
    user: User,
):
    c = FormApprovalChain(form_id=form.id, name="审批链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    db_session.add(s)
    db_session.commit()

    create_approval_for_response(response, c, db_session)

    pending = get_pending_approvals(user.id, db_session)
    assert len(pending) == 1
    assert pending[0]["response_id"] == response.id


def test_get_approval_history(
    db_session: Session, form: Form, response: FormResponse,
    user: User,
):
    c = FormApprovalChain(form_id=form.id, name="审批链", is_active=True)
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)

    s = FormApprovalStep(
        chain_id=c.id, step_order=1, approver_type="user",
        approver_id=user.id,
    )
    db_session.add(s)
    db_session.commit()

    approval = create_approval_for_response(response, c, db_session)
    approve_step(approval.id, user.id, "同意", db_session)

    history = get_approval_history(response.id, db_session)
    assert history is not None
    assert history["status"] == "approved"
    assert len(history["records"]) == 1
    assert history["records"][0]["action"] == "approve"


def test_get_approval_history_none(db_session: Session, response: FormResponse):
    history = get_approval_history(response.id, db_session)
    assert history is None
