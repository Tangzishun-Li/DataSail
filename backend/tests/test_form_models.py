"""表单收集模块 ORM 模型 CRUD 测试（Run65 P1-1）。

覆盖：Form / FormShare / FormResponse / FormFile 四表基础 CRUD。
使用内存 SQLite，不依赖外部库。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from app.db import Base
from app.models.forms import Form, FormFile, FormResponse, FormShare


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_forms.db",
        connect_args={"check_same_thread": False},
    )
    # 导入所有模型以注册到 Base.metadata，再 create_all
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


# ── Form CRUD ──


def test_create_form(db_session: Session):
    """创建表单，验证字段落库。"""
    form = Form(
        name="survey_001",
        title="客户满意度调查",
        description="请对我们的服务进行评价",
        definition={
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名", "required": True, "order": 0},
                {"id": "f2", "type": "rating", "label": "满意度", "required": True, "order": 1, "config": {"min": 1, "max": 5}},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
    )
    db_session.add(form)
    db_session.commit()
    db_session.refresh(form)

    assert form.id is not None
    assert form.status == "draft"
    assert form.theme == "default"
    assert len(form.definition["fields"]) == 2
    assert form.settings == {}


def test_update_form(db_session: Session):
    """更新表单定义。"""
    form = Form(name="f2", title="T2", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.commit()
    db_session.refresh(form)

    form.title = "新标题"
    form.definition = {
        "fields": [{"id": "f1", "type": "number", "label": "数量", "required": False, "order": 0}],
        "layout": {"columns": 2},
    }
    db_session.commit()
    db_session.refresh(form)

    assert form.title == "新标题"
    assert form.definition["layout"]["columns"] == 2


def test_delete_form_cascade(db_session: Session):
    """删除表单时级联删除关联的 form_shares / form_responses / form_files。"""
    form = Form(name="f3", title="T3", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.flush()

    share = FormShare(
        form_id=form.id,
        token_hash="abc123hash",
        token_prefix="abc12345",
    )
    response = FormResponse(
        form_id=form.id,
        answers={"f1": "测试回答"},
    )
    db_session.add_all([share, response])
    db_session.flush()

    file_rec = FormFile(
        response_id=response.id,
        form_id=form.id,
        field_id="f1",
        original_name="test.txt",
        stored_path="/tmp/test.txt",
        mime_type="text/plain",
    )
    db_session.add(file_rec)
    db_session.commit()

    db_session.delete(form)
    db_session.commit()

    assert db_session.query(FormShare).count() == 0
    assert db_session.query(FormResponse).count() == 0
    assert db_session.query(FormFile).count() == 0


# ── FormShare CRUD ──


def test_create_share_and_index(db_session: Session):
    """创建分享链接，验证 token_hash 索引。"""
    form = Form(name="f4", title="T4", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.flush()

    share = FormShare(
        form_id=form.id,
        token_hash="def456hash",
        token_prefix="def45678",
    )
    db_session.add(share)
    db_session.commit()
    db_session.refresh(share)

    assert share.id is not None
    assert share.is_active == 1
    assert share.view_count == 0
    assert share.max_views == 0

    # 验证 token_hash 索引存在
    engine = db_session.get_bind()
    insp = inspect(engine)
    indexes = {idx["name"] for idx in insp.get_indexes("form_shares")}
    assert "idx_form_shares_token" in indexes


def test_deactivate_share(db_session: Session):
    """停用分享链接。"""
    form = Form(name="f5", title="T5", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.flush()

    share = FormShare(
        form_id=form.id,
        token_hash="ghi789hash",
        token_prefix="ghi78901",
    )
    db_session.add(share)
    db_session.commit()

    share.is_active = 0
    db_session.commit()
    db_session.refresh(share)
    assert share.is_active == 0


# ── FormResponse CRUD ──


def test_create_response_answers_json(db_session: Session):
    """创建回复，验证 answers JSON 字段存取正确。"""
    form = Form(name="f6", title="T6", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.flush()

    answers = {
        "f_abc123": "张三",
        "f_def456": "5",
        "f_ghi789": "2026-08-20",
        "f_jkl012": ["选项A", "选项C"],
        "f_mno345": 8.5,
    }
    resp = FormResponse(
        form_id=form.id,
        answers=answers,
        respondent_ip="192.168.1.100",
        respondent_ua="Mozilla/5.0",
    )
    db_session.add(resp)
    db_session.commit()
    db_session.refresh(resp)

    assert resp.id is not None
    assert resp.answers["f_abc123"] == "张三"
    assert resp.answers["f_jkl012"] == ["选项A", "选项C"]
    assert resp.answers["f_mno345"] == 8.5
    assert resp.status == "submitted"


def test_list_responses_by_form(db_session: Session):
    """按表单 ID 查询回复列表。"""
    form = Form(name="f7", title="T7", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.flush()

    for i in range(3):
        db_session.add(FormResponse(
            form_id=form.id,
            answers={"f1": f"answer_{i}"},
        ))
    db_session.commit()

    responses = db_session.query(FormResponse).filter(FormResponse.form_id == form.id).all()
    assert len(responses) == 3


# ── FormFile CRUD ──


def test_create_file_record(db_session: Session):
    """创建文件记录，验证字段落库。"""
    form = Form(name="f8", title="T8", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.flush()

    resp = FormResponse(form_id=form.id, answers={"f1": "有附件"})
    db_session.add(resp)
    db_session.flush()

    file_rec = FormFile(
        response_id=resp.id,
        form_id=form.id,
        field_id="f_upload",
        original_name="report.pdf",
        stored_path="/uploads/abc123_report.pdf",
        mime_type="application/pdf",
        size_bytes=102400,
    )
    db_session.add(file_rec)
    db_session.commit()
    db_session.refresh(file_rec)

    assert file_rec.id is not None
    assert file_rec.mime_type == "application/pdf"
    assert file_rec.size_bytes == 102400


# ── 表结构验证 ──


def test_four_tables_exist(db_session: Session):
    """验证四张新表都已建好。"""
    engine = db_session.get_bind()
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert "forms" in tables
    assert "form_shares" in tables
    assert "form_responses" in tables
    assert "form_files" in tables
