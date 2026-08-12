"""B4 消息推送节点（notify）：三类通道 payload / {{字段}} 渲染 / 空帧 / 上限 / 容错。

覆盖（验收标准逐条）：
- 企微 / 钉钉官方 {msgtype:text, text:{content}} payload 形状正确；
- 通用 Webhook 自定义 JSON 模板渲染 + 非法 JSON 报错降级；
- {{字段}} 引用上游字段（含引号包裹 / 数值裸值 / 缺失字段 → 该条失败）；
- 空帧跳过不推送；未配置 URL / 模板 → 跳过并 warning；
- max_messages 上限（默认 20，超出截断并 warning 注明）；
- 推送失败（异常 / 非 2xx）不阻断流程，warning 汇总成功/失败条数；
- 输出透传上游数据帧（不改变数据流形状）；
- Engine 集成（httpx.MockTransport 拦截断言请求）；
- API：保存非法配置 422 + debug-run 全链路 warning 可见。
"""
from __future__ import annotations

from typing import Literal

import httpx
import pytest
from fastapi.testclient import TestClient

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import DataFrame, NotifyConfig
from app.engine.nodes import execute_notify
from app.engine.nodes import notify_node as nn
from app.engine.validator import DslValidationError, validate


def _df(records):
    return DataFrame.from_records(records)


def _cfg(channel: Literal["wecom", "dingtalk", "webhook"] = "wecom",
         url: str = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
         template: str = "库存预警：{{name}}（{{sku}}）剩 {{stock}} 件", max_messages: int = 20) -> NotifyConfig:
    return NotifyConfig(channel=channel, url=url, template=template, max_messages=max_messages)


# ---------- 1) 三类通道 payload 形状 ----------

def test_wecom_official_text_payload():
    calls = []
    out = execute_notify(_cfg(), _df([{"sku": "A1", "stock": 3, "name": "苹果"}]), post=lambda u, p: calls.append((u, p)))
    assert len(calls) == 1
    url, payload = calls[0]
    assert url.startswith("https://qyapi.weixin.qq.com")
    assert payload == {"msgtype": "text", "text": {"content": "库存预警：苹果（A1）剩 3 件"}}
    assert "已推送 1 条消息" in out.warning and "企业微信机器人" in out.warning


def test_dingtalk_official_text_payload():
    calls = []
    out = execute_notify(_cfg(channel="dingtalk", url="https://oapi.dingtalk.com/robot/send?access_token=t"),
                         _df([{"sku": "A1", "stock": 0, "name": "香蕉"}]), post=lambda u, p: calls.append((u, p)))
    url, payload = calls[0]
    assert url.startswith("https://oapi.dingtalk.com")
    assert payload == {"msgtype": "text", "text": {"content": "库存预警：香蕉（A1）剩 0 件"}}
    assert "钉钉机器人" in out.warning


def test_webhook_custom_json_template():
    """通用 Webhook：模板渲染为 JSON 后作为请求体；数值裸值不包引号。"""
    calls = []
    cfg = _cfg(channel="webhook", url="https://hooks.example.com/generic/abc",
               template='{"sku": "{{sku}}", "qty": {{stock}}, "msg": "缺货 {{name}}"}')
    out = execute_notify(cfg, _df([{"sku": "A1", "stock": 3, "name": "苹果"}]), post=lambda u, p: calls.append((u, p)))
    assert calls[0][1] == {"sku": "A1", "qty": 3, "msg": "缺货 苹果"}
    assert "通用 Webhook" in out.warning


def test_webhook_invalid_json_template_degrades_to_failure():
    """Webhook 模板渲染后不是合法 JSON：该条计失败，不抛异常。"""
    calls = []
    cfg = _cfg(channel="webhook", url="https://h/x", template='{"sku": "{{sku}}", broken')
    out = execute_notify(cfg, _df([{"sku": "A1"}] * 1), post=lambda u, p: calls.append((u, p)))
    assert calls == []
    assert "1 条推送失败" in out.warning
    assert "不是合法 JSON" in out.warning


# ---------- 2) {{字段}} 渲染 ----------

def test_template_missing_field_fails_that_row_only():
    """模板引用不存在的字段：该条失败计入 warning，不影响后续行。"""
    calls = []
    cfg = _cfg(template="ok {{sku}} / bad {{ghost}}")
    out = execute_notify(cfg, _df([{"sku": "A1"}, {"sku": "B2"}]), post=lambda u, p: calls.append((u, p)))
    assert calls == []  # 两条都渲染失败（ghost 不存在）
    assert "2 条推送失败" in out.warning
    assert "ghost" in out.warning


def test_template_missing_field_in_one_row_only_others_sent():
    calls = []
    cfg = _cfg(template="预警 {{sku}}")
    out = execute_notify(cfg, _df([{"sku": "A1"}, {"other": 1}]), post=lambda u, p: calls.append((u, p)))
    assert len(calls) == 1
    assert calls[0][1]["text"]["content"] == "预警 A1"
    assert "已推送 1 条消息" in out.warning and "1 条推送失败" in out.warning


