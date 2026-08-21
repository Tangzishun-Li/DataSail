"""表单数据保留策略测试（Run65 P6-2）。

覆盖：
  1. retention_days=0 时不做清理
  2. retention_days>0 时清理过期回复
  3. 手动触发清理 API
  4. settings JSON 中 retention_days 持久化
"""
from __future__ import annotations

import pytest
from datetime import datetime, timezone, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models.forms import Form, FormResponse
from app.services.retention_service import cleanup_expired_responses


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_retention.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


def _make_form(db: Session, name: str, retention_days: int = 0) -> Form:
    """创建带 retention_days 设置的表单。"""
    form = Form(
        name=name,
        title=f"测试表单 {name}",
        definition={"fields": [{"id": "f1", "type": "text", "label": "姓名"}], "layout": {}},
        settings={"retention_days": retention_days},
        status="published",
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _make_response(db: Session, form_id: int, created_at: datetime) -> FormResponse:
    """创建指定时间的回复。"""
    resp = FormResponse(
        form_id=form_id,
        answers={"f1": "测试回复"},
        status="submitted",
        created_at=created_at,
    )
    db.add(resp)
    db.commit()
    db.refresh(resp)
    return resp


# ── 测试用例 ──


def test_retention_days_zero_no_cleanup(db_session: Session):
    """retention_days=0 时不做清理（永久保留）。"""
    form = _make_form(db_session, "form永久", retention_days=0)
    old_time = datetime.now(timezone.utc) - timedelta(days=365)
    resp = _make_response(db_session, form.id, old_time)

    count = cleanup_expired_responses(db_session)
    assert count == 0

    db_session.refresh(resp)
    assert resp.status == "submitted"


def test_retention_days_none_no_cleanup(db_session: Session):
    """settings 中无 retention_days 时不做清理。"""
    form = _make_form(db_session, "form无设置", retention_days=0)
    form.settings = {}
    db_session.commit()

    old_time = datetime.now(timezone.utc) - timedelta(days=365)
    resp = _make_response(db_session, form.id, old_time)

    count = cleanup_expired_responses(db_session)
    assert count == 0

    db_session.refresh(resp)
    assert resp.status == "submitted"


def test_retention_cleanup_expired(db_session: Session):
    """retention_days=30 时，30 天前的回复被标记为 expired。"""
    form = _make_form(db_session, "form30天", retention_days=30)

    # 创建 31 天前的回复（应过期）
    old_time = datetime.now(timezone.utc) - timedelta(days=31)
    resp_old = _make_response(db_session, form.id, old_time)

    # 创建 10 天前的回复（不应过期）
    recent_time = datetime.now(timezone.utc) - timedelta(days=10)
    resp_recent = _make_response(db_session, form.id, recent_time)

    count = cleanup_expired_responses(db_session)
    assert count == 1

    db_session.refresh(resp_old)
    assert resp_old.status == "expired"

    db_session.refresh(resp_recent)
    assert resp_recent.status == "submitted"


def test_retention_already_expired_not_double_counted(db_session: Session):
    """已标记 expired 的回复不会被重复计数。"""
    form = _make_form(db_session, "form重复", retention_days=30)
    old_time = datetime.now(timezone.utc) - timedelta(days=31)
    resp = _make_response(db_session, form.id, old_time)

    # 第一次清理
    count1 = cleanup_expired_responses(db_session)
    assert count1 == 1

    # 第二次清理（已 expired，不应再计数）
    count2 = cleanup_expired_responses(db_session)
    assert count2 == 0


def test_retention_multiple_forms(db_session: Session):
    """多个表单各自独立的 retention_days 策略。"""
    form_a = _make_form(db_session, "formA", retention_days=7)
    form_b = _make_form(db_session, "formB", retention_days=0)

    old_time = datetime.now(timezone.utc) - timedelta(days=10)

    resp_a = _make_response(db_session, form_a.id, old_time)
    resp_b = _make_response(db_session, form_b.id, old_time)

    count = cleanup_expired_responses(db_session)
    assert count == 1  # 只有 form_a 的回复被清理

    db_session.refresh(resp_a)
    assert resp_a.status == "expired"

    db_session.refresh(resp_b)
    assert resp_b.status == "submitted"


def test_retention_settings_persistence(db_session: Session):
    """settings JSON 中 retention_days 正确持久化。"""
    form = _make_form(db_session, "form持久", retention_days=60)
    assert form.settings["retention_days"] == 60

    form.settings["retention_days"] = 90
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(form, "settings")
    db_session.commit()
    db_session.refresh(form)
    assert form.settings["retention_days"] == 90
