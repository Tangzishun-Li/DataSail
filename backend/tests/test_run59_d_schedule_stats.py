"""Run59-D 调度任务成功率统计 API：/api/schedules/{id}/stats 验证。

覆盖（任务验收口径）：窗口正确性（7/30 天，上海自然日）/ 状态口径
（ok=成功、error/cancelled=失败、rate_limited 单列、running 只计 total）/
平均耗时 / 最近失败时间 / 空运行零值 / 非法 days 422 / 匿名 401 /
归属隔离（普通用户只能看自己流程的调度，越权 404）/ 不存在调度 404。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.models import Flow, FlowRun, FlowSchedule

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


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client, admin_token: str, username: str, password: str) -> int:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _make_flow(db, name: str, owner_id: int) -> Flow:
    f = Flow(name=name, dsl={"nodes": [], "edges": []}, current_version="v1", owner_id=owner_id)
    db.add(f)
    db.commit()
    db.refresh(f)
    return f


def _make_schedule(db, name: str, flow_id: int, owner_id: int) -> FlowSchedule:
    s = FlowSchedule(
        name=name,
        flow_id=flow_id,
        version="v1",
        cron="0 9 * * *",
        tz="Asia/Shanghai",
        params={},
        enabled=True,
        owner_id=owner_id,
    )
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def _seed_run(
    db,
    *,
    flow_id: int,
    schedule_id: int,
    status: str,
    duration_ms: int = 100,
    days_ago: int = 0,
    hours_ago: int = 0,
    source: str = "schedule",
):
    """插入一条运行记录：上海正午时间落库，days_ago/hours_ago 控制时间戳。

    窗口口径为上海自然日——上海正午永远落在当天，days_ago 天前即窗口外 days_ago 天。
    """
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    base = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = (base - timedelta(hours=hours_ago)).astimezone(timezone.utc).replace(tzinfo=None)
    db.add(
        FlowRun(
            flow_id=flow_id,
            version="v1",
            source=source,
            schedule_id=schedule_id,
            status=status,
            duration_ms=duration_ms,
            error="boom" if status == "error" else "",
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


def test_schedule_stats_requires_auth(client):
    """匿名 401（与 schedules 其它端点一致）。"""
    assert client.get("/api/schedules/1/stats").status_code == 401


def test_schedule_stats_invalid_days(client):
    """days 白名单 {7,30}，越界一律 422（0/91/2/45/1）。"""
    token = _login(client)
    h = _auth(token)
    db = db_module.SessionLocal()
    flow = _make_flow(db, "窗口流程", owner_id=1)
    s = _make_schedule(db, "窗口任务", flow.id, owner_id=1)
    db.close()
    for bad in (0, 91, -7, 2, 45, 1, 14, 90):
        r = client.get(f"/api/schedules/{s.id}/stats?days={bad}", headers=h)
        assert r.status_code == 422, f"days={bad} → {r.status_code}"
    for d in (7, 30):
        r = client.get(f"/api/schedules/{s.id}/stats?days={d}", headers=h)
        assert r.status_code == 200, r.text


def test_schedule_stats_missing_404(client):
    """不存在的调度统一 404（不泄露存在性）。"""
    token = _login(client)
    assert client.get("/api/schedules/99999/stats", headers=_auth(token)).status_code == 404


def test_schedule_stats_empty_window(client):
    """从未运行 → 全零（success_rate=0，avg=0，last_failure_at=None）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    flow = _make_flow(db, "空流程", owner_id=1)
    s = _make_schedule(db, "空任务", flow.id, owner_id=1)
    db.close()

    r = client.get(f"/api/schedules/{s.id}/stats?days=7", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_runs"] == 0
    assert data["success"] == 0 and data["failed"] == 0 and data["rate_limited"] == 0
    assert data["success_rate"] == 0
    assert data["avg_duration_ms"] == 0
    assert data["last_failure_at"] is None
    assert data["days"] == 7


def test_schedule_stats_window_and_status_counts(client):
    """窗口正确性 + 状态口径：7 天内按上海自然日计数；ok/error/cancelled/rate_limited/
    running 各归其位；8 天前的运行不计入；running 只计 total 不计成败。"""
    token = _login(client)
    db = db_module.SessionLocal()
    flow = _make_flow(db, "统计流程", owner_id=1)
    s = _make_schedule(db, "统计任务", flow.id, owner_id=1)
    # 今天：2 ok + 1 error + 1 rate_limited + 1 running
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="ok", duration_ms=100, days_ago=0, hours_ago=0)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="ok", duration_ms=300, days_ago=0, hours_ago=1)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="error", duration_ms=200, days_ago=0, hours_ago=2)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="rate_limited", duration_ms=50, days_ago=0, hours_ago=3)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="running", duration_ms=0, days_ago=0, hours_ago=4)
    # 昨天：1 cancelled（算 failed）
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="cancelled", duration_ms=80, days_ago=1)
    # 8 天前（7 天窗口外）：1 ok 不计入
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="ok", days_ago=8)
    db.close()

    r = client.get(f"/api/schedules/{s.id}/stats?days=7", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    # total=6（今天 5 + 昨天 1；8 天前不计）；success=2、failed=2（error+cancelled）、rate_limited=1
    assert data["total_runs"] == 6, data
    assert data["success"] == 2, data
    assert data["failed"] == 2, data
    assert data["rate_limited"] == 1, data
    # 成功率 = 2/6 = 0.3333；running 不计成败但计入 total
    assert data["success_rate"] == round(2 / 6, 4), data
    # 平均耗时：ok(100+300)+error(200)+rate_limited(50)+cancelled(80) → mean=146（running 不计）
    assert data["avg_duration_ms"] == 146, data
    assert data["last_failure_at"] is not None


def test_schedule_stats_30day_window(client):
    """days=30 窗口：8 天前计入、31 天前不计。"""
    token = _login(client)
    db = db_module.SessionLocal()
    flow = _make_flow(db, "30天流程", owner_id=1)
    s = _make_schedule(db, "30天任务", flow.id, owner_id=1)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="ok", days_ago=8)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="error", days_ago=20)
    _seed_run(db, flow_id=flow.id, schedule_id=s.id, status="ok", days_ago=31)
    db.close()

    data = client.get(f"/api/schedules/{s.id}/stats?days=30", headers=_auth(token)).json()
    assert data["total_runs"] == 2
    assert data["success"] == 1 and data["failed"] == 1
    assert data["success_rate"] == 0.5
    # 8 天前的不在 7 天窗口
    data7 = client.get(f"/api/schedules/{s.id}/stats?days=7", headers=_auth(token)).json()
    assert data7["total_runs"] == 0


