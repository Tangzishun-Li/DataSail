"""组织事件 SSE 广播测试（orgspace X2）。

复用 I1 的跨线程驱动模式（独立线程事件循环跑端点生成器 + 主线程发射，
与生产「同步端点线程池 publish → uvicorn 主循环投递」同一套路径）；组织
闭环走 HTTP API（建组→邀请→accept），保证挂钩路径是生产真实链路。

验收口径（卡面）：accept 邀请后另一成员的 SSE 流收到 member.joined；
非成员收不到；resource.changed 经 change_log.record_change 转发触达订阅成员。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.models import User


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_orgs_api.py 同款隔离）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_events():
    from app import events

    events.reset()
    yield
    events.reset()


@pytest.fixture()
def admin_token(client) -> str:
    """管理员登录 token（每测试新库，必须重新登录拿新会话）。"""
    r = client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin123"}
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client: TestClient, admin_token: str, username: str) -> str:
    """管理员建账号并登录，返回该账号 token。"""
    r = client.post(
        "/api/users",
        json={"username": username, "password": f"{username}-pass-123"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": f"{username}-pass-123"},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _make_org(client: TestClient, token: str, name: str) -> dict:
    r = client.post("/api/orgs", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _invite(client: TestClient, token: str, org_id: int, role: str = "editor") -> dict:
    r = client.post(
        f"/api/orgs/{org_id}/invites", json={"role": role}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return r.json()


def _accept(client: TestClient, invite_url: str, token: str) -> dict:
    """invite_url 形如 /invite/{raw_token}，accept 后返回响应 JSON。"""
    raw_token = invite_url.rsplit("/", 1)[-1]
    r = client.post(f"/api/invites/{raw_token}/accept", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _parse(block: str) -> dict:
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


class OrgSseHarness:
    """带 X-Org-Id 订阅的 SSE 端点生成器驱动器（同 I1 SseHarness 模式）。

    直接构造 starlette Request 并调用端点函数；鉴权后的 user 与 db 由
    测试侧提供（等价于依赖注入完成后的调用形态）。
    """

    def __init__(self, user: User, org_id: int | None = None):
        self.chunks: list[str] = []
        self.user = user
        self.org_id = org_id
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
            from app.db import SessionLocal
            from app.routers.events import stream_events

            scope = {
                "type": "http",
                "method": "GET",
                "path": "/api/events",
                "raw_path": b"/api/events",
                "query_string": b"",
                "headers": [(b"accept", b"text/event-stream")],
                "scheme": "http",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 1234),
                "root_path": "",
            }
            db = SessionLocal()
            try:
                self.response = await stream_events(
                    Request(scope),
                    x_org_id=str(self.org_id) if self.org_id else "",
                    user=self.user,
                    db=db,
                )
                async for chunk in self.response.body_iterator:
                    self.chunks.append(chunk)
            finally:
                db.close()

        self._task = self._loop.create_task(consume())
        self._ready.set()
        try:
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        finally:
            self._loop.close()

    def wait_events(self, n: int, timeout: float = 5.0) -> list[str]:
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
        if self._task is not None and not self._task.done() and self._loop is not None:
            self._loop.call_soon_threadsafe(self._task.cancel)
        self._thread.join(timeout=5)


# ── 卡面验收主链路 ───────────────────────────────────────────────────


def test_member_joined_reaches_member_stream(client, admin_token):
    """accept 邀请后，已入组另一成员的 SSE 流（X-Org-Id 订阅）收到 member.joined。

    订阅者 = owner bob（accept 前已是成员，订阅合法）；carol accept 触发
    服务层 emit_member_joined，bob 的组织流实时收到广播。
    """
    from app.db import SessionLocal

    bob_token = _make_user(client, admin_token, "bob")
    carol_token = _make_user(client, admin_token, "carol")

    # bob 建组（成为 owner），给 carol 发 editor 邀请
    org = _make_org(client, bob_token, "研发组")
    invite = _invite(client, bob_token, org["id"], role="editor")

    with SessionLocal() as db:
        bob = db.get(User, 2)
        assert bob is not None and bob.username == "bob"
        harness = OrgSseHarness(user=bob, org_id=org["id"])
        try:
            harness.wait_subscribed()
            accepted = _accept(client, invite["invite_url"], carol_token)
            assert accepted == {"org_id": org["id"], "my_role": "editor"}

            blocks = harness.wait_events(1)
            ev = _parse(blocks[0])
            assert ev["event"] == "member.joined"
            assert ev["data"]["org_id"] == org["id"]
            assert ev["data"]["user"]["username"] == "carol"
            assert ev["data"]["role"] == "editor"
            assert ev["data"]["actor"]["username"] == "carol"
        finally:
            harness.close()

    # carol accept 后自己再带 X-Org-Id 连流 → 补发窗口内能 replay 到该事件
    with SessionLocal() as db:
        carol = db.get(User, 3)
        assert carol is not None and carol.username == "carol"
        harness2 = OrgSseHarness(user=carol, org_id=org["id"])
        try:
            blocks = harness2.wait_events(1)  # 无 Last-Event-ID → 全量补发
            events_seen = [_parse(b)["event"] for b in blocks]
            assert "member.joined" in events_seen
        finally:
            harness2.close()


def test_resource_changed_via_record_change_reaches_members(client, admin_token):
    """resource.changed 经 change_log.record_change 尾部转发触达订阅成员。"""
    from app.db import SessionLocal
    from app.services.change_log import record_change

    bob_token = _make_user(client, admin_token, "bob")
    org = _make_org(client, bob_token, "改动组")

    with SessionLocal() as db:
        bob = db.get(User, 2)
        assert bob is not None and bob.username == "bob"
        harness = OrgSseHarness(user=bob, org_id=org["id"])
        try:
            harness.wait_subscribed()
            with SessionLocal() as wdb:
                actor = wdb.get(User, 2)
                row = record_change(
                    wdb, actor=actor, entity=None, action="update",
                    entity_type="datasource", entity_id=7,
                    summary="更新了 数据源《主库》", org_id=org["id"],
                )
                wdb.commit()
                assert row.id is not None

            blocks = harness.wait_events(1)
            ev = _parse(blocks[0])
            assert ev["event"] == "resource.changed"
            assert ev["data"]["org_id"] == org["id"]
            assert ev["data"]["entity_type"] == "datasource"
            assert ev["data"]["entity_id"] == 7
            assert ev["data"]["action"] == "update"
            assert "数据源《主库》" in ev["data"]["summary"]
            assert ev["data"]["actor"]["id"] == bob.id
        finally:
            harness.close()


def test_non_member_personal_stream_gets_nothing(client, admin_token):
    """非成员收不到：未订阅组织的个人空间流对组织广播完全静默。"""
    from app.db import SessionLocal
    from app.services.change_log import record_change

    bob_token = _make_user(client, admin_token, "bob")
    eve_token = _make_user(client, admin_token, "eve")

    org = _make_org(client, bob_token, "隔离组")

    with SessionLocal() as db:
        eve = db.get(User, 3)
        assert eve is not None and eve.username == "eve"
        # eve 未入组、也未带 X-Org-Id 订阅——个人空间口径
        harness = OrgSseHarness(user=eve, org_id=None)
        try:
            harness.wait_subscribed()
            with SessionLocal() as wdb:
                actor = wdb.get(User, 2)
                record_change(
                    wdb, actor=actor, entity=None, action="update",
                    entity_type="flow", entity_id=1,
                    summary="更新了 流程《日报》", org_id=org["id"],
                )
                wdb.commit()
            time.sleep(0.4)
            assert harness.chunks == [], "非成员/未订阅流不得收到组织广播"
        finally:
            harness.close()

    # eve 即使伪造带头订阅也被 404 拒之门外（HTTP 层冻结校验）
    r = client.get(
        "/api/events", headers={**_auth(eve_token), "X-Org-Id": str(org["id"])}
    )
    assert r.status_code == 404, r.text[:120]


def test_admin_without_subscription_sees_no_org_events(client, admin_token):
    """平台超管不隐式获得组织角色：无 X-Org-Id 订阅的管理员也收不到组织广播。"""
    from app.db import SessionLocal
    from app.services.change_log import record_change

    bob_token = _make_user(client, admin_token, "bob")
    org = _make_org(client, bob_token, "超管例外组")

    with SessionLocal() as db:
        admin = db.get(User, 1)
        assert admin is not None and admin.is_admin
        harness = OrgSseHarness(user=admin, org_id=None)
        try:
            harness.wait_subscribed()
            with SessionLocal() as wdb:
                actor = wdb.get(User, 2)
                record_change(
                    wdb, actor=actor, entity=None, action="delete",
                    entity_type="flow", entity_id=9,
                    summary="删除了 流程《组内流程》", org_id=org["id"],
                )
                wdb.commit()
            time.sleep(0.4)
            assert harness.chunks == [], "超管无组织订阅不得收到组织广播"
        finally:
            harness.close()


def test_personal_space_actions_not_broadcast(client, admin_token):
    """个人空间动作（org_id NULL）不产生任何组织广播（存量行为不变）。"""
    from app.db import SessionLocal
    from app.services.change_log import record_change

    bob_token = _make_user(client, admin_token, "bob")
    org = _make_org(client, bob_token, "安静组")

    with SessionLocal() as db:
        bob = db.get(User, 2)
        assert bob is not None
        harness = OrgSseHarness(user=bob, org_id=org["id"])
        try:
            harness.wait_subscribed()
            with SessionLocal() as wdb:
                actor = wdb.get(User, 2)
                record_change(
                    wdb, actor=actor, entity=None, action="create",
                    entity_type="flow", entity_id=42,
                    summary="创建了 流程《私事》", org_id=None,
                )
                wdb.commit()
            time.sleep(0.4)
            assert harness.chunks == [], "个人空间动作不得广播"
        finally:
            harness.close()


def test_forged_or_malformed_x_org_header_404(client, admin_token):
    """伪造 X-Org-Id（不存在的组织）/非法格式 → 404，不建立流（冻结校验）。"""
    tok = admin_token
    for header_val in ("999999", "abc", "01"):
        r = client.get("/api/events", headers={**_auth(tok), "X-Org-Id": header_val})
        assert r.status_code == 404, (header_val, r.status_code, r.text[:120])
