"""Run39-B：Webhook 连续失败自动停用熔断（对标调度 Run30-F）。

覆盖验收逐条：
- 连续失败 N 次（N=阈值，默认 10，测试 monkeypatch 缩短）→ 自动 enabled=False
  + 审计（action=webhook_auto_disable，resource=webhook）+ 站内通知
  （kind=webhook_auto_disabled，注明次数/阈值与手动恢复方式）；
- 中途成功 → 计数清零不停用；
- 手动重新生成（既有恢复路径，替换行）→ 新 Webhook 启用且计数 0，旧 URL 失效；
- 未达阈值不停用（计数累积、无审计、无通知）；
- 与 Run36-B 手动重试交互：重试失败同样计入连续失败（可触发熔断），重试成功归零；
- 一次触发内多次重试尝试只算 1 次「最终失败」（4 次尝试只 +1）。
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


def _dsl(failing: bool) -> dict:
    """failing=True：sql_source 引用不存在的数据源（每次运行必然失败）。"""
    if failing:
        return {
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
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a"], "rows": [{"a": 1}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_flow(client, token: str, *, failing: bool = False) -> int:
    r = client.post("/api/flows", json={"name": "回归流程", "dsl": _dsl(failing)}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow_id


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _webhook_info(client, token: str, flow_id: int) -> dict:
    r = client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _fail_trigger(client, url: str, flow_id: int, token: str) -> dict:
    """触发一次必然失败：4 次尝试全挂 + 连续失败计数 +1，返回触发后 webhook 状态。"""
    r = client.post(url, json={})
    assert r.status_code == 400, r.text
    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is True  # 计数累积阶段不影响启用态
    return info


# ============ 1) 达阈值自动停用 + 审计 + 通知落库 ============

def test_webhook_auto_disable_at_threshold(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    # 退避缩短为 0（重试逻辑不变，避免测试等 36s）；阈值缩短为 3
    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    monkeypatch.setattr(webhooks_mod, "WEBHOOK_AUTO_DISABLE_THRESHOLD", 3)

    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    # 前 2 次失败：计数累积但不停用
    for n in (1, 2):
        info = _fail_trigger(client, url, flow_id, token)
        assert info["consecutive_failures"] == n

    # 第 3 次失败 → 熔断：自动停用 + 计数停在第 3
    r = client.post(url, json={})
    assert r.status_code == 400, r.text
    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is False
    assert info["consecutive_failures"] == 3

    # 停用后触发 → 404（「不存在或已停用」语义复用，不再白跑重试）
    r = client.post(url, json={})
    assert r.status_code == 404
    assert "已停用" in r.json()["detail"]

    # 审计：system 行为，action=webhook_auto_disable，resource=webhook
    r = client.get("/api/admin/audit-logs?action=webhook_auto_disable", headers=_auth(token))
    assert r.status_code == 200
    audits = [
        a
        for a in r.json()["items"]
        if a["detail"].get("flow_id") == flow_id and a["detail"].get("reason") == "auto_disable"
    ]
    assert len(audits) == 1
    detail = audits[0]["detail"]
    assert detail["consecutive_failures"] == 3
    assert detail["threshold"] == 3
    assert detail["flow_id"] == flow_id

    # 站内通知：kind=webhook_auto_disabled，文案注明次数/阈值与恢复方式
    r = client.get("/api/notifications", headers=_auth(token))
    assert r.status_code == 200
    notices = [n for n in r.json()["items"] if n["kind"] == "webhook_auto_disabled" and n["flow_id"] == flow_id]
    assert len(notices) == 1
    assert "已自动停用" in notices[0]["title"]
    assert "连续失败 3 次" in notices[0]["body"] and "阈值 3" in notices[0]["body"]
    assert "重新生成" in notices[0]["body"]  # 手动恢复方式

    # 类型筛选端点（前端通知中心按 kind 计未读）认得新 kind
    r = client.get("/api/notifications?kind=webhook_auto_disabled", headers=_auth(token))
    assert r.status_code == 200
    assert all(n["kind"] == "webhook_auto_disabled" for n in r.json()["items"])

    # 一次触发内 4 次重试尝试只算 1 次最终失败（3 次触发共 12 条投递日志）
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.json()["total"] == 12


# ============ 2) 中途成功 → 计数清零不停用 ============

def test_webhook_success_midway_clears_counter(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    _fail_trigger(client, url, flow_id, token)
    _fail_trigger(client, url, flow_id, token)
    assert _webhook_info(client, token, flow_id)["consecutive_failures"] == 2

    # 修好流程（换成功 DSL + 发布 v2）→ 触发成功 → 计数归零
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "回归流程", "description": "", "dsl": _dsl(failing=False)},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text

    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is True
    assert info["consecutive_failures"] == 0


# ============ 3) 手动重新生成（既有恢复路径）→ 计数重置 ============

def test_webhook_regen_after_auto_disable_resets(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    monkeypatch.setattr(webhooks_mod, "WEBHOOK_AUTO_DISABLE_THRESHOLD", 2)

    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    _fail_trigger(client, url, flow_id, token)
    r = client.post(url, json={})
    assert r.status_code == 400
    assert _webhook_info(client, token, flow_id)["enabled"] is False

    # 重新生成 → 新 Webhook 启用且计数 0；旧 URL 失效（替换语义）
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    new_url = r.json()["url"]
    assert new_url != url

    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is True
    assert info["consecutive_failures"] == 0

    r = client.post(url, json={})
    assert r.status_code == 404  # 旧 token 已失效


# ============ 4) 未达阈值不停用（无审计、无通知） ============

def test_webhook_below_threshold_stays_enabled(client, monkeypatch):
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    # 默认阈值 10：2 次失败远未达阈值
    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    _fail_trigger(client, url, flow_id, token)
    _fail_trigger(client, url, flow_id, token)
    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is True
    assert info["consecutive_failures"] == 2

    # 无熔断审计、无自动停用通知（run_failed 失败通知存在但不同 kind）
    r = client.get("/api/admin/audit-logs?action=webhook_auto_disable", headers=_auth(token))
    assert r.json().get("total", 0) == 0
    r = client.get("/api/notifications", headers=_auth(token))
    assert all(n["kind"] != "webhook_auto_disabled" for n in r.json()["items"])


# ============ 5) 与 Run36-B 手动重试交互 ============

def test_webhook_manual_retry_failure_counts_toward_fuse(client, monkeypatch):
    """手动重试失败同样计入连续失败（与触发链路同口径）。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    monkeypatch.setattr(webhooks_mod, "WEBHOOK_AUTO_DISABLE_THRESHOLD", 2)

    token = _login(client)
    flow_id = _make_flow(client, token, failing=True)
    url = _make_webhook(client, token, flow_id)

    _fail_trigger(client, url, flow_id, token)
    assert _webhook_info(client, token, flow_id)["consecutive_failures"] == 1

    # 手动重试一条失败投递 → 仍失败 → 计数 +1 达阈值 → 自动停用
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    delivery_id = r.json()["items"][0]["id"]  # 最新一条（新 → 旧）
    r = client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry", headers=_auth(token)
    )
    assert r.status_code == 400, r.text

    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is False
    assert info["consecutive_failures"] == 2

    # 熔断通知也由「重试失败」这条路径触发
    r = client.get("/api/notifications", headers=_auth(token))
    notices = [n for n in r.json()["items"] if n["kind"] == "webhook_auto_disabled" and n["flow_id"] == flow_id]
    assert len(notices) == 1