def test_schedule_stats_owner_isolation(client):
    """归属隔离：普通用户查他人调度统计 404（管理员全量）；普通用户只见自己调度。"""
    token = _login(client)  # admin
    admin_h = _auth(token)
    alice_id = _make_user(client, token, "alice", "alicepass1")
    bob_id = _make_user(client, token, "bob", "bobpass123")

    db = db_module.SessionLocal()
    f_alice = _make_flow(db, "Alice流程", owner_id=alice_id)
    f_bob = _make_flow(db, "Bob流程", owner_id=bob_id)
    s_alice = _make_schedule(db, "Alice调度", f_alice.id, owner_id=alice_id)
    s_bob = _make_schedule(db, "Bob调度", f_bob.id, owner_id=bob_id)
    _seed_run(db, flow_id=f_alice.id, schedule_id=s_alice.id, status="ok")
    _seed_run(db, flow_id=f_bob.id, schedule_id=s_bob.id, status="error")
    db.close()

    # alice 看自己的 → 200 且 total=1 success=1
    token_alice = _login(client, "alice", "alicepass1")
    r = client.get(f"/api/schedules/{s_alice.id}/stats", headers=_auth(token_alice))
    assert r.status_code == 200, r.text
    assert r.json()["total_runs"] == 1 and r.json()["success"] == 1

    # alice 看 bob 的 → 404
    r = client.get(f"/api/schedules/{s_bob.id}/stats", headers=_auth(token_alice))
    assert r.status_code == 404, r.text

    # 管理员全量 → 200（bob 的 failed=1）
    r = client.get(f"/api/schedules/{s_bob.id}/stats", headers=admin_h)
    assert r.status_code == 200, r.text
    assert r.json()["total_runs"] == 1 and r.json()["failed"] == 1


def test_schedule_stats_ignores_other_sources(client):
    """口径：只统计 source=schedule 且 schedule_id 匹配的运行——同流程的 open/debug
    运行（无 schedule_id 或其它 schedule_id）不计入。"""
    token = _login(client)
    db = db_module.SessionLocal()
    flow = _make_flow(db, "口径流程", owner_id=1)
    s1 = _make_schedule(db, "口径任务1", flow.id, owner_id=1)
    s2 = _make_schedule(db, "口径任务2", flow.id, owner_id=1)
    # s1 的 schedule 运行 1 条；同流程 open 运行 1 条；s2 的 schedule 运行 1 条
    _seed_run(db, flow_id=flow.id, schedule_id=s1.id, status="ok")
    _seed_run(db, flow_id=flow.id, schedule_id=None, status="ok", source="open")
    _seed_run(db, flow_id=flow.id, schedule_id=s2.id, status="error")
    db.close()

    data = client.get(f"/api/schedules/{s1.id}/stats", headers=_auth(token)).json()
    assert data["total_runs"] == 1 and data["success"] == 1
    data2 = client.get(f"/api/schedules/{s2.id}/stats", headers=_auth(token)).json()
    assert data2["total_runs"] == 1 and data2["failed"] == 1
