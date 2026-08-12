"""Q1 外部告警推送：通道配置解析 / 推送格式 / 失败降级 / 去重跟随 / 管理端配置端点。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_notifications 同款）。"""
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


def _db():
    from app import db as db_module

    return db_module.SessionLocal()


def _make_schedule(db):
    """建一条带归属的 FlowSchedule，返回 (schedule, flow)。"""
    from app.models import Flow, FlowSchedule, User

    admin = db.query(User).filter(User.username == "admin").one()
    flow = Flow(name="对账流程", dsl={"nodes": [], "edges": []}, owner_id=admin.id)
    db.add(flow)
    db.flush()
    s = FlowSchedule(name="每日对账", flow_id=flow.id, version="v1", cron="0 9 * * *", owner_id=admin.id)
    db.add(s)
    db.flush()
    return s, flow


@pytest.fixture()
def recorder(monkeypatch):
    """替换 notify._post_webhook 为记录器：断言「发了几次、发往哪、发了什么」。"""
    from app import notify

    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(notify, "_post_webhook", lambda url, payload: calls.append((url, payload)))
    return calls


# ---------------- 1) 未配置 = 零调用 ----------------

def test_no_channels_configured_zero_push(client, recorder):
    """未配置任何通道时，失败通知只写站内、零外部调用。"""
    from app import notify

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()
    assert recorder == []  # 断言不发

    from app.models import Notification

    with _db() as db:
        assert db.query(Notification).filter(Notification.kind == "schedule_failed").count() == 1


# ---------------- 2) 通用 Webhook：schedule_failed 触发 + payload 含流程名/错误 ----------------

def test_generic_webhook_payload_contains_flow_and_error(client, recorder):
    """配置通用 URL 后 schedule_failed 推送：payload 含 kind/title/body 且正文含流程名与错误摘要。"""
    from app import notify

    with _db() as db:
        from app.models import AppSetting

        db.add(AppSetting(key="alert_webhook_url", value="https://hooks.example.com/generic/abc"))
        db.commit()

    with _db() as db:
        s, flow = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "数据库连接超时: timeout")
        db.commit()

    assert len(recorder) == 1
    url, payload = recorder[0]
    assert url == "https://hooks.example.com/generic/abc"
    assert payload["app"] == "DataSail"
    assert payload["kind"] == "schedule_failed"
    assert "每日对账" in payload["title"]
    assert "对账流程" in payload["body"] and "数据库连接超时" in payload["body"]
    assert payload["detail"]["flow_id"] == flow.id and payload["detail"]["schedule_id"] == s.id


# ---------------- 3) 企微 / 钉钉官方 text 格式 ----------------

def test_wecom_dingtalk_official_text_format(client, recorder):
    """企微/钉钉按官方 {msgtype:text,text:{content}} 推送，content 含标题与正文。"""
    from app import notify

    with _db() as db:
        from app.models import AppSetting

        db.add_all(
            [
                AppSetting(key="alert_wecom_webhook_url", value="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=wx123"),
                AppSetting(key="alert_dingtalk_webhook_url", value="https://oapi.dingtalk.com/robot/send?access_token=dt456"),
            ]
        )
        db.commit()

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()

    assert len(recorder) == 2
    for url, payload in recorder:
        assert set(payload.keys()) == {"msgtype", "text"}  # 官方 text 消息结构
        assert payload["msgtype"] == "text"
        assert "每日对账" in payload["text"]["content"] and "boom" in payload["text"]["content"]
    assert recorder[0][0].startswith("https://qyapi.weixin.qq.com")
    assert recorder[1][0].startswith("https://oapi.dingtalk.com")


# ---------------- 3b) 飞书官方 text 格式（msg_type/content 与企微/钉钉不同） ----------------

def test_feishu_official_text_format(client, recorder):
    """飞书自定义机器人按官方 {msg_type:text,content:{text}} 推送（键名与企微/钉钉不同，
    见 open.feishu.cn「自定义机器人 → 发送文本消息」），content 含标题与正文。"""
    from app import notify

    with _db() as db:
        from app.models import AppSetting

        db.add(
            AppSetting(
                key="alert_feishu_webhook_url",
                value="https://open.feishu.cn/open-apis/bot/v2/hook/fs123",
            )
        )
        db.commit()

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()

    assert len(recorder) == 1
    url, payload = recorder[0]
    assert url == "https://open.feishu.cn/open-apis/bot/v2/hook/fs123"
    assert set(payload.keys()) == {"msg_type", "content"}  # 飞书官方 text 消息结构
    assert payload["msg_type"] == "text"
    assert "每日对账" in payload["content"]["text"] and "boom" in payload["content"]["text"]
    assert "kind=schedule_failed" in payload["content"]["text"]  # detail 拼进正文


def test_feishu_not_configured_no_extra_request(client, recorder):
    """未配置飞书 URL：零额外请求（仅配置的通用通道发一条），与现状行为完全一致。"""
    from app import notify

    with _db() as db:
        from app.models import AppSetting

        db.add(AppSetting(key="alert_webhook_url", value="https://hooks.example.com/generic/abc"))
        db.commit()

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()

    assert len(recorder) == 1
    assert recorder[0][0] == "https://hooks.example.com/generic/abc"


# ---------------- 4) 推送失败不阻断主流程 ----------------

