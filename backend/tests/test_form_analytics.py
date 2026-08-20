"""Tests for form analytics API (Run65 Phase 5-1).

Covers: trends, fields, export endpoints.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Form, FormResponse, User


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
    """Direct DB session for inserting test data."""
    from app import db as db_module
    with db_module.SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _create_form(db: Session, name: str, fields: list[dict]) -> Form:
    """Create a form via ORM."""
    form = Form(
        name=name,
        title=f"测试 {name}",
        description="",
        definition={"fields": fields, "layout": {}},
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _add_response(db: Session, form_id: int, answers: dict, created_at: datetime | None = None) -> FormResponse:
    """Add a form response, optionally with a specific created_at."""
    r = FormResponse(form_id=form_id, answers=answers, status="submitted")
    if created_at:
        r.created_at = created_at
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


# ---------------------------------------------------------------------------
# Tests: Trends
# ---------------------------------------------------------------------------

class TestAnalyticsTrends:
    """GET /api/forms/{id}/analytics/trends"""

    def test_empty_form_trends(self, client, auth_token, db_session):
        form = _create_form(db_session, "trend_empty", [
            {"id": "f1", "type": "text", "label": "姓名"},
        ])
        r = client.get(
            f"/api/forms/{form.id}/analytics/trends",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["form_id"] == form.id
        assert data["total"] == 0
        assert data["trends"] == []

    def test_trends_daily_counts(self, client, auth_token, db_session):
        form = _create_form(db_session, "trend_daily", [
            {"id": "f1", "type": "text", "label": "姓名"},
        ])
        now = datetime.now(timezone.utc)
        # 今天 3 条
        for _ in range(3):
            _add_response(db_session, form.id, {"f1": "a"}, now - timedelta(hours=1))
        # 昨天 5 条
        for _ in range(5):
            _add_response(db_session, form.id, {"f1": "b"}, now - timedelta(days=1, hours=1))
        # 2 天前 1 条
        _add_response(db_session, form.id, {"f1": "c"}, now - timedelta(days=2, hours=1))

        r = client.get(
            f"/api/forms/{form.id}/analytics/trends?days=7",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 9
        assert len(data["trends"]) == 3
        # 按日期升序
        counts = {t["date"]: t["count"] for t in data["trends"]}
        assert counts[str((now - timedelta(days=2)).date())] == 1
        assert counts[str((now - timedelta(days=1)).date())] == 5
        assert counts[str(now.date())] == 3

    def test_trends_404_nonexistent(self, client, auth_token):
        r = client.get(
            "/api/forms/99999/analytics/trends",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 404

    def test_trends_range_days_filter(self, client, auth_token, db_session):
        form = _create_form(db_session, "trend_range", [
            {"id": "f1", "type": "text", "label": "姓名"},
        ])
        now = datetime.now(timezone.utc)
        # 5 天前 2 条
        for _ in range(2):
            _add_response(db_session, form.id, {"f1": "old"}, now - timedelta(days=5, hours=1))
        # 今天 1 条
        _add_response(db_session, form.id, {"f1": "new"}, now - timedelta(hours=1))

        # 只看 3 天内
        r = client.get(
            f"/api/forms/{form.id}/analytics/trends?days=3",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 1
        assert len(data["trends"]) == 1


# ---------------------------------------------------------------------------
# Tests: Fields
# ---------------------------------------------------------------------------

class TestAnalyticsFields:
    """GET /api/forms/{id}/analytics/fields"""

    def test_fields_select_distribution(self, client, auth_token, db_session):
        form = _create_form(db_session, "field_select", [
            {"id": "city", "type": "select", "label": "城市", "config": {
                "options": [
                    {"label": "北京", "value": "bj"},
                    {"label": "上海", "value": "sh"},
                ]
            }},
        ])
        for _ in range(4):
            _add_response(db_session, form.id, {"city": "bj"})
        _add_response(db_session, form.id, {"city": "sh"})

        r = client.get(
            f"/api/forms/{form.id}/analytics/fields",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total_responses"] == 5
        f = data["fields"][0]
        assert f["id"] == "city"
        assert f["type"] == "select"
        assert f["answered"] == 5
        assert f["distribution"]["北京"] == 4
        assert f["distribution"]["上海"] == 1

    def test_fields_number_stats(self, client, auth_token, db_session):
        form = _create_form(db_session, "field_number", [
            {"id": "age", "type": "number", "label": "年龄"},
        ])
        for age in [20, 30, 40]:
            _add_response(db_session, form.id, {"age": age})

        r = client.get(
            f"/api/forms/{form.id}/analytics/fields",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        f = r.json()["fields"][0]
        assert f["type"] == "number"
        assert f["stats"]["min"] == 20.0
        assert f["stats"]["max"] == 40.0
        assert f["stats"]["avg"] == 30.0
        assert f["stats"]["median"] == 30.0

    def test_fields_text_top(self, client, auth_token, db_session):
        form = _create_form(db_session, "field_text", [
            {"id": "name", "type": "text", "label": "姓名"},
        ])
        for name in ["张三", "张三", "张三", "李四", "王五"]:
            _add_response(db_session, form.id, {"name": name})

        r = client.get(
            f"/api/forms/{form.id}/analytics/fields",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        f = r.json()["fields"][0]
        assert f["type"] == "text"
        top = f["top"]
        assert len(top) == 3
        assert top[0]["value"] == "张三"
        assert top[0]["count"] == 3


# ---------------------------------------------------------------------------
# Tests: Export
# ---------------------------------------------------------------------------

class TestAnalyticsExport:
    """GET /api/forms/{id}/analytics/export"""

    def test_export_structure(self, client, auth_token, db_session):
        form = _create_form(db_session, "export_struct", [
            {"id": "f1", "type": "text", "label": "姓名"},
            {"id": "f2", "type": "number", "label": "分数"},
        ])
        now = datetime.now(timezone.utc)
        _add_response(db_session, form.id, {"f1": "张三", "f2": 90}, now - timedelta(hours=1))
        _add_response(db_session, form.id, {"f1": "李四", "f2": 85}, now - timedelta(hours=2))

        r = client.get(
            f"/api/forms/{form.id}/analytics/export?days=7",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["form_id"] == form.id
        assert data["form_name"] == "export_struct"
        assert "generated_at" in data
        assert data["summary"]["total_responses"] == 2
        assert len(data["trends"]) >= 1
        assert len(data["fields"]) == 2
        # 确保 fields 包含 label
        assert data["fields"][0]["label"] == "姓名"
        assert data["fields"][1]["label"] == "分数"

    def test_export_404(self, client, auth_token):
        r = client.get(
            "/api/forms/99999/analytics/export",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert r.status_code == 404
