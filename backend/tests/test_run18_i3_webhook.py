"""I3 Webhook 投递保障：失败重试（指数退避）+ 投递日志落库。

覆盖：
- 成功只记 1 次尝试（deliveries 单条 + 运行历史照旧）
- 失败 → 重试 3 次（共 4 次尝试）→ 站内通知落库（run_failed 事件源，1h 去重）
- 重试后成功（第 2 次尝试成功 → 2 条日志，最后一次 success）
- deliveries 列表端点：鉴权（未登录 401 / 非归属 404）、结构、最近 20 条上限
- 撤销 webhook 后投递日志级联清理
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


def _make_flow(client, token: str, *, failing: bool = False) -> int:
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
    r = client.post("/api/flows", json={"name": "回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _deliveries(client, token: str, flow_id: int) -> list[dict]:
    """投递日志（Run26-B 起返回 {items, total, offset, limit}，helper 解包 items）。"""
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ============ 成功：只记 1 次尝试 ============

def test_webhook_success_logs_single_delivery(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output"]["count"] == 2
    # M2：成功响应带 run_id，且与运行历史一致；N4：recorded 标记 + 与历史最新一条一致
    assert isinstance(data["run_id"], int)
    assert data["run_id"] > 0
    assert data["recorded"] is True
    assert data["duration_ms"] >= 0
    runs = client.get("/api/runs?source=webhook", headers=_auth(token)).json()
    assert runs["items"][0]["id"] == data["run_id"]

    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 1
    d = rows[0]
    assert d["status"] == "success"
    assert d["attempts"] == 1
    assert d["response_status"] == 200
    assert d["response_snippet"] == ""
    assert d["latency_ms"] >= 0
    assert d["created_at"] is not None

    # 运行历史照旧：source=webhook 一条，且 run_id 与触发响应一致
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["id"] == data["run_id"]


# ============ 失败：重试 3 次 → 通知落库 ============

def test_webhook_retry_backoffs_default_spec(client):
    """生产默认退避锁定需求：1s/5s/30s（测试中统一 monkeypatch 缩短）。"""
    import app.routers.webhooks as webhooks_mod

    assert webhooks_mod.RETRY_BACKOFFS == (1, 5, 30)


def test_webhook_failure_retries_then_notifies(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    # 退避缩短为 0（重试逻辑不变，避免测试等 36s）
    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))

    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    r = client.post(url, json={})
    assert r.status_code == 400, r.text
    assert "数据源" in r.json()["detail"]
    # N4：失败路径响应头带 run_id（记录已落），body 形状不变
    run_id = int(r.headers["X-DataSail-Run-Id"])
    assert run_id > 0

    # 每次尝试落一条：1 初始 + 3 重试 = 4 条，全部 failed，序号 1..4
    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 4
    assert [d["attempts"] for d in rows] == [4, 3, 2, 1]  # 新 → 旧
    assert all(d["status"] == "failed" for d in rows)
    assert all(d["response_status"] == 400 for d in rows)
    assert all(d["response_snippet"] for d in rows)  # 失败原因片段
    assert all(d["created_at"] for d in rows)

    # 站内通知：run_failed 事件源，同流程 1h 去重
    r = client.get("/api/notifications", headers=_auth(token))
    assert r.status_code == 200
    failed_notices = [n for n in r.json()["items"] if n["kind"] == "run_failed" and n["flow_id"] == flow_id]
    assert len(failed_notices) == 1
    assert "回归流程" in failed_notices[0]["title"]
    assert "数据源" in failed_notices[0]["body"]

    # 运行历史：最后一次失败落一条 error 记录
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.status_code == 200
    runs = [x for x in r.json()["items"] if x["flow_id"] == flow_id]
    assert len(runs) == 1
    assert runs[0]["status"] == "error"
    assert runs[0]["id"] == run_id  # N4：响应头 run_id 与落库记录一致

    # 再去重：1 小时内重复失败不再刷通知（去重策略与 open 端口一致）
    r = client.post(url, json={})
    assert r.status_code == 400
    r = client.get("/api/notifications", headers=_auth(token))
    assert len([n for n in r.json()["items"] if n["kind"] == "run_failed" and n["flow_id"] == flow_id]) == 1


def test_webhook_retry_succeeds_on_second_attempt(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    real_build_engine = webhooks_mod.build_engine

    class _FlakyEngine:
        """前 fail_times 次 run 抛网络类异常，之后委托真实引擎。"""

        def __init__(self, inner, fail_times: int = 1):
            self.inner = inner
            self.fail_times = fail_times
            self.calls = 0

        def run(self, flow, params=None):
            self.calls += 1
            if self.calls <= self.fail_times:
                raise RuntimeError("外部服务暂时不可用")
            return self.inner.run(flow, params)

    shared: dict = {}

    def _flaky_build(db, **kwargs):
        # 同一实例跨多次尝试复用（否则 fail 计数每次归零，永远失败）
        # **kwargs：L2 起 build_engine 带 cancel_check，透传给真实构造
        if "engine" not in shared:
            shared["engine"] = _FlakyEngine(real_build_engine(db, **kwargs))
        return shared["engine"]

    monkeypatch.setattr(webhooks_mod, "build_engine", _flaky_build)

    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)

    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    assert r.json()["output"]["count"] == 2

    # 2 条日志：第 1 次 failed（500 网络异常），第 2 次 success
    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 2
    assert rows[0]["attempts"] == 2 and rows[0]["status"] == "success"
    assert rows[0]["response_status"] == 200
    assert rows[1]["attempts"] == 1 and rows[1]["status"] == "failed"
    assert rows[1]["response_status"] == 500
    assert "外部服务暂时不可用" in rows[1]["response_snippet"]

    # 失败尝试不产生站内通知（最终成功），运行历史只记成功那次
    r = client.get("/api/notifications", headers=_auth(token))
    assert all(n["kind"] != "run_failed" for n in r.json()["items"])
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.json()["total"] == 1


# ============ deliveries 列表端点：鉴权 / 结构 / 上限 ============

def test_webhook_deliveries_requires_auth_and_ownership(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    url = _make_webhook(client, token, flow_id)
    client.post(url, json={})  # 留 1 条投递日志

    # 未登录 → 401
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries")
    assert r.status_code == 401

    # 非归属用户 → 404（不泄露存在性）
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    t2 = _login(client, "alice", "pass123456")
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(t2))
    assert r.status_code == 404

    # 归属用户 → 200 + 结构完整（Run36-B：投递行新增 run_id/retried_at）
    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 1
    assert set(rows[0].keys()) == {
        "id", "webhook_id", "status", "attempts",
        "latency_ms", "response_status", "response_snippet", "created_at",
        "run_id", "retried_at",
    }

    # 撤销 webhook → 日志级联清理，端点恢复「尚未生成」
    r = client.delete(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 204
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 404
    assert r.json()["detail"] == "尚未生成 Webhook"


def test_webhook_deliveries_no_webhook_404(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 404
    assert r.json()["detail"] == "尚未生成 Webhook"


def test_webhook_deliveries_limit_20(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    # 6 次失败调用 × 4 次尝试 = 24 条 > 20 上限
    for _ in range(6):
        r = client.post(url, json={})
        assert r.status_code == 400

    rows = _deliveries(client, token, flow_id)
    assert len(rows) == 20
    # 新 → 旧：第一条是最近一次调用的第 4 次尝试
    assert rows[0]["attempts"] == 4
    assert rows[0]["id"] > rows[-1]["id"]
    # 站内通知仍只有 1 条（1h 去重）
    r = client.get("/api/notifications", headers=_auth(token))
    assert len([n for n in r.json()["items"] if n["kind"] == "run_failed" and n["flow_id"] == flow_id]) == 1


# ============ Run26-B：offset/limit 分页 ============

def test_webhook_deliveries_pagination(client, monkeypatch):
    """造 25 条投递（24 次失败尝试 + 1 次成功）→ 默认第一页 20 条 → offset=20 拿剩余 5 条 → total=25。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    real_build_engine = webhooks_mod.build_engine

    class _FlakyEngine:
        """前 24 次尝试抛网络类异常（24 条 failed），之后委托真实引擎（1 条 success）。"""

        def __init__(self, inner):
            self.inner = inner
            self.calls = 0

        def run(self, flow, params=None):
            self.calls += 1
            if self.calls <= 24:
                raise RuntimeError("外部服务暂时不可用")
            return self.inner.run(flow, params)

    shared: dict = {}

    def _flaky_build(db, **kwargs):
        if "engine" not in shared:
            shared["engine"] = _FlakyEngine(real_build_engine(db, **kwargs))
        return shared["engine"]

    monkeypatch.setattr(webhooks_mod, "build_engine", _flaky_build)

    token = _login(client)
    flow_id = _make_flow(client, token)  # 成功流程（constant → output）
    url = _make_webhook(client, token, flow_id)

    # 25 条 = 6 次失败调用 × 4 次尝试（24 条，网络异常 → 500）+ 第 7 次调用第 1 次尝试成功（1 条）
    for _ in range(6):
        r = client.post(url, json={})
        assert r.status_code == 500, r.text
    r = client.post(url, json={})
    assert r.status_code == 200, r.text

    # 默认参数：limit=20, offset=0 → 第一页 20 条，total=25
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["offset"] == 0 and body["limit"] == 20
    assert body["total"] == 25
    assert len(body["items"]) == 20
    assert body["items"][0]["status"] == "success"  # 最新一条是成功触发

    # offset=20 → 剩余 5 条（新 → 旧延续，无重叠）
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?offset=20", headers=_auth(token))
    assert r.status_code == 200
    body2 = r.json()
    assert body2["offset"] == 20 and body2["limit"] == 20
    assert body2["total"] == 25
    assert len(body2["items"]) == 5
    ids1 = [d["id"] for d in body["items"]]
    ids2 = [d["id"] for d in body2["items"]]
    assert set(ids1).isdisjoint(ids2)
    assert min(ids1) > max(ids2)  # 第一页最新，第二页更早

    # limit 显式传 25 → 一页拿全（含 offset 回显）
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?limit=25&offset=3", headers=_auth(token))
    assert r.status_code == 200
    body3 = r.json()
    assert body3["offset"] == 3 and body3["limit"] == 25
    assert len(body3["items"]) == 22

    # limit 上限 100 / 下限 1 由 Query 约束：超界 422
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?limit=101", headers=_auth(token))
    assert r.status_code == 422
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?limit=0", headers=_auth(token))
    assert r.status_code == 422
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries?offset=-1", headers=_auth(token))
    assert r.status_code == 422


def test_webhook_deliveries_pagination_empty(client):
    """无投递日志时：items 空数组 + total=0，结构完整。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body == {"items": [], "total": 0, "offset": 0, "limit": 20}
