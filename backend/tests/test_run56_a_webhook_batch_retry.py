"""Run56-A Webhook 失败投递批量重试（POST /webhook/deliveries/batch-retry）。

- ids 非空 ≤100 去重；逐条复用单条 retry 语义（仅 failed 未重试可执行）；
  不存在/跨流程 → skipped(not_found)、非 failed → skipped(not_failed)、
  缺原运行/流程运行中/已重试 → skipped(no_run / flow_busy / already_retried)；
- 至少重试 1 条 → 200 {retried, skipped}；全跳过 → 404 带 detail；
- 审计一行 action=webhook_delivery_batch_retry（count/skipped/delivery_ids，
  不落 token/请求体/入参）；不产生单条 action=retry 审计。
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


def _batch_retry(client, token: str, flow_id: int, ids: list[int]):
    return client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/batch-retry",
        json={"ids": ids},
        headers=_auth(token),
    )


def _make_failed_delivery(client, token: str, monkeypatch) -> tuple[int, list[dict]]:
    """造真实失败投递（failing 流程触发 → 4 次尝试全败，均带 run_id），返回 (flow_id, 投递行列表)。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)
    r = client.post(url, json={})
    assert r.status_code == 400, r.text
    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 4 and all(x["status"] == "failed" for x in rows)
    return flow_id, rows


def _make_success_delivery(client, token: str, flow_id: int) -> dict:
    """给已有 webhook 的流程直插一条 success 投递（真实触发只会失败——流程是 failing 的）。"""
    from app.db import SessionLocal
    from app.models import Flow, WebhookDelivery

    with SessionLocal() as db:
        flow = db.query(Flow).filter(Flow.id == flow_id).first()
        d = WebhookDelivery(
            webhook_id=flow.webhook.id, status="success", attempts=1, latency_ms=8,
            response_status=200, response_snippet="",
        )
        db.add(d)
        db.commit()
        delivery_id = d.id
    return next(x for x in _deliveries(client, token, flow_id) if x["id"] == delivery_id)


def _patch_attempt(monkeypatch, *, ok: bool = True, calls: dict | None = None):
    """monkeypatch _attempt_delivery：默认成功（constant 输出形状），可计数。"""
    import app.routers.webhooks as webhooks_mod

    def _fake(db, flow, version_row, params, run_id, delivery_headers=None):
        if calls is not None:
            calls["n"] = calls.get("n", 0) + 1
        if ok:
            return webhooks_mod._Attempt(
                status_code=200, detail="", latency_ms=12, output={"count": 2}
            )
        return webhooks_mod._Attempt(status_code=400, detail="重试仍失败：数据源不可用", latency_ms=5)

    monkeypatch.setattr(webhooks_mod, "_attempt_delivery", _fake)


def _audits(action: str, resource: str = "webhook_delivery") -> list:
    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.action == action, AuditLog.resource_type == resource)
            .all()
        )


# ============ 成功路径 ============

def test_batch_retry_all_success(client, monkeypatch):
    """两条 failed 投递批量重试 → retried=2；各落一条新 success 记录；原记录标 retried_at。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    calls: dict = {}
    _patch_attempt(monkeypatch, ok=True, calls=calls)
    ids = [rows[0]["id"], rows[1]["id"]]

    r = _batch_retry(client, token, flow_id, ids)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["retried"] == 2
    assert data["skipped"] == []
    assert calls["n"] == 2  # 每条真正执行一次投递

    rows_after = _deliveries(client, token, flow_id)
    assert len(rows_after) == 6  # 4 原失败 + 2 新成功
    for d in rows_after[:2]:
        assert d["status"] == "success"
        assert d["attempts"] in (5, 4)  # 续接原尝试序号 +1
    for orig in rows[:2]:
        assert next(x for x in rows_after if x["id"] == orig["id"])["retried_at"] is not None
    # 未选中的两条保持可重试
    for orig in rows[2:]:
        assert next(x for x in rows_after if x["id"] == orig["id"])["retried_at"] is None


def test_batch_retry_dedup_ids(client, monkeypatch):
    """同请求重复 id 只处理一次（去重语义同 Run54-E batch-revoke）。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    calls: dict = {}
    _patch_attempt(monkeypatch, ok=True, calls=calls)
    did = rows[0]["id"]

    r = _batch_retry(client, token, flow_id, [did, did, did])
    assert r.status_code == 200, r.text
    assert r.json() == {"retried": 1, "skipped": []}
    assert calls["n"] == 1


# ============ skipped 语义 ============