# ---------- 3) 空帧 / 未配置 ----------

def test_empty_frame_skips_push():
    calls = []
    out = execute_notify(_cfg(), DataFrame.empty(), post=lambda u, p: calls.append((u, p)))
    assert calls == []
    assert "跳过消息推送" in out.warning
    assert out.records == [] and out.schema == []


def test_missing_url_skips_push():
    calls = []
    out = execute_notify(_cfg(url="  "), _df([{"sku": "A1"}]), post=lambda u, p: calls.append((u, p)))
    assert calls == []
    assert "未配置 Webhook URL" in out.warning


def test_missing_template_skips_push():
    calls = []
    out = execute_notify(_cfg(template=""), _df([{"sku": "A1"}]), post=lambda u, p: calls.append((u, p)))
    assert calls == []
    assert "未配置消息模板" in out.warning


# ---------- 4) max_messages 上限 ----------

def test_max_messages_caps_and_warns():
    calls = []
    out = execute_notify(_cfg(template="预警 {{sku}}", max_messages=3),
                         _df([{"sku": f"S{i}"} for i in range(10)]),
                         post=lambda u, p: calls.append((u, p)))
    assert len(calls) == 3
    assert "已推送 3 条消息" in out.warning
    assert "超过 max_messages=3" in out.warning and "仅推送前 3 条" in out.warning
    # 输出仍透传全部 10 条（不改变数据流形状）
    assert len(out.records) == 10


def test_default_max_messages_is_20():
    calls = []
    out = execute_notify(_cfg(template="预警 {{sku}}"), _df([{"sku": f"S{i}"} for i in range(25)]),
                         post=lambda u, p: calls.append((u, p)))
    assert len(calls) == 20
    assert "超过 max_messages=20" in out.warning


# ---------- 5) 推送失败不阻断 + warning ----------

def test_push_exception_does_not_block_and_warns():
    calls = []
    def boom(url, payload):
        calls.append(url)
        raise ConnectionError("connect refused")
    out = execute_notify(_cfg(template="预警 {{sku}}"), _df([{"sku": "A1"}, {"sku": "B2"}]), post=boom)
    assert len(calls) == 2  # 每条都尝试
    assert "已推送 0 条消息" in out.warning
    assert "2 条推送失败" in out.warning
    assert "connect refused" in out.warning
    # 输出透传：记录不丢
    assert [r["sku"] for r in out.records] == ["A1", "B2"]


def test_non_2xx_response_counts_as_failure():
    """非 2xx 响应（raise_for_status）计为推送失败，不抛异常。"""
    calls = []
    def reject(url, payload):
        calls.append(url)
        resp = httpx.Response(500, request=httpx.Request("POST", url))
        resp.raise_for_status()
    out = execute_notify(_cfg(template="预警 {{sku}}"), _df([{"sku": "A1"}]), post=reject)
    assert len(calls) == 1
    assert "1 条推送失败" in out.warning


def test_partial_failure_warning_keeps_success_info():
    calls = []
    def flaky(url, payload):
        calls.append(payload)
        if payload["text"]["content"].endswith("B2"):
            raise TimeoutError("timeout")
    out = execute_notify(_cfg(template="t {{sku}}"), _df([{"sku": "A1"}, {"sku": "B2"}]), post=flaky)
    assert len(calls) == 2
    assert "已推送 1 条消息" in out.warning and "1 条推送失败" in out.warning and "timeout" in out.warning


# ---------- 6) 输出透传（不改变数据流形状） ----------

def test_output_passthrough_preserves_frame():
    df = _df([{"sku": "A1", "stock": 3}, {"sku": "B2", "stock": 0}])
    out = execute_notify(_cfg(), df, post=lambda u, p: None)
    assert out.records == df.records
    assert [c.name for c in out.schema] == ["sku", "stock"]
    # 深拷贝：改 warning 不污染上游帧对象
    assert df.warning == ""
    assert out is not df


# ---------- 7) Engine 集成（httpx.MockTransport 拦截） ----------

def _flow_with_notify(notify_cfg: dict) -> Flow:
    return Flow(
        name="notify-flow", id=1,
        nodes=[
            Node(id="c", type="constant", config={
                "fields": ["sku", "stock", "name"],
                "rows": [{"sku": "A1", "stock": 3, "name": "苹果"}, {"sku": "B2", "stock": 0, "name": "香蕉"}],
            }),
            Node(id="n", type="notify", label="消息推送", config=notify_cfg),
            Node(id="o", type="output", config={}),
        ],
        edges=[Edge(id="e1", source="c", target="n"), Edge(id="e2", source="n", target="o")],
    )


