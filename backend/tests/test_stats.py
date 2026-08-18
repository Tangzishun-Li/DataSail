"""运行监控统计 API：聚合 flow_runs 验证按天/成功率/耗时/Top 流程/来源/限流。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.models import Flow, FlowRun

SHANGHAI = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")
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


def _seed_run(
    db,
    *,
    flow_id: int | None = None,
    source: str = "open",
    status: str = "ok",
    duration_ms: int = 100,
    days_ago: int = 0,
    version: str = "v1",
):
    """插入一条运行记录：上海正午时间落库，保证「days_ago 天前」在窗口内的日桶稳定。"""
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
    db.add(
        FlowRun(
            flow_id=flow_id,
            version=version,
            source=source,
            status=status,
            duration_ms=duration_ms,
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


def test_overview_requires_auth(client):
    assert client.get("/api/stats/overview").status_code == 401


def test_overview_invalid_days(client, tmp_path):
    """F6：days 白名单 {1,7,14,30,90}，白名单外一律 422。"""
    token = _login(client)
    h = _auth(token)
    # 越界
    assert client.get("/api/stats/overview?days=0", headers=h).status_code == 422
    assert client.get("/api/stats/overview?days=91", headers=h).status_code == 422
    assert client.get("/api/stats/overview?days=-7", headers=h).status_code == 422
    # 白名单外（1..90 之间但不在集合内）
    assert client.get("/api/stats/overview?days=45", headers=h).status_code == 422
    assert client.get("/api/stats/overview?days=2", headers=h).status_code == 422
    # 白名单内
    for d in (1, 7, 14, 30, 90):
        r = client.get(f"/api/stats/overview?days={d}", headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["days"] == d


def test_overview_empty_db(client):
    token = _login(client)
    data = client.get("/api/stats/overview?days=7", headers=_auth(token)).json()
    assert data["days"] == 7
    assert data["summary"] == {
        "runs": 0, "success": 0, "failed": 0, "rate_limited": 0,
        "success_rate": 0, "avg_duration_ms": 0,
    }
    assert len(data["daily"]) == 7
    assert all(d["runs"] == 0 for d in data["daily"])
    assert data["top_flows"] == []
    assert data["sources"] == [
        {"source": "open", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "debug", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "schedule", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "webhook", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "rerun", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "share", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
    ]


def test_overview_daily_summary_and_ratelimit(client):
    token = _login(client)
    db = db_module.SessionLocal()
    # 今天：2 ok（100/300ms）+ 1 error（50ms）；昨天：1 ok + 1 rate_limited；前天：1 ok
    _seed_run(db, status="ok", duration_ms=100, days_ago=0)
    _seed_run(db, status="ok", duration_ms=300, days_ago=0)
    _seed_run(db, status="error", duration_ms=50, days_ago=0)
    _seed_run(db, status="ok", duration_ms=200, days_ago=1)
    _seed_run(db, status="rate_limited", duration_ms=0, days_ago=1)
    _seed_run(db, status="ok", duration_ms=400, days_ago=2)
    db.close()

    data = client.get("/api/stats/overview?days=7", headers=_auth(token)).json()
    s = data["summary"]
    assert s["runs"] == 6
    assert s["success"] == 4
    assert s["failed"] == 1
    assert s["rate_limited"] == 1
    assert s["success_rate"] == round(4 / 6, 4)
    assert s["avg_duration_ms"] == round((100 + 300 + 50 + 200 + 0 + 400) / 6)

    today = data["daily"][-1]
    assert today["runs"] == 3 and today["success"] == 2 and today["failed"] == 1
    assert today["avg_duration_ms"] == round((100 + 300 + 50) / 3)
    assert data["daily"][-2]["runs"] == 2 and data["daily"][-2]["rate_limited"] == 1
    assert data["daily"][-3]["runs"] == 1
    assert data["daily"][0]["runs"] == 0  # 窗口内最远一天无数据


def test_overview_days_window(client):
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, status="ok", days_ago=10)  # 10 天前：7 天窗口外、30 天窗口内
    _seed_run(db, status="ok", days_ago=29)
    db.close()

    h = _auth(token)
    d7 = client.get("/api/stats/overview?days=7", headers=h).json()
    assert d7["summary"]["runs"] == 0

    d30 = client.get("/api/stats/overview?days=30", headers=h).json()
    assert d30["summary"]["runs"] == 2
    assert len(d30["daily"]) == 30
    assert d30["daily"][-11]["runs"] == 1  # 10 天前
    assert d30["daily"][-30]["runs"] == 1  # 29 天前
    assert d30["daily"][-10]["runs"] == 0  # 9 天前无数据


def test_overview_days_1_and_90_window(client):
    """F6：days=1 只含今天、days=90 覆盖 89 天前；daily 序列长度与窗口一致。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, status="ok", days_ago=0)
    _seed_run(db, status="ok", days_ago=89)
    db.close()

    h = _auth(token)
    d1 = client.get("/api/stats/overview?days=1", headers=h).json()
    assert len(d1["daily"]) == 1
    assert d1["summary"]["runs"] == 1  # 89 天前不在 1 天窗口

    d90 = client.get("/api/stats/overview?days=90", headers=h).json()
    assert len(d90["daily"]) == 90
    assert d90["summary"]["runs"] == 2
    assert d90["daily"][-1]["runs"] == 1  # 今天
    assert d90["daily"][-90]["runs"] == 1  # 89 天前

    d14 = client.get("/api/stats/overview?days=14", headers=h).json()
    assert len(d14["daily"]) == 14
    assert d14["summary"]["runs"] == 1  # 89 天前不在 14 天窗口


