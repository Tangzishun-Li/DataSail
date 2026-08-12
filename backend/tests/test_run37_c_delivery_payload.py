"""Run37-C Webhook 投递详情 payload 回显：deliveries 存请求体快照 + 详情端点。

覆盖：
- 成功投递落库含 request_body（payload 原样 JSON 快照）+ ip；详情端点回读
  完整字段（request_body / response_snippet / response_status / ip / created_at）
- 失败投递同样落 request_body + response_snippet（退避缩短），详情回读失败片段
- 请求体超长截断 ~2000 字符（触发 3000 字符 payload，落库长度为 _BODY_MAX）
- 列表端点保持轻量：items 不含 request_body / ip 字段
- 详情端点错误分支：未登录 401 / 未生成 webhook 404 / 不存在 404 / 跨流程 404
"""
from __future__ import annotations

import json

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


def _make_flow(client, token: str, *, failing: bool = False, name: str = "投递快照流程") -> int:
    """成功流程：constant → output（count=2）；failing=True：sql_source 引用不存在的数据源。"""
    if failing:
        dsl = {
            "nodes": [
                {
                    "id": "n1",
                    "type": "sql_source",
                    "label": "查",
                    "config": {"datasource_id": 999, "sql": "SELECT 1 AS x", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
    else:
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
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _deliveries(client, token: str, flow_id: int) -> list[dict]:
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _detail(client, token: str, flow_id: int, delivery_id: int):
    return client.get(
        f"/api/flows/{flow_id}/webhook/deliveries/{delivery_id}", headers=_auth(token)
    )


# ---------- 用例 ----------

def test_success_delivery_snapshots_body_and_detail_reads_back(client, monkeypatch):
    """成功投递：落库 request_body（原样 JSON 快照）+ ip；详情端点回读完整字段；
    列表端点不含 request_body/ip（保持轻量）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    payload = {"city": "北京", "seq": 42, "note": "对接方排查"}
    r = client.post(url, json=payload)
    assert r.status_code == 200, r.text

    items = _deliveries(client, token, flow_id)
    assert len(items) == 1 and items[0]["status"] == "success"
    delivery_id = items[0]["id"]
    # 列表保持轻量：不返回请求体快照与 IP（详情弹窗按需拉取）
    assert "request_body" not in items[0]
    assert "ip" not in items[0]

    r = _detail(client, token, flow_id, delivery_id)
    assert r.status_code == 200, r.text
    d = r.json()
    assert json.loads(d["request_body"]) == payload  # 快照语义：payload 原样可回读
    assert d["ip"]  # TestClient 直连地址非空
    assert d["response_status"] == 200
    assert d["response_snippet"] == ""
    assert d["created_at"]
    assert d["status"] == "success" and d["attempts"] == 1
    assert d["run_id"] is not None and d["webhook_id"] == items[0]["webhook_id"]


def test_failed_delivery_snapshots_body_and_snippet(client, monkeypatch):
    """失败投递同样落 request_body（失败场景更要看「发的对不对」）+ 响应片段。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    payload = {"city": "广州", "from": "失败排查"}
    r = client.post(url, json=payload)
    assert r.status_code == 400, r.text

    items = _deliveries(client, token, flow_id)
    assert len(items) == 4 and all(x["status"] == "failed" for x in items)
    delivery_id = items[0]["id"]  # 最新一条（attempts=4）

    r = _detail(client, token, flow_id, delivery_id)
    assert r.status_code == 200, r.text
    d = r.json()
    assert json.loads(d["request_body"]) == payload
    assert d["response_snippet"]  # 失败原因片段非空
    assert d["response_status"] == 400
    assert d["status"] == "failed" and d["attempts"] == 4


def test_request_body_truncated_to_2000(client, monkeypatch):
    """请求体超长截断 ~2000 字符：触发 3000 字符 payload，落库长度为 _BODY_MAX。"""
    import app.routers.webhooks as webhooks_mod

    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    big = "长" * 3000  # 3000 个汉字 > 2000 截断线（且 < 1MB 触发体上限）
    r = client.post(url, json={"big": big})
    assert r.status_code == 200, r.text

    items = _deliveries(client, token, flow_id)
    assert len(items) == 1
    r = _detail(client, token, flow_id, items[0]["id"])
    assert r.status_code == 200
    stored = r.json()["request_body"]
    assert len(stored) == 2000
    assert stored.startswith('{"big":"长') and stored.endswith("长")


def test_detail_endpoint_guards(client, monkeypatch):
    """详情端点错误分支：未登录 401 / 未生成 webhook 404 / 不存在 404 / 跨流程 404。"""
    token = _login(client)
    flow_a = _make_flow(client, token, name="流程A")
    url_a = _make_webhook(client, token, flow_a)
    r = client.post(url_a, json={"k": 1})
    assert r.status_code == 200, r.text
    delivery_id = _deliveries(client, token, flow_a)[0]["id"]

    # 未登录 → 401
    assert _detail(client, "", flow_a, delivery_id).status_code == 401

    # 未生成 webhook 的流程 → 404
    flow_b = _make_flow(client, token, name="流程B（无webhook）")
    r = client.post(f"/api/flows/{flow_b}/publish", headers=_auth(token))
    assert r.status_code == 200
    assert _detail(client, token, flow_b, delivery_id).status_code == 404

    # 不存在的投递 id → 404
    assert _detail(client, token, flow_a, 999999).status_code == 404

    # 跨流程投递 id → 404（不泄露其它流程投递的存在性）
    flow_c = _make_flow(client, token, name="流程C")
    url_c = _make_webhook(client, token, flow_c)
    r = client.post(url_c, json={"k": 2})
    assert r.status_code == 200
    assert _detail(client, token, flow_c, delivery_id).status_code == 404
