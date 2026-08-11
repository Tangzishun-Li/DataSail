"""L4 Webhook 触发限流：per-token 60/min（config WEBHOOK_RATE_PER_MINUTE 可覆盖）。

覆盖：
- 突发超限：第 N+1 次 429 + Retry-After 响应头 + {detail, retry_after} 响应体
- 429 不产生运行记录、不写投递日志（触发执行前拦截）
- 不同 token 限流互相独立
- 某 token 429 后，其它正常 token 仍可用（且该 token 持续 429）
- 配置覆盖：默认 60（与 API Key 一致）/ 环境变量解析 / 0 = 不限流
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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client, token: str) -> int:
    """成功流程：constant → output（count=2），引擎执行快、无外部依赖。"""
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _set_rate_limit(monkeypatch, limit: int) -> None:
    """把端点读的 settings.webhook_rate_per_minute 降到小值（避免等真实 60 次）。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod.settings, "webhook_rate_per_minute", limit)


# ============ 突发超限：429 + Retry-After ============

def test_webhook_rate_limit_burst_429(client, monkeypatch):
    """限额 3：前 3 次 200，第 4 次 429 + Retry-After 头 + {detail, retry_after} 体。"""
    _set_rate_limit(monkeypatch, 3)
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    for _ in range(3):
        r = client.post(url, json={})
        assert r.status_code == 200, r.text

    r = client.post(url, json={})
    assert r.status_code == 429, r.text
    body = r.json()
    assert body["detail"] == "请求过于频繁，触发限流"
    retry_after = body["retry_after"]
    assert isinstance(retry_after, int) and 1 <= retry_after <= 60
    assert r.headers.get("Retry-After") == str(retry_after)


def test_webhook_rate_limit_429_no_run_no_delivery(client, monkeypatch):
    """429 在触发执行前拦截：不产生运行记录、不写投递日志、无站内通知。"""
    _set_rate_limit(monkeypatch, 3)
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    for _ in range(3):
        assert client.post(url, json={}).status_code == 200
    assert client.post(url, json={}).status_code == 429

    # 运行历史只有 3 条成功（限流那次没进历史）
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.status_code == 200
    runs = [x for x in r.json()["items"] if x["flow_id"] == flow_id]
    assert len(runs) == 3
    assert all(x["status"] == "ok" for x in runs)

    # 投递日志也只有 3 条（成功各 1 次尝试）
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()["items"]) == 3

    # 无 run_failed 站内通知
    r = client.get("/api/notifications", headers=_auth(token))
    assert all(n["kind"] != "run_failed" for n in r.json()["items"])


# ============ 不同 token 互相独立 ============

def test_webhook_rate_limit_tokens_independent(client, monkeypatch):
    """token A 超限后，token B 额度不受影响；A 仍持续 429（窗口未重置）。"""
    _set_rate_limit(monkeypatch, 2)
    token = _login(client)

    flow_a = _make_flow(client, token)
    url_a = _make_webhook(client, token, flow_a)
    flow_b = _make_flow(client, token)
    url_b = _make_webhook(client, token, flow_b)

    assert client.post(url_a, json={}).status_code == 200
    assert client.post(url_a, json={}).status_code == 200
    assert client.post(url_a, json={}).status_code == 429  # A 超限

    # B 独立计数：A 的超出不占 B 的额度，B 仍有自己完整的 2 次
    assert client.post(url_b, json={}).status_code == 200
    assert client.post(url_b, json={}).status_code == 200
    assert client.post(url_b, json={}).status_code == 429  # B 自己的第 3 次

    # A 仍被限（同一窗口内持续 429，不因 B 的调用而恢复）
    assert client.post(url_a, json={}).status_code == 429

    # 运行历史：A 2 条、B 2 条（各自只有额度内成功）
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.status_code == 200
    by_flow: dict[int, int] = {}
    for x in r.json()["items"]:
        by_flow[x["flow_id"]] = by_flow.get(x["flow_id"], 0) + 1
    assert by_flow[flow_a] == 2
    assert by_flow[flow_b] == 2


def test_webhook_rate_limit_other_token_usable_after_429(client, monkeypatch):
    """A 429 后新建的 token B 立即可用（限流按 token 隔离，不按流程/全局）。"""
    _set_rate_limit(monkeypatch, 1)
    token = _login(client)

    flow_a = _make_flow(client, token)
    url_a = _make_webhook(client, token, flow_a)
    assert client.post(url_a, json={}).status_code == 200
    assert client.post(url_a, json={}).status_code == 429

    # 同一流程换个新 webhook token（生成即替换旧 URL）→ 新 token 从零计数
    r = client.post(f"/api/flows/{flow_a}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    url_b = r.json()["url"]
    assert client.post(url_b, json={}).status_code == 200


# ============ 配置覆盖 ============

def test_webhook_rate_limit_default_matches_api_key():
    """默认 60 次/分钟，与 API Key 默认 rate_limit_per_minute 一致。"""
    from app.config import settings
    from app.models import ApiKey

    assert settings.webhook_rate_per_minute == 60
    col = ApiKey.__table__.c.rate_limit_per_minute
    assert col.default.arg == 60


def test_webhook_rate_limit_env_override(monkeypatch):
    """DATASAIL_WEBHOOK_RATE_PER_MINUTE 环境变量可覆盖默认值。"""
    monkeypatch.setenv("DATASAIL_WEBHOOK_RATE_PER_MINUTE", "3")
    from app.config import Settings

    assert Settings().webhook_rate_per_minute == 3


def test_webhook_rate_limit_zero_disables(client, monkeypatch):
    """WEBHOOK_RATE_PER_MINUTE=0 → 不限流（check_rate_limit 语义：<=0 放行）。"""
    _set_rate_limit(monkeypatch, 0)
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    for _ in range(5):
        r = client.post(url, json={})
        assert r.status_code == 200, r.text
