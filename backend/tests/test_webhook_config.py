"""P5-4 表单 Webhook 回调测试（至少 8 个用例，含重试/签名验证）。"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import MagicMock, patch

import pytest


# ── Webhook 服务单元测试 ──


class TestFireWebhook:
    """webhook_service.fire_webhook 核心逻辑测试。"""

    def test_success_returns_200(self):
        """成功投递返回 success=True + status_code。"""
        from app.services.webhook_service import fire_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("app.services.webhook_service.httpx.Client") as MockClient:
            client_inst = MockClient.return_value.__enter__.return_value
            client_inst.request.return_value = mock_resp
            result = fire_webhook(
                config_url="https://example.com/hook",
                config_method="POST",
                config_headers=None,
                config_secret_enc=None,
                config_retry_count=0,
                payload={"event": "test"},
            )
        assert result["success"] is True
        assert result["status_code"] == 200
        assert result["attempts"] == 1

    def test_failure_retries(self):
        """失败时按 retry_count 重试。"""
        from app.services.webhook_service import fire_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"
        with patch("app.services.webhook_service.httpx.Client") as MockClient:
            client_inst = MockClient.return_value.__enter__.return_value
            client_inst.request.return_value = mock_resp
            with patch("app.services.webhook_service.time.sleep"):
                result = fire_webhook(
                    config_url="https://example.com/hook",
                    config_method="POST",
                    config_headers=None,
                    config_secret_enc=None,
                    config_retry_count=2,
                    payload={"event": "test"},
                )
        assert result["success"] is False
        assert result["attempts"] == 3  # 1 initial + 2 retries

    def test_hmac_signature_header(self):
        """配置 secret 时发送 X-Webhook-Signature 头。"""
        from app.services.webhook_service import fire_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("app.services.webhook_service.httpx.Client") as MockClient:
            client_inst = MockClient.return_value.__enter__.return_value
            client_inst.request.return_value = mock_resp
            with patch("app.services.webhook_service.decrypt_secret", return_value="my-secret-key"):
                fire_webhook(
                    config_url="https://example.com/hook",
                    config_method="POST",
                    config_headers=None,
                    config_secret_enc="encrypted_value",
                    config_retry_count=0,
                    payload={"event": "test"},
                )
            call_kwargs = client_inst.request.call_args
            headers = call_kwargs[1]["headers"]
            assert "X-Webhook-Signature" in headers
            assert headers["X-Webhook-Signature"].startswith("sha256=")

    def test_custom_headers_merged(self):
        """自定义请求头合并到投递请求中。"""
        from app.services.webhook_service import fire_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("app.services.webhook_service.httpx.Client") as MockClient:
            client_inst = MockClient.return_value.__enter__.return_value
            client_inst.request.return_value = mock_resp
            fire_webhook(
                config_url="https://example.com/hook",
                config_method="POST",
                config_headers={"Authorization": "Bearer tok123", "X-Custom": "val"},
                config_secret_enc=None,
                config_retry_count=0,
                payload={"event": "test"},
            )
            call_kwargs = client_inst.request.call_args
            headers = call_kwargs[1]["headers"]
            assert headers["Authorization"] == "Bearer tok123"
            assert headers["X-Custom"] == "val"

    def test_exception_returns_failure(self):
        """网络异常时返回 success=False + detail 错误信息。"""
        from app.services.webhook_service import fire_webhook

        with patch("app.services.webhook_service.httpx.Client") as MockClient:
            client_inst = MockClient.return_value.__enter__.return_value
            client_inst.request.side_effect = ConnectionError("refused")
            with patch("app.services.webhook_service.time.sleep"):
                result = fire_webhook(
                    config_url="https://example.com/hook",
                    config_method="POST",
                    config_headers=None,
                    config_secret_enc=None,
                    config_retry_count=0,
                    payload={"event": "test"},
                )
        assert result["success"] is False
        assert "refused" in result["detail"]


# ── CRUD 路由测试 ──


@pytest.fixture
def client(tmp_path, monkeypatch):
    """创建测试客户端（使用临时 SQLite 文件数据库）。"""
    from fastapi.testclient import TestClient

    meta_db = tmp_path / "test.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module
    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app
    c = TestClient(app)

    # 登录默认 admin
    resp = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    token = resp.json()["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"

    yield c


class TestWebhookCRUD:
    """CRUD 路由测试。"""

    def _create_form(self, c) -> int:
        """创建测试表单并返回 id。"""
        resp = c.post("/api/forms", json={
            "name": "test_form",
            "title": "测试表单",
            "description": "desc",
            "definition": {
                "fields": [{"id": "f_name", "type": "text", "label": "姓名", "required": True}],
                "layout": {},
            },
        })
        assert resp.status_code in (200, 201), resp.text
        return resp.json()["id"]

    def test_create_webhook(self, client):
        """POST /api/forms/{id}/webhooks 创建成功。"""
        form_id = self._create_form(client)
        resp = client.post(f"/api/forms/{form_id}/webhooks", json={
            "url": "https://example.com/hook",
            "method": "POST",
            "retry_count": 3,
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["url"] == "https://example.com/hook"
        assert data["enabled"] is True
        assert data["retry_count"] == 3
        assert data["secret_configured"] is False

    def test_create_webhook_with_secret(self, client):
        """创建 webhook 带 secret 时返回明文。"""
        form_id = self._create_form(client)
        resp = client.post(f"/api/forms/{form_id}/webhooks", json={
            "url": "https://example.com/hook",
            "secret": "my-secret",
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["secret"] == "my-secret"
        assert data["secret_configured"] is True
        assert data["secret_prefix"] == "my-sec"

    def test_list_webhooks(self, client):
        """GET /api/forms/{id}/webhooks 列出配置。"""
        form_id = self._create_form(client)
        client.post(f"/api/forms/{form_id}/webhooks", json={"url": "https://a.com"})
        client.post(f"/api/forms/{form_id}/webhooks", json={"url": "https://b.com"})
        resp = client.get(f"/api/forms/{form_id}/webhooks")
        assert resp.status_code == 200
        assert len(resp.json()["items"]) == 2

    def test_update_webhook(self, client):
        """PUT /api/forms/{id}/webhooks/{wh_id} 更新配置。"""
        form_id = self._create_form(client)
        create_resp = client.post(f"/api/forms/{form_id}/webhooks", json={"url": "https://old.com"})
        wh_id = create_resp.json()["id"]
        resp = client.put(f"/api/forms/{form_id}/webhooks/{wh_id}", json={
            "url": "https://new.com",
            "enabled": False,
        })
        assert resp.status_code == 200
        assert resp.json()["url"] == "https://new.com"
        assert resp.json()["enabled"] is False

    def test_delete_webhook(self, client):
        """DELETE /api/forms/{id}/webhooks/{wh_id} 删除配置。"""
        form_id = self._create_form(client)
        create_resp = client.post(f"/api/forms/{form_id}/webhooks", json={"url": "https://a.com"})
        wh_id = create_resp.json()["id"]
        resp = client.delete(f"/api/forms/{form_id}/webhooks/{wh_id}")
        assert resp.status_code == 204
        # 确认已删除
        resp = client.get(f"/api/forms/{form_id}/webhooks")
        assert len(resp.json()["items"]) == 0

    def test_create_invalid_url(self, client):
        """URL 不以 http/https 开头时 422。"""
        form_id = self._create_form(client)
        resp = client.post(f"/api/forms/{form_id}/webhooks", json={
            "url": "ftp://example.com",
        })
        assert resp.status_code == 422

    def test_create_invalid_method(self, client):
        """method 不在 POST/PUT/PATCH 时 422。"""
        form_id = self._create_form(client)
        resp = client.post(f"/api/forms/{form_id}/webhooks", json={
            "url": "https://example.com",
            "method": "DELETE",
        })
        assert resp.status_code == 422

    def test_test_webhook_endpoint(self, client):
        """POST /api/forms/{id}/webhooks/{wh_id}/test 触发测试。"""
        form_id = self._create_form(client)
        create_resp = client.post(f"/api/forms/{form_id}/webhooks", json={"url": "https://example.com/hook"})
        wh_id = create_resp.json()["id"]
        with patch("app.routers.form_webhooks.fire_webhook") as mock_fire:
            mock_fire.return_value = {"success": True, "status_code": 200, "detail": "", "attempts": 1}
            resp = client.post(f"/api/forms/{form_id}/webhooks/{wh_id}/test")
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        mock_fire.assert_called_once()
