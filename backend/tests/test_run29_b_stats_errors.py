"""Run29-B 失败原因聚合 API：/api/stats/errors 按 error 文本分组统计验证。

覆盖（任务验收口径）：同错误多次分组计数 / 不同错误分组 / 跨天 days 过滤 /
无 error 运行空态 / limit 截断 / latest_at / 示例流程名（≤3）/ 长错误截断
≤120 字符 / 空 error 不参与聚合 / 匿名 401 / 归属隔离（普通用户仅本人流程）。
"""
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


def _login(client, username="admin", password="admin123") -> str:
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
    error: str = "",
    days_ago: int = 0,
):
    """插入一条运行记录：上海正午时间落库，保证「days_ago 天前」在窗口内的日桶稳定。"""
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
    db.add(
        FlowRun(
            flow_id=flow_id,
            version="v1",
            source="open",
            status=status,
            duration_ms=100,
            error=error,
            params_keys=[],
            created_at=created,
        )
    )
    db.commit()


def _seed_flow(db, name: str) -> Flow:
    f = Flow(name=name, dsl={"nodes": [], "edges": []}, current_version="v1")
    db.add(f)
    db.commit()
    db.refresh(f)
    return f


def test_errors_requires_auth(client):
    """匿名 401（与 stats/overview 一致）。"""
    assert client.get("/api/stats/errors").status_code == 401


def test_errors_invalid_params(client):
    """days 白名单 {1,7,14,30,90}、limit 1..50，越界一律 422。"""
    token = _login(client)
    h = _auth(token)
    for bad in (0, 91, -7, 2, 45):
        assert client.get(f"/api/stats/errors?days={bad}", headers=h).status_code == 422, f"days={bad}"
    for bad in (0, 51, -1, 100):
        assert client.get(f"/api/stats/errors?limit={bad}", headers=h).status_code == 422, f"limit={bad}"
    for d in (1, 7, 14, 30, 90):
        r = client.get(f"/api/stats/errors?days={d}", headers=h)
        assert r.status_code == 200, r.text


def test_errors_grouping_order_and_latest(client):
    """同错误多次归一组计数；不同错误各自成组；count 降序；latest_at 取组内最近。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询")
    fb = _seed_flow(db, "报表导出")
    err_a = "connect timeout to db1"
    err_b = "CONNECT reset"
    err_c = "disk 50%_full"
    # A 组：3 次（今天 2 + 昨天 1，跨两天）；B 组：2 次（今天）；C 组：1 次（昨天）
    _seed_run(db, flow_id=fa.id, status="error", error=err_a, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", error=err_a, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", error=err_a, days_ago=1)
    _seed_run(db, flow_id=fb.id, status="error", error=err_b, days_ago=0)
    _seed_run(db, flow_id=fb.id, status="error", error=err_b, days_ago=0)
    _seed_run(db, flow_id=fb.id, status="error", error=err_c, days_ago=1)
    db.close()

    data = client.get("/api/stats/errors?days=7", headers=_auth(token)).json()
    assert [x["error"] for x in data] == [err_a, err_b, err_c]  # count 降序
    assert [x["count"] for x in data] == [3, 2, 1]
    # latest_at：A 组两条今天、一条昨天 → 今天的（isoformat 串，可直接比较）
    a_latest = max(
        x.created_at.isoformat()
        for x in db_module.SessionLocal().query(FlowRun).filter(FlowRun.error == err_a).all()
    )
    assert data[0]["latest_at"] == a_latest
    # C 组唯一一条在昨天（上海正午落库 = UTC 04:00），latest_at 即该时刻串
    assert data[2]["latest_at"].endswith("T04:00:00"), data[2]["latest_at"]
    # flow_ids 去重、按最近先见顺序
    assert data[0]["flow_ids"] == [fa.id]
    assert data[1]["flow_ids"] == [fb.id]


def test_errors_flow_ids_and_names(client):
    """同错误跨流程：flow_ids 全量去重；flow_names 示例最多 3 个（先见=最近优先）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    flows = [_seed_flow(db, f"流程{i}") for i in range(4)]
    err = "dsl execution failed"
    for f in flows:
        _seed_run(db, flow_id=f.id, status="error", error=err, days_ago=0)
    db.close()

    data = client.get("/api/stats/errors", headers=_auth(token)).json()
    assert len(data) == 1
    item = data[0]
    assert item["count"] == 4
    assert sorted(item["flow_ids"]) == sorted(f.id for f in flows)
    assert len(item["flow_names"]) == 3
    # 4 条 created_at 相同（同秒），先见顺序按查询降序实现层序；仅断言去重与上限
    assert len(set(item["flow_names"])) == 3