def test_batch_retry_skips_success_and_unknown(client, monkeypatch):
    """混合：1 failed 重试 + 1 success 跳过(not_failed) + 1 不存在跳过(not_found) → 200。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=True)
    ok_row = _make_success_delivery(client, token, flow_id)

    r = _batch_retry(client, token, flow_id, [rows[0]["id"], ok_row["id"], 999999])
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["retried"] == 1
    assert data["skipped"] == [
        {"delivery_id": ok_row["id"], "reason": "not_failed"},
        {"delivery_id": 999999, "reason": "not_found"},
    ]


def test_batch_retry_all_skipped_returns_404(client, monkeypatch):
    """全部跳过（非 failed + 不存在）→ 404 带 detail；审计仍落一行 count=0。"""
    token = _login(client)
    flow_id, _ = _make_failed_delivery(client, token, monkeypatch)
    ok_row = _make_success_delivery(client, token, flow_id)

    r = _batch_retry(client, token, flow_id, [ok_row["id"], 999999])
    assert r.status_code == 404
    assert "没有可重试" in r.json()["detail"]

    audits = _audits("webhook_delivery_batch_retry")
    assert len(audits) == 1
    assert audits[0].detail["count"] == 0
    assert audits[0].detail["skipped"] == 2


def test_batch_retry_cross_flow_skipped_not_found(client, monkeypatch):
    """A 流程批量重试 B 流程的投递 id → skipped(not_found)（不泄露存在性），全跳过 404。"""
    token = _login(client)
    flow_a = _make_flow(client, token, name="A 流程")
    _make_webhook(client, token, flow_a)
    _, rows_b = _make_failed_delivery(client, token, monkeypatch)

    r = _batch_retry(client, token, flow_a, [rows_b[0]["id"]])
    assert r.status_code == 404
    assert r.json()["detail"] == "没有可重试的投递（所选投递均不存在、非失败状态或已重试）"
    # 审计照常留痕（不泄露 B 流程投递的存在性——仅记录被跳过的数量）
    audits = _audits("webhook_delivery_batch_retry")
    assert audits[-1].detail["skipped"] == 1 and audits[-1].detail["count"] == 0


def test_batch_retry_skips_already_retried_and_flow_busy(client, monkeypatch):
    """已重试 → skipped(already_retried)；流程被占用 → skipped(flow_busy)；均全跳过 404。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=True)
    did = rows[0]["id"]

    # 先单条重试成功 → 原记录已标记
    r = client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/{did}/retry", headers=_auth(token)
    )
    assert r.status_code == 200, r.text

    r = _batch_retry(client, token, flow_id, [did])
    assert r.status_code == 404
    assert "没有可重试" in r.json()["detail"]
    # 通过审计核对跳过原因
    audits = _audits("webhook_delivery_batch_retry")
    assert audits[-1].detail["skipped"] == 1

    # 流程互斥占用 → flow_busy 跳过（acquire_flow_run 在函数体内 import，patch 源模块）
    import app.runner as runner_mod

    monkeypatch.setattr(runner_mod, "acquire_flow_run", lambda _fid: False)
    r = _batch_retry(client, token, flow_id, [rows[1]["id"]])
    assert r.status_code == 404
    audits = _audits("webhook_delivery_batch_retry")
    assert audits[-1].detail["skipped"] == 1


def test_batch_retry_skips_no_run(client):
    """存量老记录 run_id 为 NULL：无载荷可复用 → skipped(no_run)，全跳过 404。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    from app.db import SessionLocal
    from app.models import Flow, WebhookDelivery

    with SessionLocal() as db:
        flow = db.query(Flow).filter(Flow.id == flow_id).first()
        d = WebhookDelivery(
            webhook_id=flow.webhook.id, status="failed", attempts=1, latency_ms=0,
            response_status=500, response_snippet="旧记录", run_id=None,
        )
        db.add(d)
        db.commit()
        delivery_id = d.id

    r = _batch_retry(client, token, flow_id, [delivery_id])
    assert r.status_code == 404
    assert "没有可重试" in r.json()["detail"]
    audits = _audits("webhook_delivery_batch_retry")
    assert audits[-1].detail["count"] == 0 and audits[-1].detail["skipped"] == 1


# ============ 重试再次失败 ============

def test_batch_retry_failed_again_counts_retried(client, monkeypatch):
    """重试执行了但再次失败：计 retried（新失败记录已落，可继续重试），非 skipped。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=False)
    did = rows[0]["id"]

    r = _batch_retry(client, token, flow_id, [did])
    assert r.status_code == 200, r.text
    assert r.json()["retried"] == 1 and r.json()["skipped"] == []

    rows_after = _deliveries(client, token, flow_id)
    assert len(rows_after) == 5
    top = rows_after[0]
    assert top["status"] == "failed" and top["attempts"] == 5  # 续号的新失败记录
    assert next(x for x in rows_after if x["id"] == did)["retried_at"] is not None


# ============ 参数校验 / 鉴权 / 流程闸门 ============

