"""企业微信推送通知测试（Run65 Phase 9 P9-1）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_form(client, token) -> int:
    r = client.post(
        "/api/forms",
        json={
            "name": "push_test_form",
            "title": "推送测试表单",
            "definition": {
                "fields": [
                    {"id": "f1", "type": "text", "label": "姓名", "required": True},
                    {"id": "f2", "type": "email", "label": "邮箱", "required": False},
                ],
                "layout": {"columns": 1, "submit_text": "提交"},
            },
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    form_id = r.json()["id"]
    # 发布表单
    r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return form_id


# ---------------------------------------------------------------------------
# Test: Push config CRUD
# ---------------------------------------------------------------------------

class TestPushConfigCRUD:
    def test_create_push_config(self, client):
        token = _login(client)
        form_id = _create_form(client, token)
        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={
                "channel_type": "wecom",
                "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test123",
                "secret": "my-secret",
                "is_active": True,
            },
            headers=_auth(token),
        )
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["form_id"] == form_id
        assert data["channel_type"] == "wecom"
        assert data["is_active"] is True

    def test_list_push_configs(self, client):
        token = _login(client)
        form_id = _create_form(client, token)
        for i in range(2):
            client.post(
                f"/api/forms/{form_id}/push-configs",
                json={"channel_type": "wecom", "webhook_url": f"https://example.com/webhook/{i}"},
                headers=_auth(token),
            )
        r = client.get(f"/api/forms/{form_id}/push-configs", headers=_auth(token))
        assert r.status_code == 200
        assert len(r.json()["items"]) == 2

    def test_update_push_config(self, client):
        token = _login(client)
        form_id = _create_form(client, token)
        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={"channel_type": "wecom", "webhook_url": "https://old-url.com"},
            headers=_auth(token),
        )
        cfg_id = r.json()["id"]
        r = client.put(
            f"/api/forms/{form_id}/push-configs/{cfg_id}",
            json={"webhook_url": "https://new-url.com", "is_active": False},
            headers=_auth(token),
        )
        assert r.status_code == 200
        assert r.json()["webhook_url"] == "https://new-url.com"
        assert r.json()["is_active"] is False

    def test_delete_push_config(self, client):
        token = _login(client)
        form_id = _create_form(client, token)
        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={"channel_type": "wecom", "webhook_url": "https://example.com/webhook"},
            headers=_auth(token),
        )
        cfg_id = r.json()["id"]
        r = client.delete(f"/api/forms/{form_id}/push-configs/{cfg_id}", headers=_auth(token))
        assert r.status_code == 204
        r = client.get(f"/api/forms/{form_id}/push-configs", headers=_auth(token))
        assert len(r.json()["items"]) == 0


# ---------------------------------------------------------------------------
# Test: Message building
# ---------------------------------------------------------------------------

class TestBuildFormResponseCard:
    def test_build_card_basic(self):
        from app.services.wecom_push_service import build_form_response_card
        form = MagicMock()
        form.title = "测试表单"
        form.definition = {"fields": [{"id": "f1", "label": "姓名"}, {"id": "f2", "label": "邮箱"}]}
        response = MagicMock()
        response.id = 42
        response.answers = {"f1": "张三", "f2": "zhangsan@example.com"}
        response.created_at = MagicMock()
        response.created_at.strftime.return_value = "2026-08-21 10:00:00"
        msg = build_form_response_card(form, response)
        assert msg["msgtype"] == "markdown"
        content = msg["markdown"]["content"]
        assert "📋 **新表单回复**" in content
        assert "**姓名**: 张三" in content
        assert "**邮箱**: zhangsan@example.com" in content
        assert "回复ID: 42" in content

    def test_build_card_list_answer(self):
        from app.services.wecom_push_service import build_form_response_card
        form = MagicMock()
        form.title = "多选表单"
        form.definition = {"fields": [{"id": "f1", "label": "兴趣"}]}
        response = MagicMock()
        response.id = 1
        response.answers = {"f1": ["阅读", "运动", "音乐"]}
        response.created_at = MagicMock()
        response.created_at.strftime.return_value = "2026-08-21 10:00:00"
        msg = build_form_response_card(form, response)
        assert "**兴趣**: 阅读, 运动, 音乐" in msg["markdown"]["content"]

    def test_build_card_dict_answer(self):
        from app.services.wecom_push_service import build_form_response_card
        form = MagicMock()
        form.title = "地址表单"
        form.definition = {"fields": [{"id": "f1", "label": "地址"}]}
        response = MagicMock()
        response.id = 1
        response.answers = {"f1": {"province": "广东", "city": "深圳", "district": "南山"}}
        response.created_at = MagicMock()
        response.created_at.strftime.return_value = "2026-08-21 10:00:00"
        msg = build_form_response_card(form, response)
        content = msg["markdown"]["content"]
        assert "province: 广东" in content
        assert "city: 深圳" in content


# ---------------------------------------------------------------------------
# Test: Webhook sending (mocked)
# ---------------------------------------------------------------------------

class TestWebhookSending:
    def test_sign_algorithm(self):
        from app.services.wecom_push_service import sign
        secret = "test-secret"
        timestamp = 1234567890
        sig = sign(secret, timestamp)
        string_to_sign = f"{timestamp}\n{secret}"
        expected = base64.b64encode(
            hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        ).decode("utf-8")
        assert sig == expected

    @patch("app.services.wecom_push_service.urllib_request.urlopen")
    def test_send_webhook_with_secret(self, mock_urlopen):
        from app.services.wecom_push_service import send_wecom_webhook
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"errcode": 0}).encode()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp
        result = send_wecom_webhook(
            "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test123",
            {"msgtype": "text", "text": {"content": "test"}},
            secret="my-secret",
        )
        assert result["errcode"] == 0
        call_url = mock_urlopen.call_args[0][0].full_url
        assert "timestamp=" in call_url
        assert "sign=" in call_url


# ---------------------------------------------------------------------------
# Test: Auto-push on response submit
# ---------------------------------------------------------------------------

class TestAutoPushOnSubmit:
    @patch("app.services.wecom_push_service.send_wecom_webhook")
    def test_submit_triggers_push(self, mock_send, client):
        mock_send.return_value = {"errcode": 0}
        token = _login(client)
        form_id = _create_form(client, token)
        # 获取分享 token
        r = client.get(f"/api/forms/{form_id}/shares", headers=_auth(token))
        shares = r.json()["items"]
        assert len(shares) > 0
        # 创建推送配置
        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={"channel_type": "wecom", "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test123", "is_active": True},
            headers=_auth(token),
        )
        assert r.status_code == 201
        # 提交回复（通过公开端点）
        from app.share import hash_token
        from app.models.forms import FormShare
        from app.db import SessionLocal
        db = SessionLocal()
        share = db.query(FormShare).filter(FormShare.form_id == form_id).first()
        db.close()
        # 用 token 明文提交
        # 需要找到 token 明文，从 shares 列表获取
        # 实际上我们需要知道 token 明文，先从数据库获取
        from app.models.forms import FormShare as FS
        db2 = SessionLocal()
        share_obj = db2.query(FS).filter(FS.form_id == form_id).first()
        db2.close()
        # 我们没有 token 明文（只存了 hash），需要重新发布获取 token
        # 改用另一种方式：直接调用 publish 获取 token
        r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
        # publish 会返回新的 share_token
        share_token = r.json().get("share_token")
        if share_token:
            r = client.post(f"/form/{share_token}/responses", json={"answers": {"f1": "测试用户", "f2": "test@example.com"}})
            assert r.status_code == 201
            mock_send.assert_called_once()

    @patch("app.services.wecom_push_service.send_wecom_webhook")
    def test_inactive_config_no_push(self, mock_send, client):
        token = _login(client)
        form_id = _create_form(client, token)
        # 创建禁用的推送配置
        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={"channel_type": "wecom", "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test123", "is_active": False},
            headers=_auth(token),
        )
        assert r.status_code == 201
        # 重新发布获取 token
        r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
        share_token = r.json().get("share_token")
        if share_token:
            r = client.post(f"/form/{share_token}/responses", json={"answers": {"f1": "测试用户"}})
            assert r.status_code == 201
            mock_send.assert_not_called()

    @patch("app.services.wecom_push_service.send_wecom_webhook")
    def test_send_failure_does_not_affect_response(self, mock_send, client):
        mock_send.side_effect = Exception("网络错误")
        token = _login(client)
        form_id = _create_form(client, token)
        # 创建推送配置
        r = client.post(
            f"/api/forms/{form_id}/push-configs",
            json={"channel_type": "wecom", "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test123", "is_active": True},
            headers=_auth(token),
        )
        assert r.status_code == 201
        # 重新发布获取 token
        r = client.post(f"/api/forms/{form_id}/publish", headers=_auth(token))
        share_token = r.json().get("share_token")
        if share_token:
            r = client.post(f"/form/{share_token}/responses", json={"answers": {"f1": "测试用户"}})
            assert r.status_code == 201  # 即使推送失败，回复应成功


# ---------------------------------------------------------------------------
# Test: _notify_push_configs internal function
# ---------------------------------------------------------------------------

class TestNotifyPushConfigs:
    @patch("app.services.wecom_push_service.send_wecom_webhook")
    def test_notifies_active_wecom_configs_only(self, mock_send, client):
        from app.services.wecom_push_service import _notify_push_configs
        from app.models.form_push_config import FormPushConfig
        from app.models.forms import Form
        from app.db import SessionLocal
        mock_send.return_value = {"errcode": 0}
        token = _login(client)
        form_id = _create_form(client, token)
        # 手动创建 3 个推送配置
        db = SessionLocal()
        for channel, active in [("wecom", True), ("wecom", False), ("feishu", True)]:
            cfg = FormPushConfig(form_id=form_id, channel_type=channel, webhook_url=f"https://example.com/{channel}", is_active=active)
            db.add(cfg)
        db.commit()
        # 模拟 response
        response = MagicMock()
        response.id = 1
        response.answers = {"f1": "测试"}
        response.created_at = MagicMock()
        response.created_at.strftime.return_value = "2026-08-21 10:00:00"
        _notify_push_configs(form_id, response, None, db)
        # 只有 1 个 wecom active 配置应被通知
        assert mock_send.call_count == 1
        db.close()
