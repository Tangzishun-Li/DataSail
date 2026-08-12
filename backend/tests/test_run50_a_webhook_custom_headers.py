"""Run50-A Webhook 出站自定义请求头（目标系统鉴权：Authorization/Bearer 等）。

覆盖（验收清单 ≥5 例，实际 10 例）：
- 创建时 custom_headers 持久化：创建响应 / GET 回显、直查库 JSON 列、审计仅记头名
- 重新生成继承既有配置；显式 null/{} 清除
- PATCH 整体替换 / 清除 / 空请求体幂等 no-op
- 非法头名 422（含空白/冒号/超长/空串）
- 含换行值 422（头注入）+ 非字符串值 422
- 越权 404（他人流程不可读写）
- 投递时合并到出站请求头：本地回显 HTTP 服务验证 Authorization/Bearer 到达目标端
- 用户头覆盖节点同名配置头 + Content-Type 显式覆盖 / 未覆盖回落 JSON 默认
- 非 Webhook 运行（debug-run）不携带（隔离）
- 投递记录/统计不受影响（success 计数与成功率正常）
"""
from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

PLAIN_HDRS = {"Authorization": "Bearer tok-9f2a-8c41", "X-Hook-Auth": "alpha"}


class _EchoHandler(BaseHTTPRequestHandler):
    """本地回显服务：记录收到的请求头/体，回 JSON 数组（http_source 可解析）。"""

    captured: list[dict] = []

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _EchoHandler.captured.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body.decode("utf-8", "replace"),
            }
        )
        payload = json.dumps([{"echo": 1}]).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture()
def echo_server():
    """起本地回显 HTTP 服务（端口 0 自动分配），返回 base URL。"""
    _EchoHandler.captured = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    yield TestClient(app), meta_db


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client: TestClient, token: str, dsl: dict, name: str = "出站头流程") -> int:
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _http_flow_dsl(url: str, *, headers: dict | None = None, method: str = "POST", body: str = '{"a": 1}') -> dict:
    """http_source → output 流程（http_source 指向本地回显服务）。"""
    return {
        "nodes": [
            {
                "id": "h1",
                "type": "http_source",
                "label": "HTTP",
                "config": {
                    "method": method,
                    "url": url,
                    "headers": headers or {},
                    "body": body,
                    "params": {},
                    "data_path": "",
                    "timeout": 10,
                    "ssl_verify": True,
                    "pagination": "none",
                },
            },
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "h1", "target": "o1"}],
    }


def _publish_and_webhook(client: TestClient, token: str, flow_id: int, body: dict | None = None) -> dict:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", json=body or {"with_secret": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


# ============ ① 创建持久化：响应/GET 回显 + 库中 JSON 列 + 审计仅记头名 ============

def test_create_persists_and_echoes(client):
    c, db_path = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl("http://127.0.0.1:1/x"))
    wh = _publish_and_webhook(c, token, flow_id, {"with_secret": False, "custom_headers": PLAIN_HDRS})

    assert wh["custom_headers"] == PLAIN_HDRS

    r = c.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["custom_headers"] == PLAIN_HDRS

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT custom_headers FROM flow_webhooks WHERE flow_id = ?", (flow_id,)
    ).fetchone()
    conn.close()
    assert row is not None
    assert json.loads(row[0]) == PLAIN_HDRS  # JSON 列落库

    # 审计 detail 只记头名列表（值可能含凭据，绝不落审计）
    r = c.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    hits = [
        i for i in r.json()["items"]
        if i["action"] == "create" and i["resource_type"] == "webhook" and i["resource_id"] == flow_id
    ]
    assert len(hits) == 1
    detail = hits[0]["detail"] or {}
    assert detail.get("custom_headers") == sorted(PLAIN_HDRS.keys())
    assert "tok-9f2a-8c41" not in json.dumps(detail, ensure_ascii=False)  # 值不落审计


# ============ ② 重新生成继承；显式 null/{} 清除 ============

