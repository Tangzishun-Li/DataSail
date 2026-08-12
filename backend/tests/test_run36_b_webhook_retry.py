"""Run36-B Webhook 投递失败手动重试：单条重试端点（仅 failed 可重试）。

覆盖：
- 失败投递重试成功：新投递记录（attempts 续号）、原记录标记 retried_at、
  运行历史落 ok、审计落 retry、deliveries 列表透出 run_id/retried_at
- 复用原入参（monkeypatch _attempt_delivery 捕获 params 断言）
- 冲突与不存在：success 重试 409 / 已重试 409 / 未知投递 404 / 跨流程投递 404 /
  未生成 webhook 404 / 无关联运行（老记录）409 / 归档流程 403
- 鉴权与归属：未登录 401 / 他人流程 404
- 重试再次失败：新失败记录 + 原记录标记 + 审计仍落 + 响应带 run_id 头
- 并发幂等：两个线程同时重试同一投递，只执行一次投递，另一个 409
"""
from __future__ import annotations

import threading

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


def _make_flow(client, token: str, *, failing: bool = False, name: str = "回归流程") -> int:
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


def _retry(client, token: str, flow_id: int, delivery_id: int):
    return client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry", headers=_auth(token)
    )


def _make_failed_delivery(client, token: str, monkeypatch, *, payload: dict | None = None) -> tuple[int, int]:
    """造一条真实失败投递（failing 流程触发 → 4 次尝试全败，最新一条 failed 带 run_id）。

    返回 (flow_id, delivery_id)；触发退避缩短为 0。payload 为触发入参（验证重试复用）。
    """
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    token = _login(client) if token is None else token
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)
    r = client.post(url, json=payload or {})
    assert r.status_code == 400, r.text
    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 4 and all(x["status"] == "failed" for x in rows)
    return flow_id, rows[0]["id"]  # 最新一条（attempts=4）


def _patch_attempt(monkeypatch, *, ok: bool = True, captured: dict | None = None, block: threading.Event | None = None, entered: threading.Event | None = None, calls: dict | None = None):
    """monkeypatch _attempt_delivery：默认成功（constant 输出形状），可捕获入参/阻塞/计数。"""
    import app.routers.webhooks as webhooks_mod

    def _fake(db, flow, version_row, params, run_id, delivery_headers=None):  # Run50-A：接受投递头注入参数
        if calls is not None:
            calls["n"] = calls.get("n", 0) + 1
        if captured is not None:
            captured["params"] = params
            captured["version"] = version_row.version
            captured["run_id"] = run_id
            # Run50-A：捕获注入的出站自定义请求头（断言重试复用当前配置）
            captured["delivery_headers"] = delivery_headers
        if entered is not None:
            entered.set()
        if block is not None:
            assert block.wait(10), "重试执行等待超时"
        if ok:
            return webhooks_mod._Attempt(
                status_code=200, detail="", latency_ms=12, output={"count": 2}
            )
        return webhooks_mod._Attempt(status_code=400, detail="重试仍失败：数据源不可用", latency_ms=5)

    monkeypatch.setattr(webhooks_mod, "_attempt_delivery", _fake)


# ============ 成功路径 ============

def test_retry_failed_delivery_succeeds(client, monkeypatch):
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=True)

    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "success"
    assert data["run_id"] > 0
    assert data["delivery_id"] > delivery_id  # 新投递记录
    assert data["duration_ms"] == 12

    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 5
    # 新记录：success、attempts 续号（4+1=5）、run_id 指向重试运行
    top = rows[0]
    assert top["status"] == "success"
    assert top["attempts"] == 5
    assert top["response_status"] == 200
    assert top["run_id"] == data["run_id"]
    assert top["retried_at"] is None
    # 原失败记录保留（可追溯）+ 标记已重试
    orig = next(x for x in rows if x["id"] == delivery_id)
    assert orig["status"] == "failed"
    assert orig["retried_at"] is not None
    assert orig["run_id"] is not None  # 触发端也落 run_id

    # 运行历史：原 error 运行 + 重试 ok 运行（source=webhook 两条）
    runs = client.get("/api/runs?source=webhook", headers=_auth(token)).json()
    assert runs["total"] == 2
    assert runs["items"][0]["id"] == data["run_id"]
    assert runs["items"][0]["status"] == "ok"

    # 审计：action=retry，resource=webhook_delivery，含 flow/run/状态，不含入参
    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        audits = (
            db.query(AuditLog)
            .filter(AuditLog.action == "retry", AuditLog.resource_type == "webhook_delivery")
            .all()
        )
    assert len(audits) == 1
    detail = audits[0].detail
    assert detail["flow_id"] == flow_id
    assert detail["delivery_id"] == delivery_id
    assert detail["run_id"] == data["run_id"]
    assert detail["status"] == "success"
    assert "params" not in detail and "output" not in detail


def test_retry_reuses_original_params_and_version(client, monkeypatch):
    """重试复用原运行入参与版本（捕获 _attempt_delivery 参数断言）。"""
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch, payload={"city": "上海", "n": 3})
    captured: dict = {}
    _patch_attempt(monkeypatch, ok=True, captured=captured)

    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 200, r.text
    assert captured["params"] == {"city": "上海", "n": 3}
    # 版本为原运行版本（已发布的最新版）
    with __import__("app.db", fromlist=["SessionLocal"]).SessionLocal() as db:
        from app.models import Flow, FlowVersion

        flow = db.get(Flow, flow_id)
        assert captured["version"] == flow.current_version


# ============ 冲突与不存在 ============

