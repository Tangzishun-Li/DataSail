"""Tests for GET /api/forms/{id}/responses/stats (Run65-P2-5).

Covers: select/radio, number, rating, text, multiselect field types.
"""
from __future__ import annotations

import hashlib
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Form, FormResponse, FormShare, User


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
    import sqlite3
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module
    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app
    return TestClient(app)


@pytest.fixture()
def auth_token(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture()
def db_session(client, tmp_path):
    """Direct DB session for inserting test data. Depends on client to init DB."""
    from app import db as db_module
    with db_module.SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _create_form_with_fields(client, token, db: Session, fields: list[dict], name: str = "test_stats") -> Form:
    """Create a form with specific field definitions via ORM (preserves config)."""
    form = Form(
        name=name,
        title=f"测试 {name}",
        description="",
        definition={"fields": fields, "layout": {"columns": 1, "submit_text": "提交"}},
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _add_response(db: Session, form_id: int, answers: dict) -> FormResponse:
    """Add a form response directly to DB."""
    r = FormResponse(form_id=form_id, answers=answers, status="submitted")
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestResponseStats:
    """GET /api/forms/{id}/responses/stats"""

    def test_empty_form(self, client, auth_token, db_session):
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "text", "label": "姓名"},
        ], name="empty_stats")

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 0
        assert len(data["fields"]) == 1
        assert data["fields"][0]["id"] == "f1"
        assert data["fields"][0]["stats"]["answered"] == 0

    def test_select_distribution(self, client, auth_token, db_session):
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "select", "label": "城市", "config": {
                "options": [
                    {"label": "北京", "value": "bj"},
                    {"label": "上海", "value": "sh"},
                    {"label": "广州", "value": "gz"},
                ]
            }},
        ], name="select_stats")

        for _ in range(5):
            _add_response(db_session, form.id, {"f1": "bj"})
        for _ in range(3):
            _add_response(db_session, form.id, {"f1": "sh"})
        _add_response(db_session, form.id, {"f1": "gz"})

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 9
        f = data["fields"][0]
        assert f["type"] == "select"
        assert f["stats"]["answered"] == 9
        assert f["stats"]["distribution"]["北京"] == 5
        assert f["stats"]["distribution"]["上海"] == 3
        assert f["stats"]["distribution"]["广州"] == 1

    def test_number_stats(self, client, auth_token, db_session):
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "number", "label": "年龄", "config": {"min": 0, "max": 100}},
        ], name="number_stats")

        for age in [20, 30, 40, 50, 60]:
            _add_response(db_session, form.id, {"f1": age})

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        f = r.json()["fields"][0]
        assert f["type"] == "number"
        assert f["stats"]["min"] == 20.0
        assert f["stats"]["max"] == 60.0
        assert f["stats"]["avg"] == 40.0
        assert f["stats"]["median"] == 40.0
        assert len(f["stats"]["distribution"]) == 5
        assert f["stats"]["answered"] == 5

    def test_rating_distribution(self, client, auth_token, db_session):
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "rating", "label": "满意度", "config": {"min": 1, "max": 5}},
        ], name="rating_stats")

        for score in [5, 5, 4, 4, 3, 2, 1]:
            _add_response(db_session, form.id, {"f1": score})

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        f = r.json()["fields"][0]
        assert f["stats"]["distribution"]["5"] == 2
        assert f["stats"]["distribution"]["4"] == 2
        assert f["stats"]["distribution"]["3"] == 1
        assert f["stats"]["distribution"]["2"] == 1
        assert f["stats"]["distribution"]["1"] == 1
        assert f["stats"]["avg"] == round(24 / 7, 2)

    def test_text_top_values(self, client, auth_token, db_session):
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "text", "label": "姓名"},
        ], name="text_stats")

        for name in ["张三", "张三", "张三", "李四", "李四", "王五"]:
            _add_response(db_session, form.id, {"f1": name})

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        f = r.json()["fields"][0]
        top = f["stats"]["top"]
        assert len(top) == 3
        assert top[0]["value"] == "张三"
        assert top[0]["count"] == 3

    def test_multiselect_distribution(self, client, auth_token, db_session):
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "multiselect", "label": "兴趣", "config": {
                "options": [
                    {"label": "读书", "value": "read"},
                    {"label": "运动", "value": "sport"},
                    {"label": "音乐", "value": "music"},
                ]
            }},
        ], name="multiselect_stats")

        _add_response(db_session, form.id, {"f1": ["read", "sport"]})
        _add_response(db_session, form.id, {"f1": ["read", "music"]})
        _add_response(db_session, form.id, {"f1": ["music"]})

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        f = r.json()["fields"][0]
        assert f["stats"]["distribution"]["读书"] == 2
        assert f["stats"]["distribution"]["运动"] == 1
        assert f["stats"]["distribution"]["音乐"] == 2

    def test_404_for_nonexistent_form(self, client, auth_token):
        r = client.get("/api/forms/99999/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 404

    def test_mixed_field_types(self, client, auth_token, db_session):
        """A form with multiple field types returns stats for each."""
        form = _create_form_with_fields(client, auth_token, db_session, [
            {"id": "f1", "type": "select", "label": "类别", "config": {
                "options": [{"label": "A", "value": "a"}, {"label": "B", "value": "b"}]
            }},
            {"id": "f2", "type": "number", "label": "分数"},
            {"id": "f3", "type": "rating", "label": "评价"},
            {"id": "f4", "type": "text", "label": "备注"},
        ], name="mixed_stats")

        _add_response(db_session, form.id, {"f1": "a", "f2": 85, "f3": 5, "f4": "很好"})
        _add_response(db_session, form.id, {"f1": "b", "f2": 90, "f3": 4, "f4": "很好"})
        _add_response(db_session, form.id, {"f1": "a", "f2": 75, "f3": 5, "f4": "一般"})

        r = client.get(f"/api/forms/{form.id}/responses/stats",
                       headers={"Authorization": f"Bearer {auth_token}"})
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 3
        assert len(data["fields"]) == 4
        types = {f["type"] for f in data["fields"]}
        assert types == {"select", "number", "rating", "text"}
