"""表单数据开放 API 测试（P5-5）。

覆盖：
- 创建/列表/删除表单 API Key
- 开放数据端点鉴权（正确 key / 错误 key / 过期 key / 禁用 key）
- JSON/CSV 格式
- 分页（limit/offset）
- 无权访问（key 绑定其他表单）
≥8 测试用例，全绿通过。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models.api_key import FormApiKey
from app.models.forms import Form, FormResponse, FormShare
from app.security import generate_api_key
from app.share import make_share_token


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_data_api.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401 — ensure all models registered

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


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
            "layout": {"columns": 1},
        },
    }


def _create_form(client, token: str, name="test_form") -> int:
    r = client.post(
        "/api/forms",
        json=_make_form_body(name=name),
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish_form(client, form_id: int, token: str) -> str:
    """发布表单并返回 share_token。"""
    r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["share_token"]


def _submit_response(client, token: str, answers: dict) -> int:
    """通过公开端点提交一条回复，返回回复 id。"""
    r = client.post(
        f"/form/{token}/responses",
        json={"answers": answers},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_form_apikey(client, token: str, form_id: int, name="test-key") -> dict:
    """创建表单 API Key 并返回完整响应。"""
    r = client.post(
        f"/api/forms/{form_id}/apikeys",
        json={"name": name},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ── Tests ────────────────────────────────────────────────────────────────────


class TestFormApiKeyCRUD:
    """表单 API Key 创建/列表/删除。"""

    def test_create_form_apikey(self, client: TestClient):
        """创建表单 API Key → 201 + 返回明文 key + key_prefix 正确。"""
        token = _login(client)
        fid = _create_form(client, token)
        result = _create_form_apikey(client, token, fid, "my-key")
        assert result["name"] == "my-key"
        assert result["form_id"] == fid
        assert result["key"].startswith("ds_")
        assert result["key_prefix"] == result["key"][:8]
        assert result["enabled"] is True
        assert result["expires_at"] is None

    def test_list_form_apikeys(self, client: TestClient):
        """列出表单 API Key → 返回列表包含已创建的 key。"""
        token = _login(client)
        fid = _create_form(client, token)
        _create_form_apikey(client, token, fid, "key-1")
        _create_form_apikey(client, token, fid, "key-2")
        r = client.get(f"/api/forms/{fid}/apikeys", headers=_auth(token))
        assert r.status_code == 200
        items = r.json()
        assert len(items) == 2
        names = {k["name"] for k in items}
        assert names == {"key-1", "key-2"}
        # 列表不应包含 key 明文
        for item in items:
            assert "key" not in item or item.get("key") is None

    def test_delete_form_apikey(self, client: TestClient):
        """删除表单 API Key → 204 + 列表中不再包含。"""
        token = _login(client)
        fid = _create_form(client, token)
        result = _create_form_apikey(client, token, fid)
        kid = result["id"]
        r = client.delete(
            f"/api/forms/{fid}/apikeys/{kid}", headers=_auth(token)
        )
        assert r.status_code == 204
        # 验证已删除
        r2 = client.get(f"/api/forms/{fid}/apikeys", headers=_auth(token))
        assert r2.status_code == 200
        assert len(r2.json()) == 0

    def test_delete_nonexistent_apikey(self, client: TestClient):
        """删除不存在的 API Key → 404。"""
        token = _login(client)
        fid = _create_form(client, token)
        r = client.delete(
            f"/api/forms/{fid}/apikeys/99999", headers=_auth(token)
        )
        assert r.status_code == 404


class TestFormOpenData:
    """开放数据端点鉴权 + 数据读取。"""

    def _setup_with_response(self, client: TestClient) -> tuple[str, str, int]:
        """创建表单 + 提交回复 + 创建 API Key，返回 (api_key, share_token, form_id)。"""
        token = _login(client)
        fid = _create_form(client, token)
        share_token = _publish_form(client, fid, token)
        _submit_response(client, share_token, {"f1": "张三", "f2": 25})
        _submit_response(client, share_token, {"f1": "李四", "f2": 30})
        result = _create_form_apikey(client, token, fid)
        return result["key"], share_token, fid

    def test_open_data_correct_key(self, client: TestClient):
        """正确 API Key 获取数据 → 200 + total=2 + data 包含回复。"""
        api_key, _, fid = self._setup_with_response(client)
        r = client.get(
            f"/api/open/form/{fid}/data",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["form_id"] == fid
        assert body["total"] == 2
        assert len(body["data"]) == 2
        # 验证答案内容
        answers = {d["answers"]["f1"] for d in body["data"]}
        assert answers == {"张三", "李四"}

    def test_open_data_wrong_key(self, client: TestClient):
        """错误 API Key → 401。"""
        _, _, fid = self._setup_with_response(client)
        r = client.get(
            f"/api/open/form/{fid}/data",
            headers={"Authorization": "Bearer ds_wrong_key_12345"},
        )
        assert r.status_code == 401

    def test_open_data_no_auth(self, client: TestClient):
        """无 Authorization 头 → 401。"""
        _, _, fid = self._setup_with_response(client)
        r = client.get(f"/api/open/form/{fid}/data")
        assert r.status_code == 401

    def test_open_data_expired_key(self, client: TestClient):
        """过期 API Key → 403。"""
        token = _login(client)
        fid = _create_form(client, token, "form-expired")
        # 手动创建一个已过期的 key（直接写库）
        raw = generate_api_key()
        key_hash = hashlib.sha256(raw.encode()).hexdigest()
        import app.db
        with app.db.SessionLocal() as db:
            expired_key = FormApiKey(
                form_id=fid,
                name="expired-key",
                key_hash=key_hash,
                key_prefix=raw[:8],
                expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
                enabled=True,
            )
            db.add(expired_key)
            db.commit()
        r = client.get(
            f"/api/open/form/{fid}/data",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert r.status_code == 403
        assert "过期" in r.json()["detail"]

    def test_open_data_disabled_key(self, client: TestClient):
        """已禁用 API Key → 403。"""
        token = _login(client)
        fid = _create_form(client, token, "form-disabled")
        result = _create_form_apikey(client, token, fid, "disabled-key")
        # 禁用 key（直接写库）
        import app.db
        with app.db.SessionLocal() as db:
            key = db.query(FormApiKey).filter(FormApiKey.id == result["id"]).first()
            key.enabled = False
            db.commit()
        r = client.get(
            f"/api/open/form/{fid}/data",
            headers={"Authorization": f"Bearer {result['key']}"},
        )
        assert r.status_code == 403
        assert "禁用" in r.json()["detail"]

    def test_open_data_wrong_form(self, client: TestClient):
        """API Key 绑定表单 A，但请求表单 B → 403。"""
        token = _login(client)
        fid_a = _create_form(client, token, "form-a")
        fid_b = _create_form(client, token, "form-b")
        result = _create_form_apikey(client, token, fid_a, "key-for-a")
        r = client.get(
            f"/api/open/form/{fid_b}/data",
            headers={"Authorization": f"Bearer {result['key']}"},
        )
        assert r.status_code == 403
        assert "无权" in r.json()["detail"]

    def test_open_data_pagination(self, client: TestClient):
        """分页：limit=1, offset=0 → 返回 1 条，total=2。"""
        token = _login(client)
        fid = _create_form(client, token, "form-page")
        share_token = _publish_form(client, fid, token)
        _submit_response(client, share_token, {"f1": "A", "f2": 1})
        _submit_response(client, share_token, {"f1": "B", "f2": 2})
        result = _create_form_apikey(client, token, fid)
        r = client.get(
            f"/api/open/form/{fid}/data?limit=1&offset=0",
            headers={"Authorization": f"Bearer {result['key']}"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        assert len(body["data"]) == 1

    def test_open_data_csv_format(self, client: TestClient):
        """CSV 格式：format=csv → 返回 text/csv 响应。"""
        token = _login(client)
        fid = _create_form(client, token, "form-csv")
        share_token = _publish_form(client, fid, token)
        _submit_response(client, share_token, {"f1": "王五", "f2": 28})
        result = _create_form_apikey(client, token, fid)
        r = client.get(
            f"/api/open/form/{fid}/data?format=csv",
            headers={"Authorization": f"Bearer {result['key']}"},
        )
        assert r.status_code == 200
        assert "text/csv" in r.headers["content-type"]
        lines = r.text.strip().split("\n")
        # 表头 + 1 行数据
        assert len(lines) == 2
        assert "姓名" in lines[0]  # 字段标签
        assert "王五" in lines[1]
