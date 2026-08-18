"""Run49-E Webhook 投递统计：GET /api/flows/{flow_id}/webhook/stats。

覆盖（对照验收清单）：
- success/failed 计数正确 + success_rate 计算（0..1，4 位小数）；
- avg_latency_ms 为全部投递 latency 均值（取整），无投递为 0；
- last_24h 窗口边界：24h 前投递不计入、窗口内计入（total/success/failed 小计）；
- 无投递记录：全零结构不报错（rate=0/latency=0/24h 全零/last_failure_at=null）；
- 尚未生成 Webhook → 404；不存在的流程 → 404；
- 越权：他人流程 404（归属隔离沿用 get_owned_or_404）；
- consecutive_failures 透传 FlowWebhook 熔断字段（0 与 N 均正确）；
- pending 恒 0（当前版本投递只落 success/failed，预留语义）。

数据造法：直接经 DB 插入 WebhookDelivery 行（status/latency_ms/created_at 精确可控），
避免依赖真实引擎执行耗时与退避时序。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


def _make_flow(client, token: str, name: str = "投递统计流程") -> int:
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
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _webhook_id(flow_id: int) -> int:
    from app import db as db_module
    from app.models import FlowWebhook

    with db_module.SessionLocal() as db:
        w = db.query(FlowWebhook).filter(FlowWebhook.flow_id == flow_id).first()
        assert w is not None
        return w.id


def _seed_deliveries(webhook_id: int, rows: list[tuple[str, int, datetime | None]]):
    """直插投递行：[(status, latency_ms, created_at), ...]（created_at 可为 None = 现在）。"""
    from app import db as db_module
    from app.models import WebhookDelivery, _now

    with db_module.SessionLocal() as db:
        for status, latency_ms, created_at in rows:
            db.add(
                WebhookDelivery(
                    webhook_id=webhook_id,
                    status=status,
                    attempts=1,
                    latency_ms=latency_ms,
                    response_status=200 if status == "success" else 500,
                    response_snippet="" if status == "success" else "外部服务暂时不可用",
                    created_at=created_at or _now(),
                )
            )
        db.commit()


def _set_consecutive_failures(flow_id: int, n: int):
    from app import db as db_module
    from app.models import FlowWebhook

    with db_module.SessionLocal() as db:
        w = db.query(FlowWebhook).filter(FlowWebhook.flow_id == flow_id).first()
        assert w is not None
        w.consecutive_failures = n
        db.commit()


def _get_stats(client, token: str, flow_id: int) -> tuple[int, dict]:
    r = client.get(f"/api/flows/{flow_id}/webhook/stats", headers=_auth(token))
    return r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else {}


def test_stats_counts_rate_and_latency(client):
    """计数/成功率/平均耗时/最近失败时间：3 成功 + 2 失败 → rate=0.6、avg=200ms。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    now = datetime.now(timezone.utc)
    _seed_deliveries(
        wid,
        [
            ("success", 100, now - timedelta(minutes=30)),
            ("success", 200, now - timedelta(minutes=20)),
            ("success", 300, now - timedelta(minutes=10)),
            ("failed", 150, now - timedelta(minutes=25)),
            ("failed", 250, now - timedelta(minutes=5)),
        ],
    )

    st, body = _get_stats(client, token, flow_id)
    assert st == 200, body
    assert body["total"] == 5
    assert body["success"] == 3
    assert body["failed"] == 2
    assert body["pending"] == 0
    assert body["success_rate"] == 0.6  # 3/5
    assert body["avg_latency_ms"] == 200  # (100+200+300+150+250)/5
    # 全部在窗口内 → 24h 小计 = 全量
    assert body["last_24h"] == {"total": 5, "success": 3, "failed": 2}
    # 最近失败 = 5 分钟前那条（比 25 分钟前更新）；SQLite 读回为 naive UTC
    expect_last_fail = (now - timedelta(minutes=5)).replace(tzinfo=None)
    assert body["last_failure_at"] is not None
    assert abs(datetime.fromisoformat(body["last_failure_at"]) - expect_last_fail) < timedelta(seconds=2)
    assert body["consecutive_failures"] == 0


