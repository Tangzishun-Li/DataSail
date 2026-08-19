"""表单模板 API 测试（Run65-P4-1）。

覆盖：模板列表（系统种子）+ 自定义模板 CRUD + 从模板创建表单。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

# ── Fixtures ─────────────────────────────────────────────────────────────────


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
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ── Tests ────────────────────────────────────────────────────────────────────


class TestFormTemplates:
    """表单模板 API 测试集。"""

    def test_list_templates_seeds_system(self, client):
        """GET /api/forms/templates 自动种子 6 个系统模板。"""
        token = _login(client)
        r = client.get("/api/forms/templates", headers=_auth(token))
        assert r.status_code == 200
        items = r.json()
        assert len(items) == 6
        assert all(t["category"] == "system" for t in items)
        assert all(t["is_system"] for t in items)
        names = {t["name"] for t in items}
        assert "客户满意度调查" in names
        assert "信息采集表" in names

    def test_list_templates_filter_system(self, client):
        """GET /api/forms/templates?category=system 仅返回系统模板。"""
        token = _login(client)
        r = client.get("/api/forms/templates?category=system", headers=_auth(token))
        assert r.status_code == 200
        items = r.json()
        assert all(t["category"] == "system" for t in items)

    def test_list_templates_filter_custom_empty(self, client):
        """GET /api/forms/templates?category=custom 无自定义模板时返回空。"""
        token = _login(client)
        r = client.get("/api/forms/templates?category=custom", headers=_auth(token))
        assert r.status_code == 200
        assert r.json() == []

    def test_create_custom_template(self, client):
        """POST /api/forms/templates 创建自定义模板。"""
        token = _login(client)
        body = {
            "name": "我的测试模板",
            "description": "测试用",
            "icon": "🧪",
            "definition": {
                "fields": [
                    {"id": "q1", "type": "text", "label": "问题1"},
                ],
                "layout": {},
            },
        }
        r = client.post("/api/forms/templates", json=body, headers=_auth(token))
        assert r.status_code == 201
        data = r.json()
        assert data["name"] == "我的测试模板"
        assert data["category"] == "custom"
        assert data["field_count"] == 1
        assert not data["is_system"]

    def test_create_custom_template_requires_fields(self, client):
        """POST /api/forms/templates 空 fields 应返回 422。"""
        token = _login(client)
        body = {
            "name": "空模板",
            "definition": {"fields": [], "layout": {}},
        }
        r = client.post("/api/forms/templates", json=body, headers=_auth(token))
        assert r.status_code == 422

    def test_list_includes_custom(self, client):
        """创建自定义模板后列表中出现。"""
        token = _login(client)
        body = {
            "name": "自定义A",
            "definition": {"fields": [{"id": "f1", "type": "text", "label": "F1"}], "layout": {}},
        }
        client.post("/api/forms/templates", json=body, headers=_auth(token))
        r = client.get("/api/forms/templates?category=custom", headers=_auth(token))
        assert len(r.json()) == 1
        assert r.json()[0]["name"] == "自定义A"

    def test_apply_system_template(self, client):
        """POST /api/forms/templates/{id}/apply 从系统模板创建表单。"""
        token = _login(client)
        # 先获取模板列表拿到 id
        r = client.get("/api/forms/templates", headers=_auth(token))
        tmpl_id = r.json()[0]["id"]
        # 应用
        r = client.post(
            f"/api/forms/templates/{tmpl_id}/apply",
            json={"name": "my-form", "title": "我的表单"},
            headers=_auth(token),
        )
        assert r.status_code == 201
        data = r.json()
        assert data["name"] == "my-form"
        assert data["title"] == "我的表单"
        assert data["status"] == "draft"
        assert "id" in data

    def test_apply_template_default_name(self, client):
        """POST /api/forms/templates/{id}/apply 不传 name/title 时用模板名。"""
        token = _login(client)
        r = client.get("/api/forms/templates", headers=_auth(token))
        tmpl = r.json()[0]
        r = client.post(
            f"/api/forms/templates/{tmpl['id']}/apply",
            json={},
            headers=_auth(token),
        )
        assert r.status_code == 201
        assert r.json()["name"] == tmpl["name"]

    def test_apply_template_name_collision(self, client):
        """POST /api/forms/templates/{id}/apply name 冲突时自动加后缀。"""
        token = _login(client)
        r = client.get("/api/forms/templates", headers=_auth(token))
        tmpl = r.json()[0]
        name = tmpl["name"]
        # 第一次创建
        client.post(
            f"/api/forms/templates/{tmpl['id']}/apply",
            json={"name": name},
            headers=_auth(token),
        )
        # 第二次同名，应自动加 _2
        r = client.post(
            f"/api/forms/templates/{tmpl['id']}/apply",
            json={"name": name},
            headers=_auth(token),
        )
        assert r.status_code == 201
        assert r.json()["name"] == f"{name}_2"

    def test_apply_nonexistent_template(self, client):
        """POST /api/forms/templates/99999/apply 返回 404。"""
        token = _login(client)
        r = client.post(
            "/api/forms/templates/99999/apply",
            json={},
            headers=_auth(token),
        )
        assert r.status_code == 404

    def test_seed_idempotent(self, client):
        """多次调用 list_templates 不会重复种子。"""
        token = _login(client)
        client.get("/api/forms/templates", headers=_auth(token))
        client.get("/api/forms/templates", headers=_auth(token))
        r = client.get("/api/forms/templates?category=system", headers=_auth(token))
        assert len(r.json()) == 6

    def test_apply_creates_valid_form(self, client):
        """从模板创建的表单可通过 GET /api/forms/{id} 查到且有完整 definition。"""
        token = _login(client)
        r = client.get("/api/forms/templates", headers=_auth(token))
        tmpl = r.json()[0]
        r = client.post(
            f"/api/forms/templates/{tmpl['id']}/apply",
            json={"name": "verify-form", "title": "验证表单"},
            headers=_auth(token),
        )
        form_id = r.json()["id"]
        r = client.get(f"/api/forms/{form_id}", headers=_auth(token))
        assert r.status_code == 200
        assert len(r.json()["definition"]["fields"]) == tmpl["field_count"]
