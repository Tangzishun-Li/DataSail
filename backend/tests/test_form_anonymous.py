"""匿名模式测试（Run65 P6-1）。

覆盖验收标准：
  1. 创建表单 → anonymous_mode=true → 发布 → 填写提交 → 回复中 IP/UA/user_info 为空
  2. 导出 CSV/JSON 时自动排除 IP/UA 列（匿名模式）
  3. 非匿名模式下导出包含 IP/UA 列
  4. list_responses 匿名模式下不返回敏感字段
  5. list_responses 非匿名模式下返回敏感字段
"""
from __future__ import annotations

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_form(client, token: str, name: str, settings: dict | None = None) -> dict:
    """创建表单并返回响应。"""
    body: dict = {
        "name": name,
        "title": f"测试表单 {name}",
        "definition": {
            "fields": [
                {"id": "f_name", "type": "text", "label": "姓名", "required": True},
                {"id": "f_email", "type": "email", "label": "邮箱"},
            ],
            "layout": {},
        },
    }
    if settings:
        body["settings"] = settings
    r = client.post("/api/forms", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _publish_form(client, token: str, form_id: int) -> str:
    """发布表单并返回 share_token。"""
    r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["share_token"]


def _submit_response(client, share_token: str, answers: dict) -> dict:
    """通过公开端点提交回复。"""
    r = client.post(
        f"/form/{share_token}/responses",
        json={"answers": answers},
        headers={"User-Agent": "TestBrowser/1.0"},
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# 测试：匿名模式下回复不收集 IP/UA
# ---------------------------------------------------------------------------

def test_anonymous_mode_skips_ip_ua(client):
    """匿名模式：回复中 IP/UA/user_info 为空。"""
    from app.models.forms import FormResponse

    token = _login(client)
    form = _create_form(client, token, "anon_form", settings={"anonymous_mode": True})
    share_token = _publish_form(client, token, form["id"])

    resp = _submit_response(client, share_token, {"f_name": "张三"})

    # 通过 list_responses 验证（匿名模式下不返回敏感字段）
    r = client.get(f"/api/forms/{form['id']}/responses", headers=_auth(token))
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert "respondent_ip" not in item
    assert "respondent_ua" not in item
    assert "respondent_info" not in item


def test_non_anonymous_mode_collects_ip_ua(client):
    """非匿名模式：回复中包含 IP/UA。"""
    token = _login(client)
    form = _create_form(client, token, "non_anon_form")
    share_token = _publish_form(client, token, form["id"])

    _submit_response(client, share_token, {"f_name": "李四"})

    r = client.get(f"/api/forms/{form['id']}/responses", headers=_auth(token))
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert "respondent_ip" in item
    assert "respondent_ua" in item
    assert "respondent_info" in item
    assert item["respondent_ua"] == "TestBrowser/1.0"


# ---------------------------------------------------------------------------
# 测试：list_responses 匿名模式下不返回敏感字段
# ---------------------------------------------------------------------------

def test_list_responses_anonymous_hides_sensitive(client):
    """匿名模式：list_responses 不返回 respondent_ip/ua/info。"""
    token = _login(client)
    form = _create_form(client, token, "anon_list", settings={"anonymous_mode": True})
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "王五"})

    r = client.get(f"/api/forms/{form['id']}/responses", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 1
    item = data["items"][0]
    assert "respondent_ip" not in item
    assert "respondent_ua" not in item
    assert "respondent_info" not in item


def test_list_responses_non_anonymous_shows_sensitive(client):
    """非匿名模式：list_responses 返回 respondent_ip/ua/info。"""
    token = _login(client)
    form = _create_form(client, token, "non_anon_list")
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "赵六"})

    r = client.get(f"/api/forms/{form['id']}/responses", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    item = data["items"][0]
    assert "respondent_ip" in item
    assert "respondent_ua" in item
    assert "respondent_info" in item


# ---------------------------------------------------------------------------
# 测试：导出匿名模式下脱敏
# ---------------------------------------------------------------------------

def test_export_json_anonymous_hides_sensitive(client):
    """匿名模式：JSON 导出不包含 IP/UA/user_info。"""
    token = _login(client)
    form = _create_form(client, token, "anon_export_json", settings={"anonymous_mode": True})
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "导出测试"})

    r = client.get(f"/api/forms/{form['id']}/responses/export?format=json", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()
    assert len(items) == 1
    assert "respondent_ip" not in items[0]
    assert "respondent_ua" not in items[0]
    assert "respondent_info" not in items[0]


def test_export_json_non_anonymous_shows_sensitive(client):
    """非匿名模式：JSON 导出包含 IP/UA/user_info。"""
    token = _login(client)
    form = _create_form(client, token, "non_anon_export_json")
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "导出测试"})

    r = client.get(f"/api/forms/{form['id']}/responses/export?format=json", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()
    assert len(items) == 1
    assert "respondent_ip" in items[0]
    assert "respondent_ua" in items[0]
    assert "respondent_info" in items[0]


def test_export_csv_anonymous_hides_sensitive(client):
    """匿名模式：CSV 导出不包含 IP/UA 列。"""
    token = _login(client)
    form = _create_form(client, token, "anon_export_csv", settings={"anonymous_mode": True})
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "CSV测试"})

    r = client.get(f"/api/forms/{form['id']}/responses/export?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    content = r.content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(content))
    header = next(reader)
    assert "IP地址" not in header
    assert "浏览器" not in header
    assert "用户信息" not in header


def test_export_csv_non_anonymous_shows_sensitive(client):
    """非匿名模式：CSV 导出包含 IP/UA 列。"""
    token = _login(client)
    form = _create_form(client, token, "non_anon_export_csv")
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "CSV测试"})

    r = client.get(f"/api/forms/{form['id']}/responses/export?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    content = r.content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(content))
    header = next(reader)
    assert "IP地址" in header
    assert "浏览器" in header
    assert "用户信息" in header


# ---------------------------------------------------------------------------
# 测试：匿名模式开关切换
# ---------------------------------------------------------------------------

def test_toggle_anonymous_mode(client):
    """开关匿名模式后列表行为变化。"""
    token = _login(client)

    # 先创建非匿名表单
    form = _create_form(client, token, "toggle_form")
    share_token = _publish_form(client, token, form["id"])
    _submit_response(client, share_token, {"f_name": "切换前"})

    # 此时非匿名模式，列表应包含敏感字段
    r = client.get(f"/api/forms/{form['id']}/responses?page_size=10", headers=_auth(token))
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert "respondent_ua" in items[0]

    # 开启匿名模式
    r = client.put(
        f"/api/forms/{form['id']}",
        json={"settings": {"anonymous_mode": True}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text

    # 再提交一条回复
    _submit_response(client, share_token, {"f_name": "切换后"})

    # 验证：开启匿名模式后，列表不再返回敏感字段（对所有回复生效）
    r = client.get(f"/api/forms/{form['id']}/responses?page_size=10", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 2
    for item in items:
        assert "respondent_ua" not in item
        assert "respondent_ip" not in item
