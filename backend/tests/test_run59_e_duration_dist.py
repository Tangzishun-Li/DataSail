"""Run59-E 运行耗时分布直方图：GET /api/stats/duration-distribution。

覆盖（对照验收清单）：
- 分桶正确性：6 档区间（0-1s/1-5s/5-30s/30s-5m/5m-30m/30m+）左闭右开，
  边界值（1000/5000/30000/300000/1800000ms）落入正确桶；
- 补零连续：空窗口/全跳过时六档 count=0 pct=0，桶序固定；
- 窗口边界：7/30 天窗口与 /trend 一致（窗口外记录不计入）；
- 归属隔离：普通用户只统计自己流程的运行；
- 非法 days=422：白名单外一律 422（与 /trend 同款）；
- 向后兼容：既有 /overview /trend 不受影响；
- duration_ms NULL/0 跳过（试运行可能无完整计时）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.models import FlowRun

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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_run(
    db,
    *,
    flow_id: int | None = None,
    status: str = "ok",
    duration_ms: int | None = 100,
    days_ago: int = 0,
):
    """插入一条运行记录：上海正午时间落库，保证窗口日桶稳定。"""
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
    db.add(
        FlowRun(
            flow_id=flow_id,
            version="v1",
            source="open",
            status=status,
            duration_ms=duration_ms,
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


def _get(client, token: str, days: int = 7):
    r = client.get(f"/api/stats/duration-distribution?days={days}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


RANGES = ["0-1s", "1-5s", "5-30s", "30s-5m", "5m-30m", "30m+"]


def test_duration_requires_auth(client):
    assert client.get("/api/stats/duration-distribution").status_code == 401


def test_duration_invalid_days(client):
    """白名单 {1,7,14,30,90}，白名单外一律 422（与 /trend 同款）。"""
    token = _login(client)
    h = _auth(token)
    for bad in (0, 91, -7, 2, 45):
        assert client.get(f"/api/stats/duration-distribution?days={bad}", headers=h).status_code == 422, f"days={bad}"
    for d in (1, 7, 14, 30, 90):
        r = client.get(f"/api/stats/duration-distribution?days={d}", headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["days"] == d


def test_duration_empty_db(client):
    """空窗口 → 六档 count=0 pct=0 补零连续，桶序固定。"""
    token = _login(client)
    data = _get(client, token, days=7)
    assert [b["range"] for b in data["buckets"]] == RANGES
    assert all(b["count"] == 0 and b["pct"] == 0 for b in data["buckets"])
    assert data["total"] == 0
    assert data["days"] == 7


def test_duration_bucket_boundaries(client):
    """分桶左闭右开：边界值落入正确桶；0 跳过；负数按 0 处理（≤0 被过滤）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    # 边界值：999(0-1s)、1000(1-5s)、5000(5-30s)、30000(30s-5m)、300000(5m-30m)、1800000(30m+)
    _seed_run(db, duration_ms=999, days_ago=0)
    _seed_run(db, duration_ms=1000, days_ago=0)
    _seed_run(db, duration_ms=5000, days_ago=0)
    _seed_run(db, duration_ms=30000, days_ago=0)
    _seed_run(db, duration_ms=300000, days_ago=0)
    _seed_run(db, duration_ms=1800000, days_ago=0)
    _seed_run(db, duration_ms=1800001, days_ago=0)  # 30m+ 无上限
    # NULL / 0 / 负值：跳过（试运行可能无完整计时）
    _seed_run(db, duration_ms=None, days_ago=0)
    _seed_run(db, duration_ms=0, days_ago=0)
    db.close()

    data = _get(client, token, days=7)
    counts = {b["range"]: b["count"] for b in data["buckets"]}
    assert counts == {"0-1s": 1, "1-5s": 1, "5-30s": 1, "30s-5m": 1, "5m-30m": 1, "30m+": 2}, counts
    assert data["total"] == 7
    # pct 占比：每档 1/7，30m+ 为 2/7（各档独立 round 4 位，总和允许 ±0.001）
    pcts = {b["range"]: b["pct"] for b in data["buckets"]}
    assert pcts["0-1s"] == round(1 / 7, 4)
    assert pcts["30m+"] == round(2 / 7, 4)
    assert sum(b["pct"] for b in data["buckets"]) == pytest.approx(1.0, abs=0.001)