def test_errors_days_filter(client):
    """跨天：7 天窗口外（8 天前）的失败不统计；30 天窗口计入。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询")
    err = "stale error"
    _seed_run(db, flow_id=fa.id, status="error", error=err, days_ago=8)   # 7 天窗口外
    _seed_run(db, flow_id=fa.id, status="error", error=err, days_ago=20)  # 30 天窗口内
    db.close()

    h = _auth(token)
    d7 = client.get("/api/stats/errors?days=7", headers=h).json()
    assert len(d7) == 0  # 两条都在 7 天窗口外

    d30 = client.get("/api/stats/errors?days=30", headers=h).json()
    assert len(d30) == 1 and d30[0]["count"] == 2


def test_errors_no_error_runs_empty(client):
    """无失败运行 → 空列表（前端据此显示「近 N 天无失败运行」）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询")
    _seed_run(db, flow_id=fa.id, status="ok", days_ago=0)
    _seed_run(db, flow_id=fa.id, status="rate_limited", days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", error="", days_ago=0)  # 空 error 不参与聚合
    db.close()

    data = client.get("/api/stats/errors?days=7", headers=_auth(token)).json()
    assert data == []


def test_errors_ok_run_with_error_text_excluded(client):
    """status=ok 但带 error 文本的运行不参与聚合（与 Run28-E q 匹配口径不同：只算失败）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询")
    _seed_run(db, flow_id=fa.id, status="ok", error="connect ignored", days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", error="connect ignored", days_ago=0)
    db.close()

    data = client.get("/api/stats/errors", headers=_auth(token)).json()
    assert len(data) == 1 and data[0]["count"] == 1


def test_errors_limit_truncation(client):
    """limit 截断：只返回 Top N。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询")
    for i in range(5):
        _seed_run(db, flow_id=fa.id, status="error", error=f"err-{i}", days_ago=0)
    db.close()

    h = _auth(token)
    all_items = client.get("/api/stats/errors?limit=10", headers=h).json()
    assert len(all_items) == 5
    top2 = client.get("/api/stats/errors?limit=2", headers=h).json()
    assert len(top2) == 2
    # 同一天同秒创建，顺序稳定：count 并列 → 按 error 文本？不——按 latest_at 并列时无
    # 稳定序，只断言 count 全 1 且为前两条
    assert [x["count"] for x in top2] == [1, 1]


def test_errors_long_error_truncated(client):
    """超长 error：响应摘要 ≤120 字符；分组仍按完整文本（两条同前缀长错误不合并）。"""
    token = _login(client)
    db = db_module.SessionLocal()
    fa = _seed_flow(db, "订单查询")
    long_a = "超长错误前缀" + "x" * 150  # 不同后缀
    long_b = "超长错误前缀" + "y" * 150
    _seed_run(db, flow_id=fa.id, status="error", error=long_a, days_ago=0)
    _seed_run(db, flow_id=fa.id, status="error", error=long_b, days_ago=0)
    db.close()

    data = client.get("/api/stats/errors", headers=_auth(token)).json()
    assert len(data) == 2  # 完整文本分组，不因前缀相同合并
    for item in data:
        assert len(item["error"]) <= 120
    # 两条同秒创建、count 并列，组间顺序不稳定 → 按集合断言摘要正确截断
    assert {item["error"] for item in data} == {long_a[:120], long_b[:120]}


def test_errors_owner_isolation(client):
    """普通用户只统计自己流程的失败（管理员全量）。"""
    token = _login(client)
    admin_headers = _auth(token)
    db = db_module.SessionLocal()
    # 管理员建两个用户，各持一个流程；失败运行归属各自流程
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alicepass1", "is_admin": False},
        headers=admin_headers,
    )
    assert r.status_code in (200, 201), r.text
    alice_id = r.json()["id"]
    r = client.post(
        "/api/users",
        json={"username": "bob", "password": "bobpass123", "is_admin": False},
        headers=admin_headers,
    )
    bob_id = r.json()["id"]

    f_alice = Flow(name="Alice流程", dsl={"nodes": [], "edges": []}, current_version="v1", owner_id=alice_id)
    f_bob = Flow(name="Bob流程", dsl={"nodes": [], "edges": []}, current_version="v1", owner_id=bob_id)
    db.add_all([f_alice, f_bob])
    db.commit()
    db.refresh(f_alice)
    db.refresh(f_bob)
    _seed_run(db, flow_id=f_alice.id, status="error", error="alice error", days_ago=0)
    _seed_run(db, flow_id=f_bob.id, status="error", error="bob error", days_ago=0)
    db.close()

    # alice 视角：只见自己流程的失败
    token_alice = _login(client, username="alice", password="alicepass1")
    data = client.get("/api/stats/errors", headers=_auth(token_alice)).json()
    assert len(data) == 1 and data[0]["error"] == "alice error" and data[0]["count"] == 1

    # 管理员全量
    data_admin = client.get("/api/stats/errors", headers=admin_headers).json()
    assert len(data_admin) == 2