def test_overview_top_flows(client):
    token = _login(client)
    db = db_module.SessionLocal()
    f1 = Flow(name="订单查询", dsl={"nodes": [], "edges": []}, current_version="v1")
    f2 = Flow(name="报表导出", dsl={"nodes": [], "edges": []}, current_version="v1")
    db.add_all([f1, f2])
    db.commit()
    db.refresh(f1)
    db.refresh(f2)

    for i in range(5):  # 订单查询：5 次（1 失败）
        _seed_run(db, flow_id=f1.id, status="ok" if i else "error", duration_ms=100, days_ago=i % 3)
    for i in range(2):  # 报表导出：2 次全成功
        _seed_run(db, flow_id=f2.id, status="ok", duration_ms=500, days_ago=i)
    db.close()

    top = client.get("/api/stats/overview?days=7", headers=_auth(token)).json()["top_flows"]
    assert [t["flow_id"] for t in top] == [f1.id, f2.id]
    assert top[0]["flow_name"] == "订单查询"
    assert top[0]["runs"] == 5 and top[0]["failures"] == 1
    assert top[0]["success_rate"] == round(4 / 5, 4)
    assert top[1]["flow_name"] == "报表导出"
    assert top[1]["runs"] == 2 and top[1]["failures"] == 0
    assert top[1]["avg_duration_ms"] == 500


def test_overview_sources_distribution(client):
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, source="open", days_ago=0)
    _seed_run(db, source="open", days_ago=0)
    _seed_run(db, source="debug", days_ago=0)
    _seed_run(db, source="schedule", days_ago=1)
    db.close()

    sources = client.get("/api/stats/overview?days=7", headers=_auth(token)).json()["sources"]
    assert sources == [
        {"source": "open", "runs": 2, "ok": 2, "failed": 0, "rate_limited": 0},
        {"source": "debug", "runs": 1, "ok": 1, "failed": 0, "rate_limited": 0},
        {"source": "schedule", "runs": 1, "ok": 1, "failed": 0, "rate_limited": 0},
        {"source": "webhook", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "rerun", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
        {"source": "share", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0},
    ]


# ---------- J4：运行趋势 /api/stats/trend ----------

def test_trend_requires_auth(client):
    assert client.get("/api/stats/trend").status_code == 401


def test_trend_invalid_days(client):
    """J4：days 白名单 {1,7,14,30,90}（与 overview 一致），白名单外一律 422。"""
    token = _login(client)
    h = _auth(token)
    for bad in (0, 91, -7, 2, 45):
        assert client.get(f"/api/stats/trend?days={bad}", headers=h).status_code == 422
    for d in (1, 7, 14, 30, 90):
        r = client.get(f"/api/stats/trend?days={d}", headers=h)
        assert r.status_code == 200, r.text
        assert len(r.json()) == d


def test_trend_daily_aggregation(client):
    """J4：7 天聚合正确——success/failed/avg_ms 口径与 overview 一致（rate_limited 不计 failed）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, status="ok", duration_ms=100, days_ago=0)
    _seed_run(db, status="ok", duration_ms=300, days_ago=0)
    _seed_run(db, status="error", duration_ms=50, days_ago=0)
    _seed_run(db, status="ok", duration_ms=200, days_ago=1)
    _seed_run(db, status="rate_limited", duration_ms=0, days_ago=1)
    _seed_run(db, status="ok", duration_ms=400, days_ago=2)
    db.close()

    trend = client.get("/api/stats/trend?days=7", headers=_auth(token)).json()
    assert len(trend) == 7
    today = trend[-1]
    assert today["runs"] == 3 and today["success"] == 2 and today["failed"] == 1
    assert today["avg_ms"] == round((100 + 300 + 50) / 3)
    yesterday = trend[-2]
    # rate_limited 计入 runs，但不计 success/failed；avg 含全部运行（rate_limited 0ms）
    assert yesterday["runs"] == 2 and yesterday["success"] == 1 and yesterday["failed"] == 0
    assert yesterday["avg_ms"] == round((200 + 0) / 2)
    assert trend[-3]["runs"] == 1 and trend[-3]["success"] == 1 and trend[-3]["avg_ms"] == 400
    assert trend[0]["runs"] == 0 and trend[0]["avg_ms"] == 0  # 空桶补齐


def test_trend_30_days_window(client):
    """J4：30 天窗口——7 天窗口外、30 天内的记录计入，序列长度与位置正确。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, status="ok", duration_ms=100, days_ago=10)
    _seed_run(db, status="error", duration_ms=250, days_ago=29)
    db.close()

    trend = client.get("/api/stats/trend?days=30", headers=_auth(token)).json()
    assert len(trend) == 30
    assert trend[-11]["runs"] == 1 and trend[-11]["success"] == 1  # 10 天前
    assert trend[-30]["runs"] == 1 and trend[-30]["failed"] == 1
    assert trend[-30]["avg_ms"] == 250  # 29 天前
    assert trend[-10]["runs"] == 0  # 9 天前无数据

    d7 = client.get("/api/stats/trend?days=7", headers=_auth(token)).json()
    assert all(x["runs"] == 0 for x in d7)  # 两条记录都在 7 天窗口外


def test_trend_empty_db(client):
    """J4：空库 → 连续补零序列，前端可据 runs==0 显示占位文案。"""
    token = _login(client)
    trend = client.get("/api/stats/trend?days=7", headers=_auth(token)).json()
    assert len(trend) == 7
    assert all(
        t["runs"] == 0 and t["success"] == 0 and t["failed"] == 0 and t["avg_ms"] == 0
        for t in trend
    )
