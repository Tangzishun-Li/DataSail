"""Run58-E 来源分布状态细分：/api/stats/overview sources 扩展为每来源 {runs, ok, failed, rate_limited}。

覆盖：分桶正确性（来源×状态二次统计）、补零（未出现来源零桶）、向后兼容（runs 字段保留、
Dashboard 的 sources 消费仍成立）、running 态口径、窗口边界。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.models import FlowRun

SHANGHAI = ZoneInfo("Asia/Shanghai")

# SOURCE_ORDER 全量（与后端一致）：open/debug/schedule/webhook/rerun/share
ALL_SOURCES = ["open", "debug", "schedule", "webhook", "rerun", "share"]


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
    source: str = "open",
    status: str = "ok",
    days_ago: int = 0,
):
    """插入一条运行记录：上海正午时间落库，保证「days_ago 天前」在窗口内的日桶稳定。"""
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
    db.add(
        FlowRun(
            flow_id=None,
            version="v1",
            source=source,
            status=status,
            duration_ms=100,
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


def _sources(client, token, days: int = 7) -> list[dict]:
    r = client.get(f"/api/stats/overview?days={days}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["sources"]


def test_sources_empty_all_zero_buckets(client):
    """空库：六来源全零桶（补零），且含 ok/failed/rate_limited 细分字段（向后兼容再加字段）。"""
    token = _login(client)
    src = _sources(client, token)
    assert [s["source"] for s in src] == ALL_SOURCES
    for s in src:
        assert s["runs"] == 0 and s["ok"] == 0 and s["failed"] == 0 and s["rate_limited"] == 0, s


def test_sources_status_buckets_per_source(client):
    """分桶：open 2 成功 + 1 失败、schedule 1 成功 + 1 失败 + 1 限流、webhook 1 失败、rerun 1 成功。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, source="open", status="ok")
    _seed_run(db, source="open", status="ok")
    _seed_run(db, source="open", status="error")
    _seed_run(db, source="schedule", status="ok")
    _seed_run(db, source="schedule", status="error")
    _seed_run(db, source="schedule", status="rate_limited")
    _seed_run(db, source="webhook", status="error")
    _seed_run(db, source="rerun", status="ok")
    db.close()

    src = {s["source"]: s for s in _sources(client, token)}
    assert src["open"] == {"source": "open", "runs": 3, "ok": 2, "failed": 1, "rate_limited": 0}
    assert src["schedule"] == {"source": "schedule", "runs": 3, "ok": 1, "failed": 1, "rate_limited": 1}
    assert src["webhook"] == {"source": "webhook", "runs": 1, "ok": 0, "failed": 1, "rate_limited": 0}
    assert src["rerun"] == {"source": "rerun", "runs": 1, "ok": 1, "failed": 0, "rate_limited": 0}
    # 未出现来源补零
    assert src["debug"]["runs"] == 0 and src["share"]["runs"] == 0
    # 各来源 runs == ok + failed + rate_limited（本数据集无 running）
    for s in ALL_SOURCES:
        x = src[s]
        assert x["runs"] == x["ok"] + x["failed"] + x["rate_limited"], x


def test_sources_backward_compat_runs_and_summary(client):
    """向后兼容：runs 字段语义不变（含 running），与 summary.runs 一致可交叉核对。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, source="open", status="ok")
    _seed_run(db, source="open", status="error")
    _seed_run(db, source="schedule", status="ok")
    db.close()

    r = client.get("/api/stats/overview?days=7", headers=_auth(token))
    body = r.json()
    src = {s["source"]: s for s in body["sources"]}
    assert src["open"]["runs"] == 2
    assert src["schedule"]["runs"] == 1
    assert sum(s["runs"] for s in body["sources"]) == body["summary"]["runs"] == 3
    assert sum(s["ok"] for s in body["sources"]) == body["summary"]["success"] == 2
    assert sum(s["failed"] for s in body["sources"]) == body["summary"]["failed"] == 1


def test_sources_running_counts_runs_only(client):
    """running 态：计入 runs 但不进 ok/failed/rate_limited（与 total 口径一致）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, source="open", status="running")
    _seed_run(db, source="open", status="ok")
    db.close()

    src = {s["source"]: s for s in _sources(client, token)}
    assert src["open"]["runs"] == 2
    assert src["open"]["ok"] == 1 and src["open"]["failed"] == 0 and src["open"]["rate_limited"] == 0
    # running 只计入 runs：ok+failed+rate_limited = 1 < runs = 2
    assert src["open"]["ok"] + src["open"]["failed"] + src["open"]["rate_limited"] < src["open"]["runs"]


def test_sources_window_boundary(client):
    """窗口边界：8 天前的 webhook 失败在 7 天窗口外、30 天窗口内（与 daily/trend 窗口一致）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, source="webhook", status="error", days_ago=8)
    _seed_run(db, source="webhook", status="ok", days_ago=0)
    db.close()

    d7 = {s["source"]: s for s in _sources(client, token, days=7)}
    assert d7["webhook"]["runs"] == 1 and d7["webhook"]["ok"] == 1
    assert d7["webhook"]["failed"] == 0  # 8 天前不在 7 天窗口

    d30 = {s["source"]: s for s in _sources(client, token, days=30)}
    assert d30["webhook"]["runs"] == 2 and d30["webhook"]["ok"] == 1 and d30["webhook"]["failed"] == 1


def test_sources_unknown_source_falls_back_open(client):
    """来源未知（NULL/空）按 open 计——与运行历史「触发方式」回退口径一致。"""
    token = _login(client)
    db = db_module.SessionLocal()
    db.add(
        FlowRun(
            flow_id=None,
            version="v1",
            source=None,
            status="ok",
            duration_ms=100,
            params_keys=[],
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
    )
    db.commit()
    db.close()

    src = {s["source"]: s for s in _sources(client, token)}
    assert src["open"] == {"source": "open", "runs": 1, "ok": 1, "failed": 0, "rate_limited": 0}