def test_stats_24h_window_boundary(client):
    """24h 窗口边界：25h 前投递不计入 last_24h，23h 前计入。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    now = datetime.now(timezone.utc)
    _seed_deliveries(
        wid,
        [
            ("success", 10, now),
            ("failed", 20, now - timedelta(hours=25)),  # 窗口外
            ("success", 30, now - timedelta(hours=23)),  # 窗口内
            ("failed", 40, now - timedelta(hours=2)),
        ],
    )

    st, body = _get_stats(client, token, flow_id)
    assert st == 200, body
    assert body["total"] == 4
    assert body["success"] == 2
    assert body["failed"] == 2
    assert body["last_24h"] == {"total": 3, "success": 2, "failed": 1}  # 25h 前那条被排除


def test_stats_empty_webhook_all_zero(client):
    """无投递记录：全零结构不报错（Run58-C 起新增 days/daily 按天趋势，同样全零）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    st, body = _get_stats(client, token, flow_id)
    assert st == 200, body
    # 原字段精确匹配（向后兼容：Run49-E 字段形状不变）
    assert {k: body[k] for k in (
        "total", "success", "failed", "pending", "success_rate", "avg_latency_ms",
        "last_24h", "last_failure_at", "consecutive_failures",
    )} == {
        "total": 0,
        "success": 0,
        "failed": 0,
        "pending": 0,
        "success_rate": 0,
        "avg_latency_ms": 0,
        "last_24h": {"total": 0, "success": 0, "failed": 0},
        "last_failure_at": None,
        "consecutive_failures": 0,
    }
    # Run58-C：默认窗口 30 天，逐日补零（attempts/success/failed/latency 全 0），
    # 日期升序且末位为上海自然日「今天」
    assert body["days"] == 30
    assert len(body["daily"]) == 30
    from zoneinfo import ZoneInfo
    today_sh = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai")).date()
    assert body["daily"][-1]["date"] == today_sh.isoformat()
    assert all(d["attempts"] == 0 and d["success"] == 0 and d["failed"] == 0
               and d["avg_latency_ms"] == 0 for d in body["daily"])
    dates = [d["date"] for d in body["daily"]]
    assert dates == sorted(dates) and len(set(dates)) == 30  # 升序连续无重复


def test_stats_no_webhook_404(client):
    """尚未生成 Webhook → 404；不存在的流程 → 404。"""
    token = _login(client)
    flow_id = _make_flow(client, token)  # 未 publish/未生成 webhook

    st, body = _get_stats(client, token, flow_id)
    assert st == 404
    assert body.get("detail") == "尚未生成 Webhook"

    st2, _ = _get_stats(client, token, 999999)
    assert st2 == 404


def test_stats_ownership_404(client):
    """越权：他人流程的统计 404（不泄露存在性）。"""
    admin_token = _login(client)
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    alice_token = _login(client, "alice", "pass123456")

    flow_id = _make_flow(client, admin_token, "管理员流程")
    _make_webhook(client, admin_token, flow_id)
    _seed_deliveries(_webhook_id(flow_id), [("success", 10, None)])

    st, body = _get_stats(client, alice_token, flow_id)
    assert st == 404


def test_stats_consecutive_failures_passthrough(client):
    """熔断字段透传：FlowWebhook.consecutive_failures 直读（0 与 N 均正确）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    _seed_deliveries(_webhook_id(flow_id), [("failed", 50, None)])

    _set_consecutive_failures(flow_id, 7)
    st, body = _get_stats(client, token, flow_id)
    assert st == 200
    assert body["consecutive_failures"] == 7

    _set_consecutive_failures(flow_id, 0)
    st, body = _get_stats(client, token, flow_id)
    assert st == 200
    assert body["consecutive_failures"] == 0
