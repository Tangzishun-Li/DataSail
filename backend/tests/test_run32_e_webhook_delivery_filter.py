"""Run32-E 投递日志状态筛选：GET /api/flows/{id}/webhook/deliveries?status=success|failed。

覆盖（对照验收清单 ①④）：
- status=failed 只返回失败投递且 total 正确（与 offset/limit 叠加）；
- status=success 只返回成功投递（成功项 response_snippet 为空串、response_status=200）；
- 不传 status 行为不变（全部，total=全量）；
- _delivery_row 完整透出 response_status / response_snippet（失败项 snippet 为原因片段）；
- 非法 status 值等同无匹配（与 runs.py 行为一致，不做 422）。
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
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "筛选回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _seed_mixed(client, token, flow_id, url, monkeypatch, n_failed_calls: int = 3):
    """造混合投递：n_failed_calls 次失败调用（4 次尝试/次）+ 1 次成功调用。
    返回失败投递条数 = n_failed_calls * 4，成功条数 = 1。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    real_build_engine = webhooks_mod.build_engine

    class _FlakyEngine:
        """前 n_failed_calls*4 次尝试抛网络类异常（failed），之后委托真实引擎（success）。"""

        def __init__(self, inner, cap: int):
            self.inner = inner
            self.cap = cap
            self.calls = 0

        def run(self, flow, params=None):
            self.calls += 1
            if self.calls <= self.cap:
                raise RuntimeError("外部服务暂时不可用")
            return self.inner.run(flow, params)

    shared: dict = {}

    def _flaky_build(db, **kwargs):
        if "engine" not in shared:
            shared["engine"] = _FlakyEngine(real_build_engine(db, **kwargs), n_failed_calls * 4)
        return shared["engine"]

    monkeypatch.setattr(webhooks_mod, "build_engine", _flaky_build)

    for _ in range(n_failed_calls):
        r = client.post(url, json={})
        assert r.status_code == 500, r.text
    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    return n_failed_calls * 4, 1


def test_webhook_deliveries_filter_failed(client, monkeypatch):
    """status=failed：只返回失败投递（含第 1 次尝试失败 → 每调用 4 条），total=失败条数。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)
    n_fail, n_ok = _seed_mixed(client, token, flow_id, url, monkeypatch, n_failed_calls=3)

    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?status=failed", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == n_fail
    assert len(body["items"]) == n_fail
    assert all(d["status"] == "failed" for d in body["items"])
    # 失败项：响应状态码 + 失败原因片段完整透出（验收 ① + _delivery_row 核对）
    d = body["items"][0]
    assert d["response_status"] == 500
    assert "外部服务暂时不可用" in d["response_snippet"]
    assert d["attempts"] >= 1

    # 与 offset/limit 叠加：取第 2 页
    r = client.get(
        f"/api/flows/{flow_id}/webhook/deliveries?status=failed&offset=4&limit=2",
        headers=_auth(token),
    )
    body2 = r.json()
    assert body2["total"] == n_fail
    assert len(body2["items"]) == 2
    assert body2["offset"] == 4 and body2["limit"] == 2


def test_webhook_deliveries_filter_success(client, monkeypatch):
    """status=success：只返回成功投递（response_status=200、snippet 空串），total=成功条数。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)
    n_fail, n_ok = _seed_mixed(client, token, flow_id, url, monkeypatch, n_failed_calls=2)

    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?status=success", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == n_ok
    assert len(body["items"]) == n_ok
    for d in body["items"]:
        assert d["status"] == "success"
        assert d["response_status"] == 200
        assert d["response_snippet"] == ""


def test_webhook_deliveries_no_filter_backward_compat(client, monkeypatch):
    """不传 status：与 Run26-B 行为一致，total=全量混合条数。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)
    n_fail, n_ok = _seed_mixed(client, token, flow_id, url, monkeypatch, n_failed_calls=2)

    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == n_fail + n_ok
    assert len(body["items"]) == n_fail + n_ok
    statuses = {d["status"] for d in body["items"]}
    assert statuses == {"success", "failed"}


def test_webhook_deliveries_filter_unknown_status(client, monkeypatch):
    """非法 status 值：无匹配项（total=0、items=[]），不做 422（与 runs.py status 同风格）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)
    _seed_mixed(client, token, flow_id, url, monkeypatch, n_failed_calls=1)

    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?status=weird", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 0
    assert body["items"] == []


def test_webhook_deliveries_filter_empty_webhook(client):
    """无投递历史时带 status=failed：结构完整，total=0（空态「全部成功」数据侧前提）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?status=failed", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body == {"items": [], "total": 0, "offset": 0, "limit": 20}
