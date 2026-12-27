"""回复数据归档测试（Run65 P5-6）。

覆盖：归档执行 / 归档后查询排除 / 归档文件格式 / 列出归档 / 删除归档 / cleanup 模式。
≥6 测试用例，全绿通过。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    # 隔离归档目录到 tmp_path（避免跨测试污染）
    archive_dir = tmp_path / "archives"
    import app.services.archive_service as svc
    monkeypatch.setattr(svc, "ARCHIVE_DIR", archive_dir)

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


def _create_form(client, headers, name="archive_test") -> int:
    """创建测试表单，返回 form_id。"""
    r = client.post(
        "/api/forms",
        json={
            "name": name,
            "title": "归档测试表单",
            "definition": {
                "fields": [
                    {"id": "f1", "type": "text", "label": "姓名"},
                    {"id": "f2", "type": "number", "label": "数量"},
                ],
                "layout": {},
            },
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_response(client, form_id, share_token=None, answers=None):
    """直接在 DB 中创建回复（绕过公开填写路由的认证）。"""
    from app.db import SessionLocal
    from app.models.forms import FormResponse

    if answers is None:
        answers = {"f1": "张三", "f2": "42"}

    with SessionLocal() as db:
        resp = FormResponse(
            form_id=form_id,
            share_token=share_token or "",
            respondent_ip="127.0.0.1",
            respondent_ua="test",
            answers=answers,
        )
        db.add(resp)
        db.commit()


def _cutoff():
    """Keep the boundary between today's replies and the 30/60-day-old fixtures."""
    return (datetime.now(timezone.utc) - timedelta(days=10)).date().isoformat()


def _create_old_response(client, form_id, days_ago=60):
    """创建一个 N 天前的回复。"""
    from app.db import SessionLocal
    from app.models.forms import FormResponse

    old_time = datetime.now(timezone.utc) - timedelta(days=days_ago)
    with SessionLocal() as db:
        resp = FormResponse(
            form_id=form_id,
            share_token="",
            respondent_ip="127.0.0.1",
            respondent_ua="test",
            answers={"f1": "老用户", "f2": "10"},
            created_at=old_time,
        )
        db.add(resp)
        db.commit()


# ── Tests ────────────────────────────────────────────────────────────────────

def test_archive_responses(client):
    """POST /api/forms/{id}/archive — 归档旧回复并返回归档数。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch1")

    # 创建 2 条旧回复（60天前）
    _create_old_response(client, form_id, days_ago=60)
    _create_old_response(client, form_id, days_ago=30)

    # 归档 10 天前的数据
    r = client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff()},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["archived_count"] == 2
    assert data["file_path"] != ""


def test_archive_excludes_from_responses(client):
    """归档后 GET /api/forms/{id}/responses 不返回已归档记录。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch2")

    # 创建 1 条旧回复 + 1 条新回复
    _create_old_response(client, form_id, days_ago=60)
    _create_response(client, form_id, answers={"f1": "新用户", "f2": "99"})

    # 归档旧数据
    r = client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff()},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["archived_count"] == 1

    # 查询回复列表应只剩 1 条
    r = client.get(f"/api/forms/{form_id}/responses", headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 1
    assert data["items"][0]["answers"]["f1"] == "新用户"


def test_archive_file_format(client):
    """归档后的 JSON 文件格式正确。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch3")
    _create_old_response(client, form_id, days_ago=60)

    r = client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff()},
        headers=headers,
    )
    assert r.status_code == 200
    file_path = r.json()["file_path"]

    # 读取并校验文件内容
    with open(file_path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["form_id"] == form_id
    assert data["count"] == 1
    assert len(data["responses"]) == 1
    assert data["responses"][0]["answers"]["f1"] == "老用户"
    assert "archived_at" in data


def test_list_archives(client):
    """GET /api/forms/{id}/archives — 列出归档文件。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch4")
    _create_old_response(client, form_id, days_ago=60)

    # 先归档
    client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff()},
        headers=headers,
    )

    # 列出归档
    r = client.get(f"/api/forms/{form_id}/archives", headers=headers)
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["count"] == 1
    assert items[0]["filename"].startswith(f"{form_id}_")


def test_delete_archive(client):
    """DELETE /api/forms/{id}/archives/{filename} — 删除归档文件。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch5")
    _create_old_response(client, form_id, days_ago=60)

    # 归档
    r = client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff()},
        headers=headers,
    )
    filename = Path(r.json()["file_path"]).name

    # 删除
    r = client.delete(f"/api/forms/{form_id}/archives/{filename}", headers=headers)
    assert r.status_code == 200

    # 再列应为空
    r = client.get(f"/api/forms/{form_id}/archives", headers=headers)
    assert r.json()["items"] == []


def test_archive_with_cleanup(client):
    """POST /api/forms/{id}/archive + cleanup=true — 归档后物理删除。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch6")

    _create_old_response(client, form_id, days_ago=60)
    _create_response(client, form_id, answers={"f1": "保留", "f2": "1"})

    r = client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff(), "cleanup": True},
        headers=headers,
    )
    assert r.status_code == 200
    data = r.json()
    assert data["archived_count"] == 1
    assert data["deleted_count"] == 1

    # 查询回复列表仅剩未归档的
    r = client.get(f"/api/forms/{form_id}/responses", headers=headers)
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["answers"]["f1"] == "保留"


def test_archive_no_old_data(client):
    """归档无旧数据时返回 archived_count=0。"""
    headers = _auth(_login(client))
    form_id = _create_form(client, headers, name="arch7")

    # 只有新回复
    _create_response(client, form_id, answers={"f1": "今天", "f2": "5"})

    r = client.post(
        f"/api/forms/{form_id}/archive",
        json={"date_before": _cutoff()},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["archived_count"] == 0
    assert r.json()["file_path"] == ""