def test_retry_success_delivery_returns_409(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)
    r = client.post(url, json={})
    assert r.status_code == 200
    delivery_id = _deliveries(client, token, flow_id)[0]["id"]

    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 409
    assert "失败" in r.json()["detail"]


def test_retry_already_retried_returns_409(client, monkeypatch):
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=True)

    assert _retry(client, token, flow_id, delivery_id).status_code == 200
    # 同一原始记录再次重试：已标记 → 409
    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 409
    assert "重试" in r.json()["detail"]


def test_retry_unknown_delivery_returns_404(client, monkeypatch):
    token = _login(client)
    flow_id, _ = _make_failed_delivery(client, token, monkeypatch)
    r = _retry(client, token, flow_id, 999999)
    assert r.status_code == 404


def test_retry_cross_flow_delivery_returns_404(client, monkeypatch):
    """A 流程重试 B 流程的投递 id → 404（不泄露存在性）。"""
    token = _login(client)
    flow_a = _make_flow(client, token, name="A 流程")
    _make_webhook(client, token, flow_a)
    flow_b, delivery_b = _make_failed_delivery(client, token, monkeypatch)

    r = _retry(client, token, flow_a, delivery_b)
    assert r.status_code == 404


def test_retry_without_webhook_returns_404(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200
    r = _retry(client, token, flow_id, 1)
    assert r.status_code == 404
    assert "Webhook" in r.json()["detail"]


def test_retry_legacy_delivery_without_run_returns_409(client):
    """存量库老记录 run_id 为 NULL：无载荷可复用 → 409 明确拒绝。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    from app.db import SessionLocal
    from app.models import Flow, WebhookDelivery

    with SessionLocal() as db:
        flow = db.query(Flow).filter(Flow.id == flow_id).first()
        w = flow.webhook
        d = WebhookDelivery(
            webhook_id=w.id, status="failed", attempts=1, latency_ms=0,
            response_status=500, response_snippet="旧记录", run_id=None,
        )
        db.add(d)
        db.commit()
        delivery_id = d.id

    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 409
    assert "运行记录" in r.json()["detail"]


def test_retry_archived_flow_returns_403(client, monkeypatch):
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch)

    r = client.patch(f"/api/flows/{flow_id}", json={"archived": True}, headers=_auth(token))
    assert r.status_code == 200, r.text

    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 403
    assert "归档" in r.json()["detail"]


# ============ 鉴权与归属 ============

def test_retry_requires_auth_and_ownership(client, monkeypatch):
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch)

    # 未登录 → 401
    r = client.post(f"/api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry")
    assert r.status_code == 401

    # 他人流程 → 404（非管理员不可见；管理员建号后以该用户身份访问）
    r = client.post(
        "/api/users",
        json={"username": "other", "password": "other123", "nickname": "他人"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "other", "password": "other123"})
    assert r.status_code == 200
    other_token = r.json()["access_token"]
    r = _retry(client, other_token, flow_id, delivery_id)
    assert r.status_code == 404


# ============ 重试再次失败 ============

def test_retry_failure_records_new_failed_row_and_audit(client, monkeypatch):
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=False)

    r = _retry(client, token, flow_id, delivery_id)
    assert r.status_code == 400
    assert "数据源不可用" in r.json()["detail"]
    assert int(r.headers["X-DataSail-Run-Id"]) > 0

    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 5
    top = rows[0]
    assert top["status"] == "failed"
    assert top["attempts"] == 5
    assert top["response_status"] == 400
    assert "数据源不可用" in top["response_snippet"]
    # 原记录仍标记已重试（可从新失败记录继续重试）
    orig = next(x for x in rows if x["id"] == delivery_id)
    assert orig["retried_at"] is not None

    # 审计仍落（重试尝试已发生），状态=failed
    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        audits = (
            db.query(AuditLog)
            .filter(AuditLog.action == "retry", AuditLog.resource_type == "webhook_delivery")
            .all()
        )
    assert len(audits) == 1
    assert audits[0].detail["status"] == "failed"

    # 运行历史落 error（重试失败不改原 error 运行）
    runs = client.get("/api/runs?source=webhook", headers=_auth(token)).json()
    assert runs["total"] == 2
    assert runs["items"][0]["status"] == "error"


# ============ 并发幂等 ============

def test_retry_concurrent_click_only_executes_once(client, monkeypatch):
    """并发点击同一投递：认领式幂等——只有一个请求真正执行投递，其余 409。"""
    token = _login(client)
    flow_id, delivery_id = _make_failed_delivery(client, token, monkeypatch)

    entered = threading.Event()
    release = threading.Event()
    calls: dict = {"n": 0}
    _patch_attempt(monkeypatch, ok=True, block=release, entered=entered, calls=calls)

    results: dict = {}

    def _post(key: str):
        results[key] = _retry(client, token, flow_id, delivery_id)

    t1 = threading.Thread(target=_post, args=("r1",))
    t2 = threading.Thread(target=_post, args=("r2",))
    t1.start()
    assert entered.wait(10), "第一个重试请求未进入投递执行"
    t2.start()
    t2.join(15)
    assert not t2.is_alive(), "第二个请求应被幂等拒绝并返回"
    assert results["r2"].status_code == 409

    release.set()
    t1.join(15)
    assert not t1.is_alive()
    assert results["r1"].status_code == 200, results["r1"].text

    # 只有一次投递执行；只产生一条新投递记录（5 条），原记录已标记
    assert calls["n"] == 1
    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 5
    assert rows[0]["status"] == "success"
    assert next(x for x in rows if x["id"] == delivery_id)["retried_at"] is not None
