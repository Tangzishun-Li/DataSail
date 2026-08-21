"""Run58-C Webhook 投递按天趋势：GET /api/flows/{flow_id}/webhook/stats?days=7|30 的 daily 聚合。

覆盖（对照验收清单）：
- 分桶口径：Asia/Shanghai 自然日（与 stats.py _day_bucket 同口径）——UTC 15:59
  = 上海当日 23:59、UTC 16:00 = 上海次日 00:00，跨日界线两侧落不同桶；
- 补零连续：无投递日 attempts=0 占位，窗口内逐日出齐（7 天出 7 项、30 天出 30 项），
  日期升序且末位为上海「今天」；
- 窗口边界：窗口首日（today-29）计、窗口前一日（today-30）与「未来脏数据」不计；
- 逐日计数与平均耗时：某日 2 成功 + 1 失败 → attempts=3/success=2/failed=1/
  avg_latency_ms=均值取整；
- 归属隔离：他人流程 404；同用户不同流程的投递互不串桶；
- days 校验：7/30 放行，15/31 → 422；
- 向后兼容：原 Run49-E 字段全保留，days 只影响 daily 窗口不影响 legacy total 等。

数据造法与 Run49-E 同：直插 WebhookDelivery 行（status/latency_ms/created_at
精确可控），created_at 以 naive UTC 落库（与 SQLite 列一致，_day_bucket 视 naive
为 UTC 换算上海日，与 stats.py 同口径）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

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


def _make_flow(client, token: str, name: str = "投递趋势流程") -> int:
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


def _make_webhook(client, token: str, flow_id: int) -> None:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text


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


def _get_stats(client, token: str, flow_id: int, days: int | None = None) -> tuple[int, dict]:
    url = f"/api/flows/{flow_id}/webhook/stats"
    if days is not None:
        url += f"?days={days}"
    r = client.get(url, headers=_auth(token))
    return r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else {}


def _today_sh() -> str:
    return datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()


# ---------- 用例 ----------

def test_daily_bucket_shanghai_day_boundary(client):
    """分桶口径：UTC 15:59=上海当日 23:59、UTC 16:00=上海次日 00:00——跨日界线分两桶。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # 构造「3 天前的上海日界」时刻：UTC 日期 D-3 当天 15:59 / 16:00
    # （= 上海 D-3 23:59 / D-2 00:00），两时刻都在 7 天窗口内且不越今天。
    boundary_utc_date = now.date() - timedelta(days=3)
    before = datetime(boundary_utc_date.year, boundary_utc_date.month, boundary_utc_date.day, 15, 59)
    after = datetime(boundary_utc_date.year, boundary_utc_date.month, boundary_utc_date.day, 16, 0)
    _seed_deliveries(
        wid,
        [
            ("success", 100, before),  # 上海当日 23:59
            ("failed", 200, after),  # 上海次日 00:00
        ],
    )

    st, body = _get_stats(client, token, flow_id, days=7)
    assert st == 200, body
    sh = ZoneInfo("Asia/Shanghai")
    expect_before = before.replace(tzinfo=timezone.utc).astimezone(sh).date().isoformat()
    expect_after = after.replace(tzinfo=timezone.utc).astimezone(sh).date().isoformat()
    assert expect_before != expect_after  # 确为跨日
    by_date = {d["date"]: d for d in body["daily"]}
    assert by_date[expect_before]["attempts"] == 1 and by_date[expect_before]["success"] == 1
    assert by_date[expect_after]["attempts"] == 1 and by_date[expect_after]["failed"] == 1
    # 汇总仍一致：两桶相加 = 总量
    assert by_date[expect_before]["attempts"] + by_date[expect_after]["attempts"] == body["total"] == 2


def test_daily_zero_fill_continuity(client):
    """补零连续：仅今天有投递，7 天窗口出 7 项（今天在末尾、其余 0），30 天出 30 项。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    _seed_deliveries(_webhook_id(flow_id), [("success", 50, None)])

    st, body = _get_stats(client, token, flow_id, days=7)
    assert st == 200, body
    assert body["days"] == 7 and len(body["daily"]) == 7
    today = _today_sh()
    assert body["daily"][-1]["date"] == today
    assert body["daily"][-1]["attempts"] == 1 and body["daily"][-1]["success"] == 1
    assert all(d["attempts"] == 0 for d in body["daily"][:-1])  # 前 6 天补零
    dates = [d["date"] for d in body["daily"]]
    assert dates == sorted(dates) and len(set(dates)) == 7  # 升序连续

    st30, body30 = _get_stats(client, token, flow_id, days=30)
    assert st30 == 200
    assert len(body30["daily"]) == 30
    assert body30["daily"][-1]["attempts"] == 1
    assert sum(d["attempts"] for d in body30["daily"]) == 1  # 仍只有今天 1 条


def test_daily_window_boundary_excludes_outside_and_future(client):
    """窗口边界：窗口首日（today-29）计；窗口前一日（today-30）与未来脏数据不计。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    _seed_deliveries(
        wid,
        [
            ("success", 10, now - timedelta(days=29)),  # 30 天窗口首日 → 计
            ("success", 20, now - timedelta(days=30)),  # 窗口前一日 → 不计
            ("failed", 30, now + timedelta(days=1)),  # 未来脏数据 → 不计入 daily
            ("success", 40, now),  # 今天 → 计
        ],
    )

    st, body = _get_stats(client, token, flow_id, days=30)
    assert st == 200, body
    # legacy total 是全量（含窗口外与未来）
    assert body["total"] == 4
    # daily 只含窗口内 2 条
    assert sum(d["attempts"] for d in body["daily"]) == 2
    assert body["daily"][0]["attempts"] == 1 and body["daily"][0]["success"] == 1  # 首日
    assert body["daily"][-1]["attempts"] == 1 and body["daily"][-1]["success"] == 1  # 今天
    # 窗口首日日期 = 上海今天 - 29 天
    from datetime import date as _date
    today = _date.fromisoformat(_today_sh())
    assert body["daily"][0]["date"] == (today - timedelta(days=29)).isoformat()


