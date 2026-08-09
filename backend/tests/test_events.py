"""I1 SSE 事件流测试：/api/events 端点 + 事件总线（环形缓冲/续传/可见性）。

测试方式说明：starlette TestClient 与 httpx ASGITransport 都会把响应体
整体缓冲、直到 ASGI 应用结束才返回——无法承载无限 SSE 流。因此流行为
测试用 SseHarness 直接驱动端点生成器（独立线程事件循环 + 主线程 publish，
与生产环境「同步端点线程池 publish → uvicorn 主循环投递」同一套跨线程路径）；
鉴权 401 等短响应仍走 TestClient。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import db as db_module
from app.events import publish
from app.models import Flow, User

# 登录后拿到的管理员 token（按需惰性获取）
_TOKEN: dict[str, str] = {}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_api.py 同款）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_events():
    """每个测试后清空事件总线（缓冲 + 订阅者），防跨测试污染。"""
    from app import events

    events.reset()
    yield
    events.reset()


@pytest.fixture()
def token(client) -> str:
    """管理员登录 token（惰性缓存，一个测试只登录一次）。"""
    if not _TOKEN:
        r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        _TOKEN["t"] = r.json()["access_token"]
    return _TOKEN["t"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _sse_request(last_event_id: str | None = None, query: str = "") -> Request:
    """构造指向 /api/events 的 starlette Request（带可选 Last-Event-ID 头 / 查询串）。"""
    headers = []
    if last_event_id:
        headers.append((b"last-event-id", last_event_id.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/events",
        "raw_path": b"/api/events",
        "query_string": query.encode(),
        "headers": headers,
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 1234),
        "root_path": "",
    }
    return Request(scope)


class SseHarness:
    """在独立线程里跑 SSE 端点生成器；主线程 publish 触发事件投递。"""

    def __init__(self, user: User, last_event_id: str | None = None):
        self.chunks: list[str] = []
        self.response = None
        self.user = user
        self.last_event_id = last_event_id
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        assert self._ready.wait(5), "SSE 生成器启动超时"

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        async def consume() -> None:
            from app.routers.events import stream_events

            self.response = await stream_events(
                _sse_request(last_event_id=self.last_event_id), self.user
            )
            async for chunk in self.response.body_iterator:
                self.chunks.append(chunk)

        self._task = self._loop.create_task(consume())
        self._ready.set()
        try:
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        finally:
            self._loop.close()

    def wait_events(self, n: int, timeout: float = 5.0) -> list[str]:
        """阻塞等待至少 n 条 SSE 块，返回当前全部块（快照）。"""
        deadline = time.monotonic() + timeout
        while len(self.chunks) < n:
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"等待 {n} 条 SSE 事件超时（当前 {len(self.chunks)} 条）"
                )
            time.sleep(0.02)
        return list(self.chunks)

    def wait_subscribed(self, timeout: float = 5.0) -> None:
        """等生成器真正注册到事件总线（发布前调用，消除订阅竞态）。"""
        from app import events

        deadline = time.monotonic() + timeout
        while True:
            with events._lock:
                n = len(events._subscribers)
            if n > 0:
                return
            if time.monotonic() > deadline:
                raise AssertionError("等待 SSE 订阅注册超时")
            time.sleep(0.01)

    def close(self) -> None:
        """取消生成器（触发 finally 注销订阅）并回收线程。"""
        if self._task is not None and not self._task.done() and self._loop is not None:
            self._loop.call_soon_threadsafe(self._task.cancel)
        self._thread.join(timeout=5)


def _parse(block: str) -> dict:
    """解析一个 SSE 块：{id, event(=payload.type), data(=payload.data), payload}（忽略注释行）。"""
    ev: dict = {}
    for line in block.splitlines():
        if line.startswith("id: "):
            ev["id"] = int(line[4:])
        elif line.startswith("data: "):
            payload = json.loads(line[6:])
            ev["payload"] = payload
            ev["event"] = payload["type"]
            ev["data"] = payload["data"]
    return ev


def _make_flow(db, *, name: str = "订单流程", owner_id: int = 1) -> Flow:
    f = Flow(name=name, dsl={"nodes": [], "edges": []}, owner_id=owner_id)
    db.add(f)
    db.commit()
    return f


def _admin_user(db) -> User:
    """init_db 保证 id=1 是管理员；断言防 None 以满足类型检查。"""
    u = db.get(User, 1)
    assert u is not None
    return u


# ---------- 鉴权 ----------


def test_sse_requires_auth(client):
    r = client.get("/api/events")
    assert r.status_code == 401, r.text
    r = client.get("/api/events", headers=_auth("bad.token.here"))
    assert r.status_code == 401, r.text


def test_sse_auth_via_query_token(client, token):
    """EventSource 无法自定义 Header → ?token= 查询参数鉴权可用。"""
    from app.routers.events import get_sse_user

    from app.db import SessionLocal

    user = get_sse_user(_sse_request(query=f"token={token}"), db=SessionLocal())
    assert user.is_admin
    with pytest.raises(Exception):
        get_sse_user(_sse_request(query="token=bad"), db=SessionLocal())


def test_sse_stream_headers(client, token):
    """流响应头：text/event-stream + 禁缓存。"""
    from app.db import SessionLocal

    from app.routers.events import stream_events

    async def _probe():
        sr = await stream_events(_sse_request(), user=SessionLocal().get(User, 1))
        return sr

    sr = asyncio.run(_probe())
    assert sr.media_type == "text/event-stream"
    assert sr.headers.get("cache-control") == "no-cache"
    assert sr.headers.get("x-accel-buffering") == "no"


# ---------- 事件结构与挂钩 ----------


def test_run_completed_event_via_record_run(client, token):
    """runner.record_run 落库 → 订阅端收到 run.completed（含运行数据）。"""
    from app.db import SessionLocal
    from app.runner import record_run

    with SessionLocal() as db:
        flow = _make_flow(db, name="订单流程")
        harness = SseHarness(user=_admin_user(db))
        try:
            run = record_run(
                db, flow_id=flow.id, version="v1", source="debug", status="ok",
                duration_ms=123, row_count=5,
            )
            blocks = harness.wait_events(1)
            ev = _parse(blocks[0])
            assert ev["event"] == "run.completed"
            assert ev["data"]["run_id"] == run.id
            assert ev["data"]["flow_id"] == flow.id
            assert ev["data"]["flow_name"] == "订单流程"
            assert ev["data"]["source"] == "debug"
            assert ev["data"]["status"] == "ok"
            assert ev["data"]["row_count"] == 5
            assert ev["data"]["duration_ms"] == 123
            assert ev["data"]["created_at"]
        finally:
            harness.close()


def test_run_failed_event(client, token):
    """status=error → run.failed（含错误摘要）。"""
    from app.db import SessionLocal
    from app.runner import record_run

    with SessionLocal() as db:
        flow = _make_flow(db, name="失败流程")
        harness = SseHarness(user=_admin_user(db))
        try:
            record_run(
                db, flow_id=flow.id, version="v1", source="open", status="error",
                error="连接超时：外部库不可达",
            )
            ev = _parse(harness.wait_events(1)[0])
            assert ev["event"] == "run.failed"
            assert "连接超时" in ev["data"]["error"]
        finally:
            harness.close()


def test_notification_event_via_create_notification(client, token):
    """notify.create_notification 写入 → 订阅端收到 notification.created。"""
    from app.db import SessionLocal
    from app.notify import create_notification

    with SessionLocal() as db:
        harness = SseHarness(user=_admin_user(db))
        try:
            n = create_notification(
                db, user_id=1, kind="key_expiring", title="API Key「测试」即将过期", body="剩余 3 天"
            )
            db.commit()
            ev = _parse(harness.wait_events(1)[0])
            assert ev["event"] == "notification.created"
            assert ev["data"]["id"] == n.id
            assert ev["data"]["kind"] == "key_expiring"
            assert ev["data"]["title"] == "API Key「测试」即将过期"
            assert ev["data"]["read"] is False
            assert ev["data"]["created_at"]
        finally:
            harness.close()


# ---------- last-event-id 续传与环形缓冲 ----------


def test_replay_after_last_event_id(client, token):
    """带 Last-Event-ID 重连 → 只补发更新的事件。"""
    from app.db import SessionLocal

    s1 = publish("run.completed", user_id=1, data={"run_id": 1})
    s2 = publish("run.completed", user_id=1, data={"run_id": 2})
    s3 = publish("run.failed", user_id=1, data={"run_id": 3})
    assert (s1, s2, s3) == (1, 2, 3)

    with SessionLocal() as db:
        harness = SseHarness(user=_admin_user(db), last_event_id="2")
        try:
            blocks = harness.wait_events(1)
            assert len(blocks) == 1
            ev = _parse(blocks[0])
            assert ev["id"] == 3
            assert ev["data"]["run_id"] == 3
        finally:
            harness.close()


def test_ring_buffer_caps_at_100(client, token):
    """环形缓冲只留最近 100 条：重连后最多补发 100 条。"""
    from app.db import SessionLocal

    for i in range(1, 106):  # seq 1..105
        publish("run.completed", user_id=1, data={"run_id": i})

    with SessionLocal() as db:
        harness = SseHarness(user=_admin_user(db))
        try:
            blocks = harness.wait_events(100)
            assert len(blocks) == 100
            assert _parse(blocks[0])["id"] == 6  # 1..5 已被挤出
            assert _parse(blocks[-1])["id"] == 105
        finally:
            harness.close()


# ---------- 可见性（用户隔离 / 管理员） ----------


def test_events_isolated_by_user(client, token):
    """普通用户收不到他人事件（发布 A 再发布 B，B 的流首条必须是 B 自己的）。"""
    from app.db import SessionLocal

    with SessionLocal() as db:
        bob = User(username="bob", password_hash="x", is_admin=False)
        db.add(bob)
        db.commit()
        bob_id = bob.id

        harness = SseHarness(user=bob)
        try:
            harness.wait_subscribed()
            publish("run.completed", user_id=1, data={"run_id": 1})  # 他人的
            publish("run.completed", user_id=bob_id, data={"run_id": 2})  # 自己的
            ev = _parse(harness.wait_events(1)[0])
            assert ev["data"]["run_id"] == 2
            time.sleep(0.3)
            assert len(harness.chunks) == 1, "他人的事件不得送达"
        finally:
            harness.close()


def test_admin_sees_all_run_events_but_not_others_notifications(client, token):
    """管理员可见全部运行事件（与 /api/runs 口径一致），通知仍仅本人。"""
    from app.db import SessionLocal

    with SessionLocal() as db:
        bob = User(username="carol", password_hash="x", is_admin=False)
        db.add(bob)
        db.commit()

        harness = SseHarness(user=_admin_user(db))  # admin
        try:
            harness.wait_subscribed()
            publish("run.failed", user_id=bob.id, data={"run_id": 9})
            ev = _parse(harness.wait_events(1)[0])
            assert ev["data"]["run_id"] == 9

            publish("notification.created", user_id=bob.id, data={"id": 1, "title": "别人的通知"})
            time.sleep(0.3)
            assert len(harness.chunks) == 1, "管理员不得收到他人通知"
        finally:
            harness.close()


# ---------- 心跳 ----------


def test_heartbeat_ping(client, token, monkeypatch):
    """25s 无事件发 `: ping` 注释保活（测试把间隔缩到 0.3s）。"""
    import app.routers.events as events_router

    monkeypatch.setattr(events_router, "HEARTBEAT_SECONDS", 0.3)
    from app.db import SessionLocal

    with SessionLocal() as db:
        harness = SseHarness(user=_admin_user(db))
        try:
            block = harness.wait_events(1)[0]
            assert block == ": ping\n\n"
        finally:
            harness.close()
