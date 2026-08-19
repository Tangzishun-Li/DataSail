"""表单 CRUD API 测试（Run65-P1-2）。

覆盖：表单 CRUD + 状态流转 + 分享管理 + 回复查询 + 导出 + 绑定流程 + 校验错误。
≥8 测试用例，全绿通过。
"""
from __future__ import annotations

import sqlite3

import pytest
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


def _make_form_body(name="test_form", title="测试表单") -> dict:
    return {
        "name": name,
        "title": title,
        "description": "测试描述",
        "definition": {
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名"},
                {"id": "f2", "type": "number", "label": "年龄"},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
    }


def _create_form(client, token: str, name="test_form") -> int:
    """创建表单并返回 id。"""
    r = client.post(
        "/api/forms",
        json=_make_form_body(name=name),
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_flow(client, token: str, name="流程") -> int:
    """创建一个最小流程并返回 id。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── Tests ────────────────────────────────────────────────────────────────────


def test_create_form(client):
    """创建表单 → 201 + name/title/status 正确。"""
    token = _login(client)
    r = client.post(
        "/api/forms",
        json=_make_form_body(),
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["name"] == "test_form"
    assert data["title"] == "测试表单"
    assert data["status"] == "draft"
    assert "id" in data


def test_create_form_duplicate_name(client):
    """重复名称 → 409。"""
    token = _login(client)
    _create_form(client, token, "dup")
    r = client.post(
        "/api/forms",
        json=_make_form_body(name="dup"),
        headers=_auth(token),
    )
    assert r.status_code == 409


def test_create_form_invalid_definition(client):
    """definition 字段缺失/空 → 422。"""
    token = _login(client)
    r = client.post(
        "/api/forms",
        json={"name": "bad", "title": "T", "definition": {"fields": []}},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_get_form(client):
    """GET /api/forms/{id} → 200 + 完整字段。"""
    token = _login(client)
    fid = _create_form(client, token)
    r = client.get(f"/api/forms/{fid}", headers=_auth(token))
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == fid
    assert "definition" in data
    assert "response_count" in data
    assert "share_count" in data


def test_list_forms(client):
    """GET /api/forms → 分页列表。"""
    token = _login(client)
    _create_form(client, token, "f1")
    _create_form(client, token, "f2")
    r = client.get("/api/forms", headers=_auth(token))
    assert r.status_code == 200
    data = r.json()
    assert data["total"] >= 2
    assert len(data["items"]) >= 2


def test_update_form(client):
    """PUT /api/forms/{id} → 200 + 字段更新。"""
    token = _login(client)
    fid = _create_form(client, token)
    r = client.put(
        f"/api/forms/{fid}",
        json={"title": "新标题", "theme": "compact"},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert r.json()["title"] == "新标题"
    assert r.json()["theme"] == "compact"


def test_delete_form(client):
    """DELETE /api/forms/{id} → 204，再次 GET → 404。"""
    token = _login(client)
    fid = _create_form(client, token)
    r = client.delete(f"/api/forms/{fid}", headers=_auth(token))
    assert r.status_code == 204
    r2 = client.get(f"/api/forms/{fid}", headers=_auth(token))
    assert r2.status_code == 404


def test_publish_close_reopen(client):
    """状态流转：draft → published → closed → published。"""
    token = _login(client)
    fid = _create_form(client, token)

    # publish
    r = client.post(f"/api/forms/{fid}/publish", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] == "published"
    assert "share_token" in r.json()

    # close
    r = client.post(f"/api/forms/{fid}/close", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] == "closed"

    # reopen
    r = client.post(f"/api/forms/{fid}/reopen", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] == "published"


def test_publish_wrong_status(client):
    """非 draft 状态发布 → 400。"""
    token = _login(client)
    fid = _create_form(client, token)
    # publish first
    client.post(f"/api/forms/{fid}/publish", headers=_auth(token))
    # try publish again
    r = client.post(f"/api/forms/{fid}/publish", headers=_auth(token))
    assert r.status_code == 400


def test_share_crud(client):
    """分享：创建 → 列表 → 撤销。"""
    token = _login(client)
    fid = _create_form(client, token)

    # create share
    r = client.post(
        f"/api/forms/{fid}/share",
        json={"max_views": 100},
        headers=_auth(token),
    )
    assert r.status_code == 201
    share_data = r.json()
    assert "token" in share_data
    assert share_data["max_views"] == 100
    sid = share_data["id"]

    # list shares
    r = client.get(f"/api/forms/{fid}/shares", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()["items"]) >= 1

    # revoke share
    r = client.delete(f"/api/forms/{fid}/shares/{sid}", headers=_auth(token))
    assert r.status_code == 204


def test_link_flow(client):
    """绑定/解绑流程。"""
    token = _login(client)
    fid = _create_form(client, token)
    flow_id = _make_flow(client, token)

    # bind
    r = client.post(
        f"/api/forms/{fid}/link-flow",
        json={"flow_id": flow_id},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert r.json()["linked_flow_id"] == flow_id

    # unbind
    r = client.delete(f"/api/forms/{fid}/link-flow", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["linked_flow_id"] is None


def test_responses_list_and_export(client):
    """回复列表 + 导出（JSON/CSV/XLSX）。"""
    token = _login(client)
    fid = _create_form(client, token)

    # responses list (empty)
    r = client.get(f"/api/forms/{fid}/responses", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["total"] == 0

    # export JSON (empty)
    r = client.get(
        f"/api/forms/{fid}/responses/export",
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert isinstance(r.json(), list)

    # export CSV (empty)
    r = client.get(
        f"/api/forms/{fid}/responses/export?format=csv",
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    # 空回复 CSV 应包含 label 列名（姓名/年龄）
    body = r.content.decode("utf-8-sig")
    assert "姓名" in body
    assert "年龄" in body

    # export XLSX (empty)
    r = client.get(
        f"/api/forms/{fid}/responses/export?format=xlsx",
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    # 验证 XLSX 可解析且 sheet 名为「回复」
    from openpyxl import load_workbook
    import io
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["回复"]

    # export invalid format
    r = client.get(
        f"/api/forms/{fid}/responses/export?format=xml",
        headers=_auth(token),
    )
    assert r.status_code == 422