def test_engine_integration_mocktransport(monkeypatch):
    """Engine.run 全链路：httpx.MockTransport 拦截断言请求（无外网依赖）。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"method": request.method, "url": str(request.url), "body": request.content.decode()})
        return httpx.Response(200, json={"errcode": 0})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(nn, "_default_post", lambda url, payload: client.post(url, json=payload))

    result = Engine(connection_provider=lambda ds_id: None).run(_flow_with_notify({
        "channel": "wecom", "url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
        "template": "库存预警：{{name}}({{sku}}) 剩 {{stock}} 件", "max_messages": 20,
    }))
    assert result.error is None, result.error
    assert result.node_status["n"] == "ok"
    assert len(seen) == 2
    assert seen[0]["method"] == "POST"
    assert "qyapi.weixin.qq.com" in seen[0]["url"]
    import json
    assert json.loads(seen[0]["body"]) == {
        "msgtype": "text",
        "text": {"content": "库存预警：苹果(A1) 剩 3 件"},
    }
    assert json.loads(seen[1]["body"])["text"]["content"] == "库存预警：香蕉(B2) 剩 0 件"
    # 节点输出 warning 可见推送结果
    assert "已推送 2 条消息" in result.node_outputs["n"].warning
    # 输出透传：最终输出仍是上游 2 行
    assert result.output["records"] == [
        {"sku": "A1", "stock": 3, "name": "苹果"},
        {"sku": "B2", "stock": 0, "name": "香蕉"},
    ]


def test_engine_integration_failure_nonblocking(monkeypatch):
    """引擎内推送全失败：流程照常成功结束，notify 节点 ok + warning。"""
    calls = []
    monkeypatch.setattr(nn, "_default_post", lambda url, payload: (_ for _ in ()).throw(ConnectionError("net down")))
    result = Engine(connection_provider=lambda ds_id: None).run(_flow_with_notify({
        "channel": "dingtalk", "url": "https://oapi.dingtalk.com/robot/send?access_token=t",
        "template": "{{sku}} 缺货", "max_messages": 20,
    }))
    assert result.error is None
    assert result.node_status["n"] == "ok"
    assert "2 条推送失败" in result.node_outputs["n"].warning
    assert result.output["count"] == 2


# ---------- 8) validator / API ----------

def test_validator_accepts_notify_config():
    flow = Flow(name="t", nodes=[Node(id="n", type="notify", config={
        "channel": "wecom", "url": "https://qyapi/x", "template": "hi {{a}}", "max_messages": 20,
    })], edges=[])
    order = validate(flow)
    assert order[0].type == "notify"


def test_validator_rejects_bad_channel():
    flow = Flow(name="t", nodes=[Node(id="n", type="notify", config={
        "channel": "smtp", "url": "https://qyapi/x", "template": "hi", "max_messages": 20,
    })], edges=[])
    with pytest.raises(DslValidationError, match="消息推送节点"):
        validate(flow)


def test_validator_rejects_bad_max_messages():
    flow = Flow(name="t", nodes=[Node(id="n", type="notify", config={
        "channel": "wecom", "url": "https://qyapi/x", "template": "hi", "max_messages": 0,
    })], edges=[])
    with pytest.raises(DslValidationError, match="max_messages"):
        validate(flow)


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


def _notify_dsl(notify_cfg: dict) -> dict:
    return {
        "nodes": [
            {"id": "c", "type": "constant", "label": "常量数据",
             "config": {"fields": ["sku", "stock", "name"],
                        "rows": [{"sku": "A1", "stock": 3, "name": "苹果"}, {"sku": "B2", "stock": 0, "name": "香蕉"}]}},
            {"id": "n", "type": "notify", "label": "消息推送", "config": notify_cfg},
            {"id": "o", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "c", "target": "n"},
            {"id": "e2", "source": "n", "target": "o"},
        ],
    }


def test_api_save_bad_notify_channel_422(client):
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "坏推送", "description": "", "dsl": _notify_dsl({
            "channel": "smtp", "url": "https://qyapi/x", "template": "hi", "max_messages": 20,
        }),
    }, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "消息推送节点" in r.json()["detail"]


def test_api_save_bad_notify_max_messages_422(client):
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "坏推送2", "description": "", "dsl": _notify_dsl({
            "channel": "wecom", "url": "https://qyapi/x", "template": "hi", "max_messages": -1,
        }),
    }, headers=_auth(token))
    assert r.status_code == 422, r.text


def test_api_debug_run_notify_warning_visible(client, monkeypatch):
    """debug-run：notify 节点推送（本地 mock post）→ 节点输出 warning 携带推送结果。"""
    calls = []
    monkeypatch.setattr(nn, "_default_post", lambda url, payload: calls.append((url, payload)))
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "推送流程", "description": "", "dsl": _notify_dsl({
            "channel": "wecom", "url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
            "template": "库存预警：{{name}} 剩 {{stock}} 件", "max_messages": 20,
        }),
    }, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r2 = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["error"] is None
    assert body["node_status"]["n"] == "ok"
    # 试运行结果可见推送结果：节点输出 warning + 断言面板数据
    assert "已推送 2 条消息" in body["node_outputs"]["n"]["warning"]
    assert len(calls) == 2
    assert calls[0][1]["msgtype"] == "text"
    # 节点输出透传上游帧
    assert body["node_outputs"]["n"]["records"] == [
        {"sku": "A1", "stock": 3, "name": "苹果"},
        {"sku": "B2", "stock": 0, "name": "香蕉"},
    ]