def test_duration_skips_null_zero(client):
    """NULL/0 duration_ms 全部跳过：无有效耗时 → 全零桶。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, duration_ms=None, days_ago=0)
    _seed_run(db, duration_ms=0, days_ago=0)
    _seed_run(db, duration_ms=None, days_ago=1)
    db.close()

    data = _get(client, token, days=7)
    assert data["total"] == 0
    assert all(b["count"] == 0 for b in data["buckets"])


def test_duration_window_boundary(client):
    """窗口边界与 /trend 一致：10 天前入 30 不入 7；29 天前入 30。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, duration_ms=5000, days_ago=10)
    _seed_run(db, duration_ms=5000, days_ago=29)
    db.close()

    d7 = _get(client, token, days=7)
    assert d7["total"] == 0  # 两条都在 7 天窗口外

    d30 = _get(client, token, days=30)
    assert d30["total"] == 2
    assert sum(b["count"] for b in d30["buckets"]) == 2
    # 5-30s 桶承载两条 5000ms
    by_range = {b["range"]: b["count"] for b in d30["buckets"]}
    assert by_range["5-30s"] == 2


def test_duration_ownership_isolation(client):
    """归属隔离：普通用户只统计自己流程的运行，他人流程不计入。"""
    admin_token = _login(client)
    # 管理员建「他人流程」（owner=admin）
    r = client.post(
        "/api/flows",
        json={"name": "他人流程", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    f_other = r.json()["id"]

    # 普通用户 u1 建「我的流程」（owner=u1）
    r = client.post(
        "/api/users",
        json={"username": "u1", "password": "pass123456", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    u1_token = _login(client, "u1", "pass123456")
    r = client.post(
        "/api/flows",
        json={"name": "我的流程", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(u1_token),
    )
    assert r.status_code == 201, r.text
    f_mine = r.json()["id"]

    db = db_module.SessionLocal()
    _seed_run(db, flow_id=f_mine, duration_ms=1000, days_ago=0)   # u1 的流程
    _seed_run(db, flow_id=f_other, duration_ms=100000, days_ago=0)  # 他人流程
    db.close()

    # 管理员：两条都计入
    adm = _get(client, admin_token, days=7)
    assert adm["total"] == 2
    # 普通用户：只计自己的 1 条
    u1 = _get(client, u1_token, days=7)
    assert u1["total"] == 1
    by_range = {b["range"]: b["count"] for b in u1["buckets"]}
    assert by_range["1-5s"] == 1
    assert by_range["30s-5m"] == 0


def test_duration_backward_compat(client):
    """向后兼容：/overview 与 /trend 不受新端点影响，响应结构不变。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, status="ok", duration_ms=100, days_ago=0)
    _seed_run(db, status="error", duration_ms=5000, days_ago=0)
    _seed_run(db, status="ok", duration_ms=1000, days_ago=1)
    db.close()

    h = _auth(token)
    ov = client.get("/api/stats/overview?days=7", headers=h).json()
    assert ov["summary"]["runs"] == 3
    assert ov["summary"]["success"] == 2
    assert ov["summary"]["failed"] == 1

    trend = client.get("/api/stats/trend?days=7", headers=h).json()
    assert len(trend) == 7
    assert trend[-1]["runs"] == 2
    assert trend[-1]["avg_ms"] == round((100 + 5000) / 2)

    dd = _get(client, token, days=7)
    by_range = {b["range"]: b["count"] for b in dd["buckets"]}
    assert by_range["0-1s"] == 1
    assert by_range["1-5s"] == 1
    assert by_range["5-30s"] == 1
    assert dd["total"] == 3
