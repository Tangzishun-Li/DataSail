"""飞书推送服务测试（Run65 Phase 9 P9-2）。

覆盖验收点：
1. feishu_push_service: sign 签名算法、build_feishu_card 卡片构建、send_feishu_webhook 调用
2. form_push router: feishu channel_type CRUD + test endpoint
3. form_service: _notify_push_configs 飞书分支路由
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import base64
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch, MagicMock

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Fixtures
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


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_form(client, token) -> int:
    """创建测试表单并返回 form_id。"""
    r = client.post(
        "/api/forms",
        json={
            "name": "test_form",
            "title": "测试表单",
            "description": "推送测试用",
            "definition": {
                "fields": [
                    {"id": "name", "type": "text", "label": "姓名"},
                    {"id": "phone", "type": "phone", "label": "手机号"},
                ],
                "layout": {},
            },
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# feishu_push_service 单元测试
# ---------------------------------------------------------------------------

class TestFeishuSign:
    """飞书签名算法测试。"""

    def test_sign_returns_tuple(self):
        from app.services.feishu_push_service import sign
        ts, sig = sign("test-secret", "1234567890")
        assert ts == "1234567890"
        assert isinstance(sig, str)
        assert len(sig) > 0

    def test_sign_deterministic(self):
        from app.services.feishu_push_service import sign
        ts1, sig1 = sign("my-secret", "100000")
        ts2, sig2 = sign("my-secret", "100000")
        assert sig1 == sig2

    def test_sign_changes_with_secret(self):
        from app.services.feishu_push_service import sign
        _, sig1 = sign("secret-a", "100000")
        _, sig2 = sign("secret-b", "100000")
        assert sig1 != sig2

    def test_sign_changes_with_timestamp(self):
        from app.services.feishu_push_service import sign
        _, sig1 = sign("my-secret", "100000")
        _, sig2 = sign("my-secret", "200000")
        assert sig1 != sig2

    def test_sign_matches_manual_computation(self):
        from app.services.feishu_push_service import sign
        secret = "test-key"
        timestamp = "1700000000"
        string_to_sign = f"{timestamp}\n{secret}"
        expected = base64.b64encode(
            hmac.new(secret.encode(), string_to_sign.encode(), hashlib.sha256).digest()
        ).decode()
        _, actual = sign(secret, timestamp)
        assert actual == expected


class TestBuildFeishuCard:
    """飞书卡片构建测试。"""

    def _make_mock_form(self, title="测试表单", fields=None):
        form = MagicMock()
        form.title = title
        form.definition = {"fields": fields or [
            {"id": "name", "label": "姓名"},
            {"id": "phone", "label": "手机号"},
        ]}
        return form

    def _make_mock_response(self, answers=None, rid=1):
        resp = MagicMock()
        resp.id = rid
        resp.answers = answers or {"name": "张三", "phone": "13800138000"}
        resp.created_at = datetime(2026, 1, 15, 10, 30, 0, tzinfo=timezone.utc)
        return resp

    def test_card_structure(self):
        from app.services.feishu_push_service import build_feishu_card
        form = self._make_mock_form()
        response = self._make_mock_response()
        card = build_feishu_card(form, response)

        assert card["msg_type"] == "interactive"
        assert "card" in card
        header = card["card"]["header"]
        assert header["template"] == "blue"
        assert "新表单回复" in header["title"]["content"]

    def test_card_contains_answers(self):
        from app.services.feishu_push_service import build_feishu_card
        form = self._make_mock_form()
        response = self._make_mock_response(answers={"name": "李四", "phone": "13900139000"})
        card = build_feishu_card(form, response)

        elements = card["card"]["elements"]
        # 找到包含答案的 div
        answer_div = elements[2]  # 第三个元素是答案区
        content = answer_div["text"]["content"]
        assert "李四" in content
        assert "13900139000" in content

    def test_card_with_list_answer(self):
        from app.services.feishu_push_service import build_feishu_card
        form = self._make_mock_form(fields=[{"id": "skills", "label": "技能"}])
        response = self._make_mock_response(answers={"skills": ["Python", "Go"]})
        card = build_feishu_card(form, response)
        content = card["card"]["elements"][2]["text"]["content"]
        assert "Python, Go" in content

    def test_card_with_share_token(self):
        from app.services.feishu_push_service import build_feishu_card
        form = self._make_mock_form()
        response = self._make_mock_response()
        card = build_feishu_card(form, response, share_token="abc123")
        elements = card["card"]["elements"]
        # 最后一个元素应该是 action 按钮
        action = elements[-1]
        assert action["tag"] == "action"
        assert action["actions"][0]["type"] == "primary"


class TestSendFeishuWebhook:
    """飞书 Webhook 发送测试（mock HTTP）。"""

    def test_send_success(self):
        from app.services.feishu_push_service import send_feishu_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"code": 0, "msg": "success"}

        with patch("app.services.feishu_push_service.httpx.AsyncClient") as MockClient:
            instance = AsyncMock()
            instance.post.return_value = mock_resp
            instance.__aenter__ = AsyncMock(return_value=instance)
            instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = instance

            result = asyncio.run(send_feishu_webhook(
                "https://open.feishu.cn/open-apis/bot/v2/hook/test",
                {"msg_type": "text", "content": {"text": "hello"}},
            ))
            assert result["ok"] is True

    def test_send_with_signature(self):
        from app.services.feishu_push_service import send_feishu_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"code": 0, "msg": "success"}

        with patch("app.services.feishu_push_service.httpx.AsyncClient") as MockClient:
            instance = AsyncMock()
            instance.post.return_value = mock_resp
            instance.__aenter__ = AsyncMock(return_value=instance)
            instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = instance

            result = asyncio.run(send_feishu_webhook(
                "https://open.feishu.cn/open-apis/bot/v2/hook/test",
                {"msg_type": "text", "content": {"text": "hello"}},
                secret="my-secret",
            ))
            assert result["ok"] is True
            # 验证 payload 包含签名
            call_args = instance.post.call_args
            payload = call_args[1]["json"] if "json" in call_args[1] else call_args[0][1]
            assert "timestamp" in payload
            assert "sign" in payload

    def test_send_failure(self):
        from app.services.feishu_push_service import send_feishu_webhook

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"code": 9499, "msg": "invalid token"}

        with patch("app.services.feishu_push_service.httpx.AsyncClient") as MockClient:
            instance = AsyncMock()
            instance.post.return_value = mock_resp
            instance.__aenter__ = AsyncMock(return_value=instance)
            instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = instance

            result = asyncio.run(send_feishu_webhook(
                "https://open.feishu.cn/open-apis/bot/v2/hook/test",
                {"msg_type": "text", "content": {"text": "hello"}},
            ))
            assert result["ok"] is False
            assert "invalid token" in result["error"]


# ---------------------------------------------------------------------------
# form_push router 集成测试
# ---------------------------------------------------------------------------

class TestFormPushRouter:
    """表单推送配置 CRUD 端点测试。"""

    def test_create_feishu_config(self, client):
        token = _login(client)
        form_id = _create_form(client, token)

        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={
                "channel_type": "feishu",
                "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test123",
                "secret": "my-secret",
            },
            headers=_auth(token),
        )
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["channel_type"] == "feishu"
        assert data["is_active"] is True

    def test_create_invalid_channel_type(self, client):
        token = _login(client)
        form_id = _create_form(client, token)

        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={
                "channel_type": "slack",
                "webhook_url": "https://hooks.slack.com/test",
            },
            headers=_auth(token),
        )
        assert r.status_code == 422

    def test_list_push_configs(self, client):
        token = _login(client)
        form_id = _create_form(client, token)

        # 创建两个配置
        for ct in ["feishu", "wecom"]:
            client.post(
                f"/api/forms/{form_id}/push-configs",
                json={
                    "channel_type": ct,
                    "webhook_url": f"https://example.com/{ct}",
                },
                headers=_auth(token),
            )

        r = client.get(f"/api/forms/{form_id}/push-configs", headers=_auth(token))
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 2
        channel_types = {c["channel_type"] for c in items}
        assert channel_types == {"feishu", "wecom"}

    def test_update_push_config(self, client):
        token = _login(client)
        form_id = _create_form(client, token)

        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={
                "channel_type": "feishu",
                "webhook_url": "https://old-url.com/hook",
            },
            headers=_auth(token),
        )
        config_id = r.json()["id"]

        r = client.put(
            f"/api/forms/{form_id}/push-configs/{config_id}",
            json={"webhook_url": "https://new-url.com/hook", "is_active": 0},
            headers=_auth(token),
        )
        assert r.status_code == 200
        assert r.json()["webhook_url"] == "https://new-url.com/hook"
        assert r.json()["is_active"] is False

    def test_delete_push_config(self, client):
        token = _login(client)
        form_id = _create_form(client, token)

        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={
                "channel_type": "feishu",
                "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/del",
            },
            headers=_auth(token),
        )
        config_id = r.json()["id"]

        r = client.delete(
            f"/api/forms/{form_id}/push-configs/{config_id}",
            headers=_auth(token),
        )
        assert r.status_code == 204

        # 确认已删除
        r = client.get(f"/api/forms/{form_id}/push-configs", headers=_auth(token))
        assert len(r.json()["items"]) == 0

    def test_test_push_config_feishu(self, client):
        token = _login(client)
        form_id = _create_form(client, token)

        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={
                "channel_type": "feishu",
                "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test",
                "secret": "test-secret",
            },
            headers=_auth(token),
        )
        config_id = r.json()["id"]

        # Mock HTTP 调用
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"code": 0, "msg": "success"}

        with patch("app.services.feishu_push_service.httpx.AsyncClient") as MockClient:
            instance = AsyncMock()
            instance.post.return_value = mock_resp
            instance.__aenter__ = AsyncMock(return_value=instance)
            instance.__aexit__ = AsyncMock(return_value=False)
            MockClient.return_value = instance

            r = client.post(
                f"/api/forms/{form_id}/push-configs/{config_id}/test",
                headers=_auth(token),
            )
            assert r.status_code == 200
            assert r.json()["ok"] is True
            assert r.json()["channel_type"] == "feishu"


# ---------------------------------------------------------------------------
# _notify_push_configs 飞书分支测试
# ---------------------------------------------------------------------------

class TestNotifyPushConfigs:
    """_notify_push_configs 飞书分支路由测试。"""

    def test_feishu_branch_called(self):
        from app.services.form_service import _notify_push_configs
        from app.models.form_push_config import FormPushConfig

        mock_db = MagicMock()
        mock_config = MagicMock(spec=FormPushConfig)
        mock_config.channel_type = "feishu"
        mock_config.webhook_url = "https://open.feishu.cn/open-apis/bot/v2/hook/test"
        mock_config.secret = None
        mock_config.id = 1

        mock_form = MagicMock()
        mock_form.title = "测试表单"

        mock_db.query.return_value.filter.return_value.all.return_value = [mock_config]
        mock_db.get.return_value = mock_form

        mock_response = MagicMock()
        mock_response.answers = {"name": "张三"}
        mock_response.id = 1

        with patch("app.services.form_service._send_feishu") as mock_feishu:
            mock_feishu.return_value = None
            asyncio.run(_notify_push_configs(1, mock_response, mock_db))
            mock_feishu.assert_called_once()

    def test_wecom_branch_called(self):
        from app.services.form_service import _notify_push_configs
        from app.models.form_push_config import FormPushConfig

        mock_db = MagicMock()
        mock_config = MagicMock(spec=FormPushConfig)
        mock_config.channel_type = "wecom"
        mock_config.webhook_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test"
        mock_config.secret = None
        mock_config.id = 2

        mock_form = MagicMock()
        mock_form.title = "测试表单"

        mock_db.query.return_value.filter.return_value.all.return_value = [mock_config]
        mock_db.get.return_value = mock_form

        mock_response = MagicMock()
        mock_response.answers = {"name": "李四"}
        mock_response.id = 2

        with patch("app.services.form_service._send_wecom") as mock_wecom:
            mock_wecom.return_value = None
            asyncio.run(_notify_push_configs(1, mock_response, mock_db))
            mock_wecom.assert_called_once()

    def test_no_configs_skips(self):
        from app.services.form_service import _notify_push_configs

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = []

        mock_response = MagicMock()

        # 不应该抛异常
        asyncio.run(_notify_push_configs(1, mock_response, mock_db))

    def test_feishu_failure_does_not_raise(self):
        from app.services.form_service import _notify_push_configs
        from app.models.form_push_config import FormPushConfig

        mock_db = MagicMock()
        mock_config = MagicMock(spec=FormPushConfig)
        mock_config.channel_type = "feishu"
        mock_config.webhook_url = "https://open.feishu.cn/open-apis/bot/v2/hook/test"
        mock_config.secret = None
        mock_config.id = 1

        mock_form = MagicMock()
        mock_form.title = "测试表单"
        mock_form.id = 1

        mock_db.query.return_value.filter.return_value.all.return_value = [mock_config]
        mock_db.get.return_value = mock_form

        mock_response = MagicMock()
        mock_response.answers = {}
        mock_response.id = 1

        with patch("app.services.form_service._send_feishu", side_effect=Exception("网络错误")):
            # 不应该抛异常（推送失败不阻塞）
            asyncio.run(_notify_push_configs(1, mock_response, mock_db))