def test_daily_counts_and_avg_latency(client):
    """逐日计数：某日 2 成功 + 1 失败 → attempts=3/success=2/failed=1/avg 均值取整。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    # 全部落在同一上海日（上海 09:00 / 10:00 / 11:00）。
    # 以上海「今天 00:00」为基准构造，而非 now.replace(hour=1..3)：后者在
    # UTC≥16:00（上海已跨零点）时段会把种子落到上海昨日 → daily[-1] 断言失败
    # （时区脆弱 flake，2026-08-21 P8-2 回归时发现并修复）。
    sh_midnight_utc = (
        datetime.now(timezone.utc)
        .astimezone(ZoneInfo("Asia/Shanghai"))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    t1 = sh_midnight_utc + timedelta(hours=9)   # 上海 09:00
    t2 = sh_midnight_utc + timedelta(hours=10)  # 上海 10:00
    t3 = sh_midnight_utc + timedelta(hours=11)  # 上海 11:00
    _seed_deliveries(
        wid,
        [
            ("success", 100, t1),
            ("success", 200, t2),
            ("failed", 300, t3),
        ],
    )

    st, body = _get_stats(client, token, flow_id, days=7)
    assert st == 200, body
    day = body["daily"][-1]
    assert day["attempts"] == 3
    assert day["success"] == 2
    assert day["failed"] == 1
    assert day["avg_latency_ms"] == 200  # (100+200+300)/3
    # legacy 全量一致
    assert body["total"] == 3 and body["success"] == 2 and body["failed"] == 1


def test_daily_ownership_and_cross_flow_isolation(client):
    """归属隔离：他人流程 404；同用户两个流程的投递互不串桶。"""
    admin_token = _login(client)
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    alice_token = _login(client, "alice", "pass123456")

    # 管理员两个流程，各自 1 条投递
    fa = _make_flow(client, admin_token, "流程A")
    fb = _make_flow(client, admin_token, "流程B")
    _make_webhook(client, admin_token, fa)
    _make_webhook(client, admin_token, fb)
    _seed_deliveries(_webhook_id(fa), [("success", 10, None)])
    _seed_deliveries(_webhook_id(fb), [("failed", 20, None)])

    st, body_a = _get_stats(client, admin_token, fa, days=7)
    assert st == 200, body_a
    assert body_a["total"] == 1 and body_a["daily"][-1]["attempts"] == 1
    assert body_a["daily"][-1]["failed"] == 0  # B 的失败投递不串入 A
    st_b, body_b = _get_stats(client, admin_token, fb, days=7)
    assert st_b == 200
    assert body_b["total"] == 1 and body_b["daily"][-1]["failed"] == 1

    # 越权：alice 看不到管理员流程（404，不泄露存在性）
    st_x, body_x = _get_stats(client, alice_token, fa, days=7)
    assert st_x == 404


def test_daily_invalid_days_422(client):
    """days 校验：7/30 放行；15/31 → 422（白名单外不走 ge/le 兜底）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)

    st7, body7 = _get_stats(client, token, flow_id, days=7)
    assert st7 == 200 and body7["days"] == 7
    st30, body30 = _get_stats(client, token, flow_id, days=30)
    assert st30 == 200 and body30["days"] == 30

    for bad in (15, 31):
        st, body = _get_stats(client, token, flow_id, days=bad)
        assert st == 422, f"days={bad} 应 422：{st}"
        # 15 在白名单检查处拦截（带专属 detail）；31 在 Query le=30 处先被
        # FastAPI 校验拦截（detail 为 pydantic 形状数组）——两者都 422 即可
        if bad == 15:
            assert "days 仅支持 7/30" in body.get("detail", "")


def test_daily_backward_compat_legacy_fields(client):
    """向后兼容：days 参数不影响 legacy 字段（total/success/failed/成功率/24h 等）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    _make_webhook(client, token, flow_id)
    wid = _webhook_id(flow_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    _seed_deliveries(
        wid,
        [
            ("success", 100, now - timedelta(minutes=30)),
            ("failed", 300, now - timedelta(minutes=10)),
            ("success", 200, now - timedelta(days=20)),  # 30 天窗口内、7 天窗口外
        ],
    )

    leg_keys = ("total", "success", "failed", "pending", "success_rate",
                "avg_latency_ms", "last_24h", "last_failure_at", "consecutive_failures")
    st7, b7 = _get_stats(client, token, flow_id, days=7)
    st30, b30 = _get_stats(client, token, flow_id, days=30)
    assert st7 == 200 and st30 == 200
    # legacy 字段完全一致（days 只影响 daily 窗口）
    assert {k: b7[k] for k in leg_keys} == {k: b30[k] for k in leg_keys}
    assert b7["total"] == 3 and b7["success"] == 2 and b7["failed"] == 1
    # daily 窗口不同：7 天只含今天 2 条、30 天含 3 条；20 天前的投递只在 30 天窗口
    assert sum(d["attempts"] for d in b7["daily"]) == 2
    assert sum(d["attempts"] for d in b30["daily"]) == 3