def test_push_failure_does_not_break_main_flow(client, monkeypatch):
    """通道返回 500 / 抛异常：仅 warning，通知照常写入，异常不外泄。"""
    from app import notify

    def boom(url, payload):
        raise RuntimeError("webhook 500")

    monkeypatch.setattr(notify, "_post_webhook", boom)

    with _db() as db:
        from app.models import AppSetting

        db.add(AppSetting(key="alert_webhook_url", value="https://hooks.example.com/broken"))
        db.commit()

    from app.models import Notification

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")  # 不抛异常
        db.commit()
        assert db.query(Notification).filter(Notification.kind == "schedule_failed").count() == 1


# ---------------- 5) 推送频率跟随去重窗口 ----------------

def test_push_follows_dedupe_window(client, recorder):
    """同任务 1 小时内重复失败：只推送一次（去重在写入前，仅新通知触发推送）。"""
    from app import notify

    with _db() as db:
        from app.models import AppSetting

        db.add(AppSetting(key="alert_webhook_url", value="https://hooks.example.com/g"))
        db.commit()

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "first")
        notify.notify_schedule_failed(db, s, "second")  # 1h 内去重
        db.commit()

    assert len(recorder) == 1


# ---------------- 6) env 默认值 + DB 覆盖优先级 ----------------

def test_env_default_and_db_override(client, recorder, monkeypatch):
    """env（DATASAIL_ALERT_*）生效；DB 行存在时 DB 值优先。"""
    from app import config
    from app import notify

    monkeypatch.setattr(config.settings, "alert_webhook_url", "https://env.example.com/hook")

    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()
    assert [u for u, _ in recorder] == ["https://env.example.com/hook"]

    # DB 覆盖
    recorder.clear()
    with _db() as db:
        from app.models import AppSetting

        db.add(AppSetting(key="alert_webhook_url", value="https://db.example.com/hook"))
        db.commit()
    with _db() as db:
        s, _ = _make_schedule(db)  # 新任务（不同 schedule_id，绕过 1h 去重）
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()
    assert [u for u, _ in recorder] == ["https://db.example.com/hook"]

    # 清空 DB 行 → 回落 env
    recorder.clear()
    with _db() as db:
        from app.models import AppSetting

        db.delete(db.query(AppSetting).filter(AppSetting.key == "alert_webhook_url").one())
        db.commit()
    with _db() as db:
        s, _ = _make_schedule(db)
        notify.notify_schedule_failed(db, s, "boom")
        db.commit()
    assert [u for u, _ in recorder] == ["https://env.example.com/hook"]


# ---------------- 7) 管理端配置端点：权限 / 读写 / 脱敏 / 审计 ----------------

def test_admin_alert_config_endpoint_permissions_and_roundtrip(client):
    """非管理员 403；管理员 GET 空配置；PATCH 保存后 GET 脱敏回显；清空回落；审计留痕。"""
    token = _login(client)
    headers = _auth(token)

    # 建普通用户 B → 403
    r = client.post("/api/users", json={"username": "bob", "password": "bob12345"}, headers=headers)
    assert r.status_code == 201, r.text
    b_token = client.post("/api/auth/login", json={"username": "bob", "password": "bob12345"}).json()["access_token"]
    assert client.get("/api/admin/alert-config", headers=_auth(b_token)).status_code == 403
    assert (
        client.patch("/api/admin/alert-config", headers=_auth(b_token), json={"alert_webhook_url": "https://x/y"})
    ).status_code == 403

    # 初始：全未配置
    r = client.get("/api/admin/alert-config", headers=headers)
    assert r.status_code == 200
    assert all(not v["configured"] for v in r.json().values())

    # 保存通用 + 企微 → 回显脱敏（不泄露 query token）
    r = client.patch(
        "/api/admin/alert-config",
        headers=headers,
        json={
            "alert_webhook_url": "https://hooks.example.com/g/secret-path",
            "alert_wecom_webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=wxtoken12345",
            "alert_feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/fstoken67890",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["alert_webhook_url"]["configured"] is True
    assert "secret-path" not in body["alert_webhook_url"]["masked"]  # 路径尾部被掩盖
    assert "wxtoken12345" not in body["alert_wecom_webhook_url"]["masked"]
    assert body["alert_wecom_webhook_url"]["masked"].startswith("https://qyapi.weixin.qq.com")
    assert "fstoken67890" not in body["alert_feishu_webhook_url"]["masked"]  # 飞书 hook token 亦脱敏
    assert body["alert_feishu_webhook_url"]["masked"].startswith("https://open.feishu.cn")
    assert body["alert_dingtalk_webhook_url"]["configured"] is False

    # 非 http(s) 开头 → 422
    r = client.patch("/api/admin/alert-config", headers=headers, json={"alert_webhook_url": "ftp://x"})
    assert r.status_code == 422

    # 清空通用通道（空串）→ 恢复未配置
    r = client.patch("/api/admin/alert-config", headers=headers, json={"alert_webhook_url": ""})
    assert r.status_code == 200
    assert r.json()["alert_webhook_url"]["configured"] is False
    assert r.json()["alert_wecom_webhook_url"]["configured"] is True

    # 审计留痕：update + alert_config，detail 只含脱敏值不含明文
    from app.models import AuditLog

    with _db() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "alert_config")
            .order_by(AuditLog.id)
            .all()
        )
        assert len(rows) >= 2
        assert rows[-1].action == "update"
        detail = rows[-1].detail
        assert "wxtoken12345" not in str(detail) and "secret-path" not in str(detail)
        assert "alert_webhook_url" in detail["channels"]
