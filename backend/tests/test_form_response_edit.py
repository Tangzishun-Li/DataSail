"""回复编辑/删除端点测试（Run65 P5-3）。

覆盖：PUT /api/forms/{id}/responses/{rid}、DELETE /api/forms/{id}/responses/{rid}、
POST /api/forms/{id}/responses/batch-delete。
使用 TestClient + 内存 SQLite，≥8 个测试用例。
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormResponse
from app.routers.deps import get_current_user


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_response_edit.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def client(db_session: Session):
    """创建 TestClient 并覆盖数据库依赖 + 用户依赖。"""
    def _override_get_db():
        yield db_session

    mock_user = MagicMock()
    mock_user.id = 1
    mock_user.is_admin = False

    def _override_get_current_user():
        return mock_user

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = _override_get_current_user
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _create_form(db: Session) -> Form:
    """创建测试表单（owner_id=1）。"""
    form = Form(
        name="test_form",
        title="测试表单",
        definition={
            "fields": [
                {"id": "name", "type": "text", "label": "姓名", "required": True},
                {"id": "score", "type": "number", "label": "分数", "config": {"min": 0, "max": 100}},
            ],
            "layout": {},
        },
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _create_response(db: Session, form_id: int, answers: dict | None = None, status: str = "submitted") -> FormResponse:
    """创建测试回复。"""
    if answers is None:
        answers = {"name": "张三", "score": 85}
    resp = FormResponse(
        form_id=form_id,
        answers=answers,
        status=status,
    )
    db.add(resp)
    db.commit()
    db.refresh(resp)
    return resp


# ── PUT 编辑回复 ──

def test_edit_response_success(client: TestClient, db_session: Session):
    """编辑 submitted 回复成功。"""
    form = _create_form(db_session)
    resp = _create_response(db_session, form.id)

    result = client.put(
        f"/api/forms/{form.id}/responses/{resp.id}",
        json={"answers": {"name": "李四", "score": 90}},
    )
    assert result.status_code == 200
    data = result.json()
    assert data["id"] == resp.id
    assert data["answers"]["name"] == "李四"
    assert data["answers"]["score"] == 90
    assert data["status"] == "submitted"


def test_edit_response_rejected_status(client: TestClient, db_session: Session):
    """编辑 rejected 回复失败（仅 submitted 可编辑）。"""
    form = _create_form(db_session)
    resp = _create_response(db_session, form.id, status="rejected")

    result = client.put(
        f"/api/forms/{form.id}/responses/{resp.id}",
        json={"answers": {"name": "李四", "score": 90}},
    )
    assert result.status_code == 400
    assert "不允许编辑" in result.json()["detail"]


def test_edit_response_approved_status(client: TestClient, db_session: Session):
    """编辑 approved 回复失败（仅 submitted 可编辑）。"""
    form = _create_form(db_session)
    resp = _create_response(db_session, form.id, status="approved")

    result = client.put(
        f"/api/forms/{form.id}/responses/{resp.id}",
        json={"answers": {"name": "李四", "score": 90}},
    )
    assert result.status_code == 400
    assert "不允许编辑" in result.json()["detail"]


def test_edit_response_not_found(client: TestClient, db_session: Session):
    """编辑不存在的回复返回 404。"""
    form = _create_form(db_session)

    result = client.put(
        f"/api/forms/{form.id}/responses/9999",
        json={"answers": {"name": "李四", "score": 90}},
    )
    assert result.status_code == 404


def test_edit_response_deleted(client: TestClient, db_session: Session):
    """编辑已删除回复返回 404（软删除不可见）。"""
    form = _create_form(db_session)
    resp = _create_response(db_session, form.id)
    # 软删除
    from datetime import datetime, timezone
    resp.deleted_at = datetime.now(timezone.utc)
    db_session.commit()

    result = client.put(
        f"/api/forms/{form.id}/responses/{resp.id}",
        json={"answers": {"name": "李四", "score": 90}},
    )
    assert result.status_code == 404


# ── DELETE 软删除回复 ──

def test_delete_response_success(client: TestClient, db_session: Session):
    """软删除单条回复成功。"""
    form = _create_form(db_session)
    resp = _create_response(db_session, form.id)

    result = client.delete(f"/api/forms/{form.id}/responses/{resp.id}")
    assert result.status_code == 200
    assert result.json()["deleted"] is True

    # 列表中不再返回
    list_resp = client.get(f"/api/forms/{form.id}/responses")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 0


def test_delete_response_not_found(client: TestClient, db_session: Session):
    """删除不存在的回复返回 404。"""
    form = _create_form(db_session)

    result = client.delete(f"/api/forms/{form.id}/responses/9999")
    assert result.status_code == 404


def test_delete_already_deleted(client: TestClient, db_session: Session):
    """删除已删除回复返回 404（幂等）。"""
    form = _create_form(db_session)
    resp = _create_response(db_session, form.id)

    # 第一次删除
    result1 = client.delete(f"/api/forms/{form.id}/responses/{resp.id}")
    assert result1.status_code == 200

    # 第二次删除 → 404
    result2 = client.delete(f"/api/forms/{form.id}/responses/{resp.id}")
    assert result2.status_code == 404


# ── 批量删除 ──

def test_batch_delete_success(client: TestClient, db_session: Session):
    """批量删除多条回复成功。"""
    form = _create_form(db_session)
    r1 = _create_response(db_session, form.id, {"name": "A", "score": 80})
    r2 = _create_response(db_session, form.id, {"name": "B", "score": 90})
    r3 = _create_response(db_session, form.id, {"name": "C", "score": 70})

    result = client.post(
        f"/api/forms/{form.id}/responses/batch-delete",
        json={"response_ids": [r1.id, r2.id]},
    )
    assert result.status_code == 200
    data = result.json()
    assert data["deleted_count"] == 2
    assert data["failed_ids"] == []

    # 列表只剩 1 条
    list_resp = client.get(f"/api/forms/{form.id}/responses")
    assert list_resp.json()["total"] == 1
    assert list_resp.json()["items"][0]["id"] == r3.id


def test_batch_delete_partial(client: TestClient, db_session: Session):
    """批量删除：部分 ID 不存在，返回 failed_ids。"""
    form = _create_form(db_session)
    r1 = _create_response(db_session, form.id)

    result = client.post(
        f"/api/forms/{form.id}/responses/batch-delete",
        json={"response_ids": [r1.id, 9999]},
    )
    assert result.status_code == 200
    data = result.json()
    assert data["deleted_count"] == 1
    assert 9999 in data["failed_ids"]


def test_batch_delete_empty_ids(client: TestClient, db_session: Session):
    """批量删除：空列表返回 422。"""
    form = _create_form(db_session)

    result = client.post(
        f"/api/forms/{form.id}/responses/batch-delete",
        json={"response_ids": []},
    )
    assert result.status_code == 422


# ── 列表排除已删除 ──

def test_list_excludes_deleted(client: TestClient, db_session: Session):
    """列表接口排除已删除回复。"""
    form = _create_form(db_session)
    r1 = _create_response(db_session, form.id, {"name": "A", "score": 80})
    r2 = _create_response(db_session, form.id, {"name": "B", "score": 90})

    # 删除 r1
    client.delete(f"/api/forms/{form.id}/responses/{r1.id}")

    # 列表只返回 r2
    result = client.get(f"/api/forms/{form.id}/responses")
    assert result.status_code == 200
    data = result.json()
    assert data["total"] == 1
    assert data["items"][0]["id"] == r2.id


def test_response_count_excludes_deleted(client: TestClient, db_session: Session):
    """GET /api/forms/{id} 的 response_count 排除已删除。"""
    form = _create_form(db_session)
    _create_response(db_session, form.id)
    r2 = _create_response(db_session, form.id)

    # 删除 r2
    client.delete(f"/api/forms/{form.id}/responses/{r2.id}")

    # 表单详情 response_count 应为 1
    result = client.get(f"/api/forms/{form.id}")
    assert result.status_code == 200
    assert result.json()["response_count"] == 1
