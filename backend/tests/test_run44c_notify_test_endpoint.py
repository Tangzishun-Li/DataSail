"""Run44-C：通知渠道「发送测试通知」端点（POST /api/notifications/test）。

覆盖验收逐条：
- 已配置渠道成功：通用 Webhook 配置后 POST /test → 200，逐渠道结果
  {channel, name, status, error}，配置通道 ok、未配置通道 skipped；消息体与
  真实失败通知同构（app=DataSail / kind=test / title / body 含时间戳与来源 /
  time），投递走 notify._post_channel 同一路径（monkeypatch _post_webhook 捕获）；
- 渠道配置缺失跳过：仅配企微 → 企微 ok、其余 skipped，企微走 text 官方格式；
- 未配置返回提示：无任何通道 → 200 + {channels: [], note: '未配置渠道'} 零调用；
- 推送失败：URL 指向不可达 → status=error 且 error 含原因；不落站内通知；
- 鉴权 401：未带 token → 401；
- 审计留痕：成功推送后 audit-logs 出现 action=test / resource=alert_config。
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
def webhook_capture(monkeypatch):
    """替换 notify._post_webhook 为记录器：断言「投没投、投给谁、带什么」。

    与真实失败通知共用 _post_channel 投递路径——捕获点即真实出网点。
    fail.example 主机名模拟投递失败：返回 502 响应（非 2xx 即失败，与
    真实网关 502 / 企微钉钉 4xx 错误码同型）。
    """
    from app import notify

    calls: list[tuple[str, dict]] = []

    class _Resp:
        def __init__(self, code: int):
            self.status_code = code

    def _rec(url: str, payload: dict) -> _Resp:
        if "fail.example" in url:
            return _Resp(502)
        calls.append((url, payload))
        return _Resp(200)

    monkeypatch.setattr(notify, "_post_webhook", _rec)
    return calls


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable(client, token, **urls) -> None:
    r = client.patch("/api/admin/alert-config", json=urls, headers=_auth(token))
    assert r.status_code == 200, r.text


def _by_channel(body: dict) -> dict[str, dict]:
    return {c["channel"]: c for c in body["channels"]}


# ---------------- 1) 已配置渠道成功 + 未配置渠道 skipped + 消息体同构 ----------------

def test_configured_channel_ok_skips_missing(client, webhook_capture):
    token = _login(client)
    _enable(client, token, alert_webhook_url="https://hooks.example.com/run44c")

    r = client.post("/api/notifications/test", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert "note" not in body
    by = _by_channel(body)
    assert len(by) == 4
    assert by["alert_webhook_url"]["status"] == "ok"
    assert by["alert_webhook_url"]["error"] is None
    assert by["alert_wecom_webhook_url"]["status"] == "skipped"
    assert by["alert_dingtalk_webhook_url"]["status"] == "skipped"
    assert by["alert_feishu_webhook_url"]["status"] == "skipped"
    # 名称回显（前端 toast 用中文名）
    assert by["alert_webhook_url"]["name"] == "通用 Webhook"

    # 只投了配置的通道；消息体与真实失败通知同构（同一 _post_channel）
    assert len(webhook_capture) == 1
    url, payload = webhook_capture[0]
    assert url == "https://hooks.example.com/run44c"
    assert payload["app"] == "DataSail"
    assert payload["kind"] == "test"
    assert payload["title"] == "DataSail 测试通知"
    assert "配置验证" in payload["body"] and "设置页" in payload["body"]
    assert payload["detail"] == {"kind": "test", "source": "settings-page"}
    assert payload["time"]

    # 不落站内通知（测试消息不污染通知列表 / 未读红点）
    r2 = client.get("/api/notifications", headers=_auth(token))
    assert r2.status_code == 200
    assert r2.json()["items"] == []


def test_partial_config_wecom_text_format(client, webhook_capture):
    token = _login(client)
    _enable(client, token, alert_wecom_webhook_url="https://qyapi.weixin.qq.com/hook?key=tok")

    r = client.post("/api/notifications/test", headers=_auth(token))
    assert r.status_code == 200
    by = _by_channel(r.json())
    assert by["alert_wecom_webhook_url"]["status"] == "ok"
    assert by["alert_webhook_url"]["status"] == "skipped"
    assert by["alert_dingtalk_webhook_url"]["status"] == "skipped"
    assert by["alert_feishu_webhook_url"]["status"] == "skipped"

    # 企微走官方 text 格式（与真实失败通知一致）
    assert len(webhook_capture) == 1
    url, payload = webhook_capture[0]
    assert url == "https://qyapi.weixin.qq.com/hook?key=tok"
    assert payload["msgtype"] == "text"
    assert "测试通知" in payload["text"]["content"]
    assert "配置验证" in payload["text"]["content"]


def test_feishu_channel_official_payload(client, webhook_capture):
    """Run47-A：仅配飞书 → 测试通知走飞书官方 text 格式（msg_type/content 键名与企微/钉钉不同）。"""
    token = _login(client)
    _enable(client, token, alert_feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/fs-test")

    r = client.post("/api/notifications/test", headers=_auth(token))
    assert r.status_code == 200
    by = _by_channel(r.json())
    assert by["alert_feishu_webhook_url"]["status"] == "ok"
    assert by["alert_feishu_webhook_url"]["error"] is None
    assert by["alert_feishu_webhook_url"]["name"] == "飞书机器人"
    assert by["alert_webhook_url"]["status"] == "skipped"

    # 飞书官方 text 消息结构：{msg_type:"text", content:{text:...}}（下划线键名）
    assert len(webhook_capture) == 1
    url, payload = webhook_capture[0]
    assert url == "https://open.feishu.cn/open-apis/bot/v2/hook/fs-test"
    assert set(payload.keys()) == {"msg_type", "content"}
    assert payload["msg_type"] == "text"
    assert "测试通知" in payload["content"]["text"]
    assert "配置验证" in payload["content"]["text"]


# ---------------- 2) 未配置任何渠道：200 + note，零调用 ----------------

def test_no_channels_returns_note(client, webhook_capture):
    token = _login(client)
    r = client.post("/api/notifications/test", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"channels": [], "note": "未配置渠道"}
    assert webhook_capture == []


# ---------------- 3) 推送失败：status=error 且 error 含原因，不落站内通知 ----------------

def test_failed_channel_reports_error(client, webhook_capture):
    token = _login(client)
    _enable(client, token, alert_webhook_url="https://fail.example/hook")

    r = client.post("/api/notifications/test", headers=_auth(token))
    assert r.status_code == 200
    by = _by_channel(r.json())
    assert by["alert_webhook_url"]["status"] == "error"
    assert by["alert_webhook_url"]["error"] and "HTTP 502" in by["alert_webhook_url"]["error"]
    assert by["alert_wecom_webhook_url"]["status"] == "skipped"

    r2 = client.get("/api/notifications", headers=_auth(token))
    assert r2.json()["items"] == []


# ---------------- 4) 鉴权 401 ----------------

def test_requires_login(client):
    r = client.post("/api/notifications/test")
    assert r.status_code == 401


# ---------------- 5) 审计留痕（可选验收项，落地为 action=test / alert_config） ----------------

def test_writes_audit(client, webhook_capture):
    token = _login(client)
    _enable(client, token, alert_webhook_url="https://hooks.example.com/run44c-audit")

    r = client.post("/api/notifications/test", headers=_auth(token))
    assert r.status_code == 200
    assert _by_channel(r.json())["alert_webhook_url"]["status"] == "ok"

    r = client.get("/api/admin/audit-logs?action=test", headers=_auth(token))
    assert r.status_code == 200
    rows = r.json()["items"]
    assert any(
        row["action"] == "test" and row["resource_type"] == "alert_config"
        and row["detail"].get("channels", {}).get("alert_webhook_url") == "ok"
        for row in rows
    ), rows[:3]