def test_batch_retry_validation(client):
    """空 ids / 超 100 → 422。"""
    token = _login(client)
    flow_id = _make_flow(client, token)

    r = _batch_retry(client, token, flow_id, [])
    assert r.status_code == 422
    assert "不能为空" in r.json()["detail"]

    r = _batch_retry(client, token, flow_id, list(range(1, 102)))
    assert r.status_code == 422
    assert "100" in r.json()["detail"]


def test_batch_retry_requires_auth_and_ownership(client, monkeypatch):
    """未登录 401；他人流程 → 404（get_owned_or_404 口径）。"""
    token = _login(client)
    flow_id, _ = _make_failed_delivery(client, token, monkeypatch)

    r = client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/batch-retry", json={"ids": [1]}
    )
    assert r.status_code == 401

    r = client.post(
        "/api/users",
        json={"username": "other", "password": "other123", "nickname": "他人"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "other", "password": "other123"})
    other_token = r.json()["access_token"]
    r = _batch_retry(client, other_token, flow_id, [1])
    assert r.status_code == 404


def test_batch_retry_flow_gates(client, monkeypatch):
    """未生成 Webhook / 软删除 → 404；归档 → 403（与单条 retry 一致）。"""
    token = _login(client)
    flow_id, _ = _make_failed_delivery(client, token, monkeypatch)

    # 未生成 Webhook 的流程
    flow2 = _make_flow(client, token, name="无 webhook 流程")
    r = _batch_retry(client, token, flow2, [1])
    assert r.status_code == 404 and "Webhook" in r.json()["detail"]

    # 归档 → 403
    r = client.patch(f"/api/flows/{flow_id}", json={"archived": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = _batch_retry(client, token, flow_id, [1])
    assert r.status_code == 403 and "归档" in r.json()["detail"]

    # 软删除 → 404（get_owned_or_404 先拦截，口径与单条 retry 一致）
    flow3 = _make_flow(client, token, name="待删除流程")
    _make_webhook(client, token, flow3)
    r = client.delete(f"/api/flows/{flow3}", headers=_auth(token))
    assert r.status_code == 204, r.text
    r = _batch_retry(client, token, flow3, [1])
    assert r.status_code == 404


# ============ 审计 ============

def test_batch_retry_audit_single_row(client, monkeypatch):
    """审计恰一行 action=webhook_delivery_batch_retry：count/skipped/delivery_ids；
    不落单条 retry 审计；detail 无入参/token 等敏感内容。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    _patch_attempt(monkeypatch, ok=True)
    did = rows[0]["id"]

    r = _batch_retry(client, token, flow_id, [did, rows[1]["id"], 999999])
    assert r.status_code == 200, r.text
    assert r.json()["retried"] == 2 and len(r.json()["skipped"]) == 1

    audits = _audits("webhook_delivery_batch_retry")
    assert len(audits) == 1  # 一行聚合，不做逐条
    detail = audits[0].detail
    assert detail["count"] == 2
    assert detail["skipped"] == 1
    assert set(detail["delivery_ids"]) == {did, rows[1]["id"]}
    assert detail["flow_id"] == flow_id
    # 不落敏感内容
    for key in ("params", "output", "token", "request_body", "secret"):
        assert key not in detail
    # 批量不产生单条 retry 审计
    assert len(_audits("retry")) == 0


def test_batch_retry_concurrent_no_double_execute(client, monkeypatch):
    """批量重试本身逐条认领：同一条并发单条重试只执行一次（批量跳过已认领的）。"""
    token = _login(client)
    flow_id, rows = _make_failed_delivery(client, token, monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    calls: dict = {"n": 0}

    import app.routers.webhooks as webhooks_mod

    def _fake(db, flow, version_row, params, run_id, delivery_headers=None):
        calls["n"] = calls.get("n", 0) + 1
        if calls["n"] == 1:
            entered.set()
            assert release.wait(10), "重试执行等待超时"
        return webhooks_mod._Attempt(status_code=200, detail="", latency_ms=12, output={"count": 2})

    monkeypatch.setattr(webhooks_mod, "_attempt_delivery", _fake)
    did = rows[0]["id"]
    results: dict = {}

    def _post(key: str):
        results[key] = _batch_retry(client, token, flow_id, [did])

    t1 = threading.Thread(target=_post, args=("b1",))
    t1.start()
    assert entered.wait(10), "批量重试未进入投递执行"
    # 并发单条重试同一投递：认领失败 → 409
    r2 = client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/{did}/retry", headers=_auth(token)
    )
    assert r2.status_code == 409
    release.set()
    t1.join(15)
    assert not t1.is_alive()
    assert results["b1"].status_code == 200, results["b1"].text
    assert calls["n"] == 1  # 只执行一次