def test_webhook_manual_retry_success_resets_counter(client, monkeypatch):
    """手动重试成功 → 连续失败计数归零。"""
    import app.routers.webhooks as webhooks_mod

    monkeypatch.setattr(webhooks_mod, "RETRY_BACKOFFS", (0, 0, 0))
    real_build_engine = webhooks_mod.build_engine

    class _FlakyEngine:
        """前 fail_times 次 run 抛网络类异常，之后委托真实引擎（跨多次触发共享）。"""

        def __init__(self, inner, fail_times: int):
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
        if "engine" not in shared:
            shared["engine"] = _FlakyEngine(real_build_engine(db, **kwargs), fail_times=8)
        return shared["engine"]

    monkeypatch.setattr(webhooks_mod, "build_engine", _flaky_build)

    token = _login(client)
    flow_id = _make_flow(client, token)  # 好流程（引擎前 8 次调用人为失败）
    url = _make_webhook(client, token, flow_id)

    # 触发 2 次：每次 4 次尝试全挂（8 次失败）→ 计数 2
    for _ in range(2):
        r = client.post(url, json={})
        assert r.status_code == 500, r.text
    assert _webhook_info(client, token, flow_id)["consecutive_failures"] == 2

    # 手动重试最新失败投递 → 引擎第 9 次调用成功 → 计数归零
    r = client.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    delivery_id = r.json()["items"][0]["id"]
    r = client.post(
        f"/api/flows/{flow_id}/webhook/deliveries/{delivery_id}/retry", headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    info = _webhook_info(client, token, flow_id)
    assert info["enabled"] is True
    assert info["consecutive_failures"] == 0
