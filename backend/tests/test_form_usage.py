"""表单使用统计 API 测试（Run65-P11-3）。

覆盖：空表单全零、完成率口径（error 不算成功）、avg_duration 中位数
（奇偶样本各一）、样本 <2 → null、14 天趋势恰好 14 项含补零、
by_status 全量分组、已删除回复不计入、他人表单 404。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Form, FormResponse, User


# ---------------------------------------------------------------------------
# Fixtures（同 test_form_analytics 惯例）
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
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

def _create_form(db: Session, name: str) -> Form:
    """Create a form via ORM."""
    form = Form(
        name=name,
        title=f"测试 {name}",
        description="",
        definition={"fields": [{"id": "f1", "type": "text", "label": "姓名"}], "layout": {}},
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _add_response(
    db: Session,
    form_id: int,
    *,
    ip: str = "",
    status: str = "submitted",
    created_at: datetime | None = None,
    deleted_at: datetime | None = None,
) -> FormResponse:
    r = FormResponse(
        form_id=form_id,
        answers={"f1": "v"},
        status=status,
        respondent_ip=ip,
        deleted_at=deleted_at,
    )
    if created_at:
        r.created_at = created_at
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def _get_usage(client, token: str, form_id: int):
    return client.get(
        f"/api/forms/{form_id}/usage",
        headers={"Authorization": f"Bearer {token}"},
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestFormUsage:
    """GET /api/forms/{id}/usage。"""

    def test_empty_form_all_zero(self, client, auth_token, db_session):
        """空表单：全零 + 趋势仍恰好 14 项全 0 + avg_duration null。"""
        form = _create_form(db_session, "usage_empty")
        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["form_id"] == form.id
        assert data["total_responses"] == 0
        assert data["completed_count"] == 0
        assert data["completion_rate"] == 0.0
        assert data["avg_duration_seconds"] is None
        assert len(data["daily_trend"]) == 14
        assert all(item["count"] == 0 for item in data["daily_trend"])
        assert data["by_status"] == {}

    def test_completion_rate_excludes_error(self, client, auth_token, db_session):
        """完成率 = status != 'error' 占比；分母含 error；processed 也算成功。"""
        form = _create_form(db_session, "usage_rate")
        now = datetime.now(timezone.utc)
        _add_response(db_session, form.id, ip="1.1.1.1", created_at=now)
        _add_response(db_session, form.id, ip="1.1.1.1", status="processed",
                      created_at=now + timedelta(minutes=5))
        _add_response(db_session, form.id, ip="2.2.2.2", status="error",
                      created_at=now)

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        data = r.json()
        # 分母 = 使用量 3（error 也计入使用量）
        assert data["total_responses"] == 3
        # 成功口径 = 非 error（submitted + processed）→ 2/3 ≈ 0.67
        assert data["completed_count"] == 2
        assert data["completion_rate"] == round(2 / 3, 2)

    def test_avg_duration_median_odd_sample(self, client, auth_token, db_session):
        """奇数样本：同 IP 相邻提交差值的中位数（3 个 gap 取中间值）。"""
        form = _create_form(db_session, "usage_odd")
        base = datetime.now(timezone.utc) - timedelta(hours=1)
        # 同一 IP 的 4 条提交 → 3 个相邻差值：60s / 120s / 300s，中位数 120s
        for offset in (0, 60, 180, 480):
            _add_response(db_session, form.id, ip="9.9.9.9",
                          created_at=base + timedelta(seconds=offset))

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        data = r.json()
        assert data["total_responses"] == 4
        assert data["avg_duration_seconds"] == 120.0

    def test_avg_duration_median_even_sample(self, client, auth_token, db_session):
        """偶数样本：中位数取两值平均。"""
        form = _create_form(db_session, "usage_even")
        base = datetime.now(timezone.utc) - timedelta(hours=1)
        # 3 条同 IP 提交 → 2 个 gap：10s / 30s → 中位数 20s
        for offset in (0, 10, 40):
            _add_response(db_session, form.id, ip="8.8.8.8",
                          created_at=base + timedelta(seconds=offset))

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        data = r.json()
        assert data["avg_duration_seconds"] == 20.0

    def test_avg_duration_single_sample_null(self, client, auth_token, db_session):
        """样本 <2（单条提交无 gap）→ avg_duration 为 null，不硬造数字。"""
        form = _create_form(db_session, "usage_single")
        _add_response(db_session, form.id, ip="7.7.7.7",
                      created_at=datetime.now(timezone.utc))

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        assert r.json()["avg_duration_seconds"] is None

    def test_daily_trend_14_items_with_zero_fill(self, client, auth_token, db_session):
        """近 14 天趋势：恰好 14 项、升序、缺数日补 0、今天有数。"""
        form = _create_form(db_session, "usage_trend")
        now = datetime.now(timezone.utc)
        # 昨天 2 条 + 今天 1 条 + 15 天前 1 条（窗口外，不应出现）
        _add_response(db_session, form.id, created_at=now - timedelta(days=1))
        _add_response(db_session, form.id, created_at=now - timedelta(days=1))
        _add_response(db_session, form.id, created_at=now - timedelta(hours=2))
        _add_response(db_session, form.id, created_at=now - timedelta(days=15))

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        data = r.json()
        trend = data["daily_trend"]
        assert len(trend) == 14
        dates = [item["date"] for item in trend]
        assert dates == sorted(dates)
        # 首项 = 13 天前，末项 = 今天
        assert dates[-1] == str(now.date())
        assert dates[0] == str((now - timedelta(days=13)).date())
        counts = {item["date"]: item["count"] for item in trend}
        assert counts[str(now.date())] == 1
        assert counts[str((now - timedelta(days=1)).date())] == 2
        # 中间的缺数日补 0
        assert counts[str((now - timedelta(days=7)).date())] == 0
        # 窗口外（15 天前）不进趋势，但计入总量
        assert sum(counts.values()) == 3
        assert data["total_responses"] == 4

    def test_by_status_grouping_full(self, client, auth_token, db_session):
        """by_status 按 group by 全量返回，前端不必猜状态词表。"""
        form = _create_form(db_session, "usage_status")
        now = datetime.now(timezone.utc)
        _add_response(db_session, form.id, status="submitted", created_at=now)
        _add_response(db_session, form.id, status="submitted",
                      created_at=now + timedelta(minutes=1))
        _add_response(db_session, form.id, status="processed",
                      created_at=now + timedelta(minutes=2))
        _add_response(db_session, form.id, status="error",
                      created_at=now + timedelta(minutes=3))

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        data = r.json()
        assert data["by_status"] == {"submitted": 2, "processed": 1, "error": 1}
        assert data["total_responses"] == 4

    def test_deleted_responses_not_counted(self, client, auth_token, db_session):
        """deleted_at 非空的回复不计入使用量/完成率/by_status/趋势。"""
        form = _create_form(db_session, "usage_deleted")
        now = datetime.now(timezone.utc)
        _add_response(db_session, form.id, created_at=now)
        _add_response(db_session, form.id, created_at=now,
                      deleted_at=now + timedelta(hours=1))
        _add_response(db_session, form.id, created_at=now,
                      deleted_at=now + timedelta(hours=1), status="error")

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        data = r.json()
        assert data["total_responses"] == 1
        assert data["completed_count"] == 1
        assert data["completion_rate"] == 1.0
        assert data["by_status"] == {"submitted": 1}
        assert sum(item["count"] for item in data["daily_trend"]) == 1

    def test_archived_counted_in_usage(self, client, auth_token, db_session):
        """archived 也计入使用量（编排者裁定口径）。"""
        form = _create_form(db_session, "usage_archived")
        now = datetime.now(timezone.utc)
        row = _add_response(db_session, form.id, created_at=now)
        row.archived_at = now + timedelta(minutes=1)
        db_session.commit()

        r = _get_usage(client, auth_token, form.id)
        assert r.status_code == 200
        assert r.json()["total_responses"] == 1

    def test_other_users_form_404(self, client, auth_token, db_session):
        """非 owner 访问他人表单 → 404（get_owned_or_404 惯例）。"""
        form = _create_form(db_session, "usage_owner")
        other = User(username="someone", password_hash="x", is_admin=False)
        db_session.add(other)
        db_session.commit()

        from app.main import app as _app
        from app.routers.deps import get_current_user

        _app.dependency_overrides[get_current_user] = lambda: other
        try:
            r = _get_usage(client, auth_token, form.id)
            assert r.status_code == 404
            r2 = _get_usage(client, auth_token, 99999)
            assert r2.status_code == 404
        finally:
            _app.dependency_overrides.pop(get_current_user, None)
