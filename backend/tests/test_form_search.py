"""回复搜索+筛选 API 测试（Run65 P5-2）。

覆盖：全文搜索 q、按状态筛选、时间范围筛选、按字段精确匹配、
分页 limit/offset、组合筛选、meta.total_count 返回、边界情况。
≥8 测试用例。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.db import get_db
from app.models.forms import FormResponse

from fastapi.testclient import TestClient


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _login(client, username="admin", password="admin123") -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_published_form(client, token: str, name: str = "search_form") -> tuple[int, str]:
    """通过 API 创建表单并发布，返回 (form_id, share_token)。"""
    r = client.post(
        "/api/forms",
        json={
            "name": name,
            "title": "搜索测试表单",
            "definition": {
                "fields": [
                    {"id": "color", "type": "text", "label": "颜色"},
                    {"id": "city", "type": "text", "label": "城市"},
                    {"id": "score", "type": "number", "label": "分数"},
                ],
                "layout": {},
            },
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    form_id = r.json()["id"]

    r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    share_token = r.json()["share_token"]

    return form_id, share_token


def _add_response(
    client,
    form_id: int,
    answers: dict,
    share_token: str,
) -> int:
    """通过公开 API 提交回复并返回 id。"""
    r = client.post(
        f"/form/{share_token}/responses",
        json={"answers": answers},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _update_response_status(token: str, response_id: int, new_status: str):
    """通过 ORM 直接更新回复状态（测试辅助）。"""
    from app import db as db_module
    db = db_module.SessionLocal()
    try:
        resp = db.query(FormResponse).filter(FormResponse.id == response_id).first()
        assert resp is not None
        resp.status = new_status
        db.commit()
    finally:
        db.close()


def _update_response_created_at(token: str, response_id: int, dt: datetime):
    """通过 ORM 直接更新回复的 created_at（测试辅助）。"""
    from app import db as db_module
    db = db_module.SessionLocal()
    try:
        resp = db.query(FormResponse).filter(FormResponse.id == response_id).first()
        assert resp is not None
        resp.created_at = dt
        db.commit()
    finally:
        db.close()


# ── 测试用例 ─────────────────────────────────────────────────────────────────

class TestFormSearch:
    """回复搜索+筛选 API 测试。"""

    def test_no_filter_returns_all(self, client: TestClient):
        """无筛选参数时返回所有回复。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "no_filter_form")
        _add_response(client, form_id, {"color": "red", "city": "北京"}, share_token)
        _add_response(client, form_id, {"color": "blue", "city": "上海"}, share_token)

        r = client.get(f"/api/forms/{form_id}/responses", headers=_auth(token))
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2
        assert "meta" in data
        assert data["meta"]["total_count"] == 2

    def test_fulltext_search_q(self, client: TestClient):
        """全文搜索 q 参数能匹配 answers JSON 中的值。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "q_search_form")
        _add_response(client, form_id, {"color": "red", "city": "北京"}, share_token)
        _add_response(client, form_id, {"color": "blue", "city": "上海"}, share_token)
        _add_response(client, form_id, {"color": "green", "city": "广州"}, share_token)

        r = client.get(f"/api/forms/{form_id}/responses?q=北京", headers=_auth(token))
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 1
        assert data["items"][0]["answers"]["city"] == "北京"

    def test_fulltext_search_q_partial(self, client: TestClient):
        """全文搜索支持部分匹配。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "q_partial_form")
        _add_response(client, form_id, {"city": "北京市"}, share_token)
        _add_response(client, form_id, {"city": "上海市"}, share_token)
        _add_response(client, form_id, {"city": "广州市"}, share_token)

        r = client.get(f"/api/forms/{form_id}/responses?q=京", headers=_auth(token))
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_status_filter(self, client: TestClient):
        """按状态筛选。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "status_form")
        r1 = _add_response(client, form_id, {"color": "red"}, share_token)
        _add_response(client, form_id, {"color": "blue"}, share_token)

        _update_response_status(token, r1, "approved")

        r = client.get(
            f"/api/forms/{form_id}/responses?status=approved",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 1
        assert data["items"][0]["status"] == "approved"

    def test_date_range_filter(self, client: TestClient):
        """时间范围筛选 date_from / date_to。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "date_range_form")

        now = datetime.now(timezone.utc)
        r1 = _add_response(client, form_id, {"city": "old"}, share_token)
        r2 = _add_response(client, form_id, {"city": "new"}, share_token)

        # 设置 r1 为 3 天前
        _update_response_created_at(token, r1, now - timedelta(days=3))
        # 设置 r2 为现在
        _update_response_created_at(token, r2, now)

        # 只选今天
        date_from = (now - timedelta(days=1)).strftime("%Y-%m-%dT00:00:00")
        r = client.get(
            f"/api/forms/{form_id}/responses?date_from={date_from}",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 1
        assert data["items"][0]["answers"]["city"] == "new"

    def test_field_exact_match(self, client: TestClient):
        """按字段精确匹配 field_<field_id> 参数。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "field_match_form")
        _add_response(client, form_id, {"color": "red", "city": "北京"}, share_token)
        _add_response(client, form_id, {"color": "blue", "city": "上海"}, share_token)
        _add_response(client, form_id, {"color": "red", "city": "广州"}, share_token)

        r = client.get(
            f"/api/forms/{form_id}/responses?field_color=red",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 2
        for item in data["items"]:
            assert item["answers"]["color"] == "red"

    def test_limit_offset_pagination(self, client: TestClient):
        """limit/offset 分页。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "limit_offset_form")
        for i in range(5):
            _add_response(client, form_id, {"city": f"city_{i}"}, share_token)

        # 第一页：limit=2, offset=0
        r = client.get(
            f"/api/forms/{form_id}/responses?limit=2&offset=0",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert len(data["items"]) == 2
        assert data["meta"]["total_count"] == 5
        assert data["meta"]["limit"] == 2
        assert data["meta"]["offset"] == 0

        # 第二页：limit=2, offset=2
        r = client.get(
            f"/api/forms/{form_id}/responses?limit=2&offset=2",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert len(data["items"]) == 2

    def test_combined_filters(self, client: TestClient):
        """组合筛选：q + status 同时使用。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "combined_form")
        r1 = _add_response(client, form_id, {"color": "red", "city": "北京"}, share_token)
        _add_response(client, form_id, {"color": "red", "city": "上海"}, share_token)
        _add_response(client, form_id, {"color": "blue", "city": "北京"}, share_token)

        _update_response_status(token, r1, "approved")

        # 搜 q=red + status=approved → 只有 r1
        r = client.get(
            f"/api/forms/{form_id}/responses?q=red&status=approved",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 1

    def test_empty_search_result(self, client: TestClient):
        """搜索无匹配时返回空列表和 total=0。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "empty_search_form")
        _add_response(client, form_id, {"city": "北京"}, share_token)

        r = client.get(
            f"/api/forms/{form_id}/responses?q=不存在的关键词",
            headers=_auth(token),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 0
        assert data["items"] == []
        assert data["meta"]["total_count"] == 0

    def test_meta_backward_compat(self, client: TestClient):
        """meta.total_count 和 total 字段同时返回（向后兼容）。"""
        token = _login(client)
        form_id, share_token = _create_published_form(client, token, "meta_compat_form")
        _add_response(client, form_id, {"city": "A"}, share_token)
        _add_response(client, form_id, {"city": "B"}, share_token)

        r = client.get(f"/api/forms/{form_id}/responses", headers=_auth(token))
        data = r.json()
        assert data["total"] == 2
        assert data["meta"]["total_count"] == 2
