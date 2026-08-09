"""W5 运行历史导出 CSV 的后端支撑：/api/runs 的 flow_name / days 窗口 / 分页。"""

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
    """插入一条运行记录：上海正午时间落库，保证 days_ago 在窗口内的日桶稳定。"""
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
            row_count=3,
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


def test_list_runs_requires_auth(client):
    assert client.get("/api/runs").status_code == 401


def test_list_runs_returns_flow_name(client):
    token = _login(client)
    db = db_module.SessionLocal()
    f = Flow(name="订单查询", dsl={"nodes": [], "edges": []}, current_version="v1")
    db.add(f)
    db.commit()
    db.refresh(f)
    _seed_run(db, flow_id=f.id, version="v1", source="open", status="ok")
    db.close()

    data = client.get("/api/runs", headers=_auth(token)).json()
    assert data["total"] == 1
    assert data["items"][0]["flow_name"] == "订单查询"
    assert data["items"][0]["row_count"] == 3


def test_list_runs_flow_without_name(client):
    """flow_id 为 NULL 的孤儿记录：flow_name 兜底为空串，不报错。"""
    token = _login(client)
    db = db_module.SessionLocal()
    _seed_run(db, flow_id=None, source="debug", status="ok")
    db.close()

    data = client.get("/api/runs", headers=_auth(token)).json()
    assert data["total"] == 1
    assert data["items"][0]["flow_name"] == ""


def test_list_runs_days_window(client):
    token = _login(client)
    db = db_module.SessionLocal()
    f = Flow(name="窗口流程", dsl={"nodes": [], "edges": []}, current_version="v1")
    db.add(f)
    db.commit()
    db.refresh(f)
    _seed_run(db, flow_id=f.id, days_ago=0)  # 今天：7/30 天窗口内
    _seed_run(db, flow_id=f.id, days_ago=10)  # 10 天前：7 天外、30 天内
    db.close()

    h = _auth(token)
    d7 = client.get("/api/runs?days=7", headers=h).json()
    assert d7["total"] == 1 and d7["items"][0]["flow_id"] == f.id

    d30 = client.get("/api/runs?days=30", headers=h).json()
    assert d30["total"] == 2

    # 不带 days：返回全部
    all_runs = client.get("/api/runs", headers=h).json()
    assert all_runs["total"] == 2

    # 非法窗口参数
    assert client.get("/api/runs?days=0", headers=h).status_code == 422
    assert client.get("/api/runs?days=91", headers=h).status_code == 422


def test_list_runs_pagination_and_filters(client):
    token = _login(client)
    db = db_module.SessionLocal()
    f1 = Flow(name="流程甲", dsl={"nodes": [], "edges": []}, current_version="v1")
    f2 = Flow(name="流程乙", dsl={"nodes": [], "edges": []}, current_version="v1")
    db.add_all([f1, f2])
    db.commit()
    db.refresh(f1)
    db.refresh(f2)
    for i in range(3):
        _seed_run(db, flow_id=f1.id, status="ok" if i % 2 == 0 else "error")
    _seed_run(db, flow_id=f2.id, source="debug", status="ok")
    db.close()

    h = _auth(token)
    # 分页：limit=2 取前两条，offset=2 取第三条
    p1 = client.get("/api/runs?limit=2&offset=0", headers=h).json()
    p2 = client.get("/api/runs?limit=2&offset=2", headers=h).json()
    assert len(p1["items"]) == 2 and len(p2["items"]) == 2
    assert p1["items"][0]["id"] != p2["items"][0]["id"]

    # 按流程过滤
    only_f1 = client.get(f"/api/runs?flow_id={f1.id}", headers=h).json()
    assert only_f1["total"] == 3 and all(i["flow_id"] == f1.id for i in only_f1["items"])

    # 按来源过滤
    dbg = client.get("/api/runs?source=debug", headers=h).json()
    assert dbg["total"] == 1 and dbg["items"][0]["flow_id"] == f2.id

    # 按状态过滤
    err = client.get("/api/runs?status=error", headers=h).json()
    assert err["total"] == 1 and err["items"][0]["status"] == "error"
