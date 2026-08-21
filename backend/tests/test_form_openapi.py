"""表单 OpenAPI 文档测试（P7-1）。

覆盖：
- GET /api/forms/{id}/openapi.json 返回合法 OpenAPI 3.0 JSON
- 文档包含 6 个端点（公开 2 + 管理 3 + 开放数据 1）
- FormAnswers schema 动态包含 form.definition.fields 的字段类型
- 关闭 openapi_enabled 后返回 404
- 未发布表单（draft）仍可生成文档（帮助开发者调试）
- 未登录返回 401；表单不存在返回 404
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture()
def db_session(client):
    """与 client 同一个元数据库的直连 session（参照 test_form_analytics）。"""
    from app import db as db_module

    with db_module.SessionLocal() as session:
        yield session


def _login(client, username="admin", password="admin123") -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_form(client, token: str, name="openapi_form") -> int:
    """创建带多类型字段的测试表单，返回 id。"""
    r = client.post(
        "/api/forms",
        json={
            "name": name,
            "title": "OpenAPI 测试表单",
            "description": "P7-1 测试",
            "definition": {
                "fields": [
                    {"id": "f_name", "type": "text", "label": "姓名"},
                    {"id": "f_age", "type": "number", "label": "年龄",
                     "config": {"min": 0, "max": 120}},
                    {"id": "f_gender", "type": "select", "label": "性别",
                     "config": {"options": [{"label": "男", "value": "M"},
                                            {"label": "女", "value": "F"}]}},
                    {"id": "f_email", "type": "email", "label": "邮箱"},
                    {"id": "f_birthday", "type": "date", "label": "生日"},
                    {"id": "f_tags", "type": "multiselect", "label": "标签",
                     "config": {"options": [{"label": "A", "value": "a"}]}},
                    {"id": "f_addr", "type": "address", "label": "地址"},
                    {"id": "f_req", "type": "text", "label": "必填项",
                     "required": True},
                ],
                "layout": {},
            },
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── Tests ────────────────────────────────────────────────────────────────────


class TestFormOpenApiDoc:
    def test_openapi_returns_valid_json(self, client: TestClient):
        """GET /api/forms/{id}/openapi.json → 200 + 合法 OpenAPI 3.0 结构。"""
        token = _login(client)
        fid = _create_form(client, token)
        r = client.get(f"/api/forms/{fid}/openapi.json", headers=_auth(token))
        assert r.status_code == 200, r.text
        doc = r.json()
        assert doc["openapi"] == "3.0.3"
        assert "info" in doc and "paths" in doc and "components" in doc
        assert doc["info"]["title"].startswith("OpenAPI 测试表单")
        assert "FormAnswers" in doc["components"]["schemas"]

    def test_openapi_contains_all_endpoints(self, client: TestClient):
        """文档包含公开 2 + 管理 3 + 开放数据 1 共 6 个端点路径。"""
        token = _login(client)
        fid = _create_form(client, token)
        doc = client.get(
            f"/api/forms/{fid}/openapi.json", headers=_auth(token)
        ).json()
        paths = doc["paths"]
        assert "/form/{token}" in paths
        assert "/form/{token}/responses" in paths
        assert f"/api/forms/{fid}" in paths
        assert f"/api/forms/{fid}/responses" in paths
        assert f"/api/forms/{fid}/publish" in paths
        assert f"/api/open/form/{fid}/data" in paths
        # 公开端点方法
        assert "get" in paths["/form/{token}"]
        assert "post" in paths["/form/{token}/responses"]
        # 管理端点方法
        assert "get" in paths[f"/api/forms/{fid}"]
        assert "put" in paths[f"/api/forms/{fid}"]
        assert "post" in paths[f"/api/forms/{fid}/publish"]
        assert "get" in paths[f"/api/open/form/{fid}/data"]

    def test_openapi_fields_schema_from_definition(self, client: TestClient):
        """FormAnswers schema 动态包含 definition.fields 对应的 JSON Schema 类型。"""
        token = _login(client)
        fid = _create_form(client, token)
        doc = client.get(
            f"/api/forms/{fid}/openapi.json", headers=_auth(token)
        ).json()
        props = doc["components"]["schemas"]["FormAnswers"]["properties"]
        # text → string
        assert props["f_name"]["type"] == "string"
        # number → number + min/max 约束
        assert props["f_age"]["type"] == "number"
        assert props["f_age"]["minimum"] == 0
        assert props["f_age"]["maximum"] == 120
        # select → enum
        assert props["f_gender"]["enum"] == ["M", "F"]
        # email → format
        assert props["f_email"]["format"] == "email"
        # date → format=date
        assert props["f_birthday"]["format"] == "date"
        # multiselect → array of enum
        assert props["f_tags"]["type"] == "array"
        assert props["f_tags"]["items"]["enum"] == ["a"]
        # address → object
        assert props["f_addr"]["type"] == "object"
        # required 字段进入 schema.required
        assert "f_req" in doc["components"]["schemas"]["FormAnswers"]["required"]

    def test_openapi_disabled_returns_404(self, client: TestClient):
        """openapi_enabled 关闭（模型列 False）→ 404。"""
        token = _login(client)
        fid = _create_form(client, token)
        # 通过 settings 关闭（模型列 None 时兜底读 settings）
        r = client.put(
            f"/api/forms/{fid}",
            json={"settings": {"openapi_enabled": False}},
            headers=_auth(token),
        )
        assert r.status_code == 200
        r2 = client.get(f"/api/forms/{fid}/openapi.json", headers=_auth(token))
        assert r2.status_code == 404

    def test_openapi_disabled_via_model_column(self, client: TestClient, db_session):
        """openapi_enabled 模型列显式 False → 404（优先于 settings）。"""
        from app.models.forms import Form

        token = _login(client)
        fid = _create_form(client, token)
        form = db_session.get(Form, fid)
        assert form is not None
        form.openapi_enabled = False
        db_session.commit()
        r = client.get(f"/api/forms/{fid}/openapi.json", headers=_auth(token))
        assert r.status_code == 404

    def test_openapi_draft_form_still_generates(self, client: TestClient):
        """未发布（draft）表单仍可生成文档——帮助开发者调试。"""
        token = _login(client)
        fid = _create_form(client, token)
        r = client.get(f"/api/forms/{fid}/openapi.json", headers=_auth(token))
        assert r.status_code == 200
        doc = r.json()
        # draft 状态在文档 info 描述中有标注
        assert "draft" in doc["info"]["description"]

    def test_openapi_requires_login(self, client: TestClient):
        """未登录 → 401（文档含管理端点，不对外暴露）。"""
        r = client.get("/api/forms/999/openapi.json")
        assert r.status_code == 401

    def test_openapi_form_not_found(self, client: TestClient):
        """表单不存在 → 404。"""
        token = _login(client)
        r = client.get("/api/forms/99999/openapi.json", headers=_auth(token))
        assert r.status_code == 404