def test_regenerate_inherits_and_explicit_clear(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl("http://127.0.0.1:1/x"))
    _publish_and_webhook(c, token, flow_id, {"with_secret": False, "custom_headers": PLAIN_HDRS})

    # 重新生成不带 custom_headers 键 → 继承既有配置（不静默丢弃）
    r = c.post(f"/api/flows/{flow_id}/webhook", json={"with_secret": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["custom_headers"] == PLAIN_HDRS

    # 显式 null → 清除
    r = c.post(f"/api/flows/{flow_id}/webhook", json={"with_secret": False, "custom_headers": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["custom_headers"] == {}

    r = c.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.json()["custom_headers"] == {}


# ============ ③ PATCH 整体替换 / 清除 / 空请求体幂等 no-op ============

def test_patch_replace_clear_and_noop(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl("http://127.0.0.1:1/x"))
    _publish_and_webhook(c, token, flow_id, {"with_secret": False, "custom_headers": PLAIN_HDRS})

    # 整体替换（旧头消失）
    r = c.patch(f"/api/flows/{flow_id}/webhook", json={"custom_headers": {"X-New": "v2"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["custom_headers"] == {"X-New": "v2"}

    # 空请求体幂等 no-op（不重置、不清除）
    r = c.patch(f"/api/flows/{flow_id}/webhook", json={}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["custom_headers"] == {"X-New": "v2"}

    # 显式 null → 清除
    r = c.patch(f"/api/flows/{flow_id}/webhook", json={"custom_headers": None}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["custom_headers"] == {}

    # 未生成 webhook → 404
    r = c.patch("/api/flows/999999/webhook", json={"custom_headers": {"X": "y"}}, headers=_auth(token))
    assert r.status_code == 404


# ============ ④ 非法头名 422 ============

def test_invalid_header_name_422(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl("http://127.0.0.1:1/x"))
    _publish_and_webhook(c, token, flow_id, {"with_secret": False})

    for bad in ("Bad Header", "X:Y", "", "X\tY", "X" * 65):
        r = c.post(
            f"/api/flows/{flow_id}/webhook",
            json={"with_secret": False, "custom_headers": {bad: "v"}},
            headers=_auth(token),
        )
        assert r.status_code == 422, f"头名 {bad!r} 应 422：{r.text}"


# ============ ⑤ 含换行值 422（头注入）+ 非字符串值 422 ============

def test_newline_value_422_header_injection(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl("http://127.0.0.1:1/x"))
    _publish_and_webhook(c, token, flow_id, {"with_secret": False})

    # CRLF 注入（\r\n 拼接伪造头）
    r = c.post(
        f"/api/flows/{flow_id}/webhook",
        json={"with_secret": False, "custom_headers": {"X-Inject": "a\r\nX-Evil: 1"}},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text
    assert "换行/控制字符" in r.json()["detail"]

    # 单独 \n 同样拒绝
    r = c.post(
        f"/api/flows/{flow_id}/webhook",
        json={"with_secret": False, "custom_headers": {"X-Inject": "a\nb"}},
        headers=_auth(token),
    )
    assert r.status_code == 422

    # 非字符串值 422；空值 422；超长值 422
    for bad_value in (123, True, "", "v" * 1025):
        r = c.post(
            f"/api/flows/{flow_id}/webhook",
            json={"with_secret": False, "custom_headers": {"X-Bad": bad_value}},
            headers=_auth(token),
        )
        assert r.status_code == 422, f"值 {bad_value!r} 应 422：{r.text}"

    # 超条数上限 422
    too_many = {f"X-H{i}": "v" for i in range(21)}
    r = c.post(
        f"/api/flows/{flow_id}/webhook",
        json={"with_secret": False, "custom_headers": too_many},
        headers=_auth(token),
    )
    assert r.status_code == 422


# ============ ⑥ 越权 404 ============

def test_unauthorized_404(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl("http://127.0.0.1:1/x"))
    _publish_and_webhook(c, token, flow_id, {"with_secret": False, "custom_headers": PLAIN_HDRS})

    # 管理员建普通用户 bob
    r = c.post("/api/users", json={"username": "bob", "password": "pass123456"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    bob = _login(c, "bob", "pass123456")

    assert c.post(f"/api/flows/{flow_id}/webhook", json={"with_secret": False, "custom_headers": {"X": "y"}}, headers=_auth(bob)).status_code == 404
    assert c.patch(f"/api/flows/{flow_id}/webhook", json={"custom_headers": {"X": "y"}}, headers=_auth(bob)).status_code == 404
    assert c.get(f"/api/flows/{flow_id}/webhook", headers=_auth(bob)).status_code == 404


# ============ ⑦ 投递时合并到出站请求头：回显服务验证到达目标端 ============

def test_delivery_merges_headers_into_http_source(client, echo_server):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(
        c, token,
        _http_flow_dsl(
            echo_server,
            headers={"X-Node-Only": "node-v", "X-Node-Hdr": "node-v"},
        ),
    )
    # 用户头：Authorization/Bearer 鉴权 + 同名覆盖节点头 + Content-Type 显式覆盖默认
    wh = _publish_and_webhook(
        c, token, flow_id,
        {"with_secret": False, "custom_headers": {
            "Authorization": "Bearer tok-9f2a-8c41",
            "X-Node-Hdr": "webhook-v",
            "Content-Type": "application/x-custom",
        }},
    )

    r = c.post(wh["url"], json={"city": "Beijing"})
    assert r.status_code == 200, r.text

    assert len(_EchoHandler.captured) == 1
    got = _EchoHandler.captured[0]["headers"]
    # 目标端收到 Authorization/Bearer（核心场景）
    assert got.get("authorization") == "Bearer tok-9f2a-8c41"
    # 节点自身头保留（无同名冲突）
    assert got.get("x-node-only") == "node-v"
    # 用户头覆盖节点同名配置头
    assert got.get("x-node-hdr") == "webhook-v"
    # 用户显式 Content-Type 覆盖引擎 JSON 默认
    assert got.get("content-type") == "application/x-custom"
    # 请求体照常发送
    assert _EchoHandler.captured[0]["body"] == '{"a": 1}'


# ============ ⑧ 未覆盖时 Content-Type 回落 JSON 默认 ============

def test_delivery_default_content_type_kept(client, echo_server):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl(echo_server))
    wh = _publish_and_webhook(
        c, token, flow_id,
        {"with_secret": False, "custom_headers": {"Authorization": "Bearer tok-xyz"}},
    )

    r = c.post(wh["url"], json={})
    assert r.status_code == 200, r.text
    got = _EchoHandler.captured[0]["headers"]
    assert got.get("authorization") == "Bearer tok-xyz"
    # 未覆盖 → 引擎固定默认头仍在（向后兼容）
    assert got.get("content-type") == "application/json"


# ============ ⑨ 非 Webhook 运行（debug-run）不携带（隔离） ============

def test_debug_run_does_not_carry_headers(client, echo_server):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl(echo_server))
    _publish_and_webhook(
        c, token, flow_id,
        {"with_secret": False, "custom_headers": {"Authorization": "Bearer tok-9f2a-8c41"}},
    )

    # 同一流程走试运行（调试通道）→ 出站请求不带 Webhook 自定义头
    r = c.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert len(_EchoHandler.captured) == 1
    got = _EchoHandler.captured[0]["headers"]
    assert "authorization" not in got
    # 节点自身的头照常携带（引擎行为不变）
    assert got.get("content-type") == "application/json"


# ============ ⑩ 投递记录/统计不受影响 ============

def test_delivery_log_and_stats_unchanged(client, echo_server):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token, _http_flow_dsl(echo_server))
    wh = _publish_and_webhook(
        c, token, flow_id,
        {"with_secret": False, "custom_headers": {"Authorization": "Bearer tok-9f2a-8c41"}},
    )

    r = c.post(wh["url"], json={})
    assert r.status_code == 200, r.text

    # 投递日志：成功 1 条，结构不变
    r = c.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["status"] == "success"
    assert body["items"][0]["response_status"] == 200

    # 投递统计：成功率 1.0 / 24h 小计正常
    r = c.get(f"/api/flows/{flow_id}/webhook/stats", headers=_auth(token))
    assert r.status_code == 200
    st = r.json()
    assert st["total"] == 1 and st["success"] == 1 and st["success_rate"] == 1.0
    assert st["last_24h"]["total"] == 1
    assert st["consecutive_failures"] == 0
