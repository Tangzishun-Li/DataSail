"""P3 公开触发端点请求体上限（413 保护 + 可配置上限，DoS 防护基本盘）。

覆盖：
- API Key 开放端口（POST /api/open/{flow_id}/{version}）：超限 413 + detail 含上限；边界内正常执行
- Webhook 触发（POST /api/webhook/{token}）：超限 413（Content-Length 头路径）
- Content-Length 缺失（chunked）时用已解析 body 大小兜底
- 配置 0 = 不限（隔离环境变量 + monkeypatch settings）
- 环境变量 DATASAIL_MAX_TRIGGER_BODY_BYTES 可调
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

LIMIT = 1024 * 1024  # 默认 1MB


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
    """constant → output（count=2），不依赖外部数据源。"""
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


def _publish_and_key(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["key"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _big_params(extra: int = 10) -> dict:
    return {"pad": "x" * (LIMIT + extra)}


# ============ API Key 开放端口：超限 413 / 边界内 200 ============

def test_open_api_413_when_body_over_limit(client):
    """POST 请求体超 1MB → 413，detail 说明上限；不执行流程、不写运行历史。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    raw_key = _publish_and_key(client, token, flow_id)

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json=_big_params(),
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 413, r.text
    detail = r.json()["detail"]
    assert "上限" in detail
    assert str(LIMIT) in detail

    # 未执行：无 ok 运行记录
    r = client.get("/api/runs", headers=_auth(token))
    assert r.json()["total"] == 0


def test_open_api_within_limit_runs_normally(client):
    """接近但不超过 1MB（~900KB）→ 200，流程正常执行。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    raw_key = _publish_and_key(client, token, flow_id)

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"pad": "x" * (LIMIT - 100 * 1024)},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["count"] == 2


# ============ Webhook 触发：超限 413 ============

def test_webhook_413_when_body_over_limit(client):
    """Webhook 触发超 1MB → 413（Content-Length 头路径），且不产生投递日志。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    r = client.post(url, json=_big_params())
    assert r.status_code == 413, r.text
    detail = r.json()["detail"]
    assert "上限" in detail
    assert str(LIMIT) in detail

    # 413 不落投递日志（拒绝发生在任何投递尝试之前）
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_webhook_within_limit_runs_normally(client):
    """Webhook 小 body → 200 正常执行。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    r = client.post(url, json={"pad": "x" * 100})
    assert r.status_code == 200, r.text
    assert r.json()["output"]["count"] == 2


# ============ Content-Length 缺失（chunked）兜底 ============

class _StubRequest:
    """仅暴露 .headers 的请求替身：无 Content-Length 头，模拟 chunked 请求。"""

    def __init__(self, headers=None):
        self.headers = headers or {}


def test_content_length_missing_falls_back_to_body_size():
    """无 Content-Length 头时用已解析 body 大小兜底：超限 413、小 body 放行。"""
    from app.routers.deps import check_trigger_body

    with pytest.raises(HTTPException) as ei:
        check_trigger_body(_StubRequest(), _big_params())
    assert ei.value.status_code == 413
    assert "上限" in ei.value.detail
    assert str(LIMIT) in ei.value.detail

    # 小 body 不抛
    check_trigger_body(_StubRequest(), {"pad": "x" * 100})
    # 有 Content-Length 头且超限：头路径即拒绝（body 未解析也可拒）
    with pytest.raises(HTTPException) as ei:
        check_trigger_body(_StubRequest({"content-length": str(LIMIT + 1)}), None)
    assert ei.value.status_code == 413


# ============ 配置 0 = 不限 ============

def test_limit_zero_unlimited(client, monkeypatch):
    """DATASAIL_MAX_TRIGGER_BODY_BYTES=0（monkeypatch settings）→ 超大 body 照常执行。"""
    from app.config import settings

    monkeypatch.setattr(settings, "max_trigger_body_bytes", 0)

    token = _login(client)
    flow_id = _make_flow(client, token)
    raw_key = _publish_and_key(client, token, flow_id)

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json=_big_params(extra=2 * LIMIT),
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["count"] == 2


def test_config_env_override(monkeypatch):
    """环境变量 DATASAIL_MAX_TRIGGER_BODY_BYTES 可调（隔离环境变量，不影响模块级 settings）。"""
    from app.config import Settings

    monkeypatch.setenv("DATASAIL_MAX_TRIGGER_BODY_BYTES", "0")
    assert Settings().max_trigger_body_bytes == 0

    monkeypatch.setenv("DATASAIL_MAX_TRIGGER_BODY_BYTES", "2097152")
    assert Settings().max_trigger_body_bytes == 2 * 1024 * 1024
