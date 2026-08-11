"""Run24-C API Key 调用量统计：GET /api/apikeys/usage 聚合正确性。

覆盖（对照验收清单）：
- 聚合正确性：造不同状态/不同 Key 的 flow_runs（ok/error/rate_limited/无 Key），
  断言 总次数/成功/失败/限流/近 7 天数组/首次调用时间 逐项正确；
- 窗口口径：days=7 时窗口外（>7 天）运行不计入 total，但全历史首次调用仍返回；
- 空数据返回全 0（含 daily 7 天补 0）；
- 非法参数 400（days=0 / 366）；
- 权限隔离：普通用户只见本人 Key 的统计，管理员全量。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

SHANGHAI = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client, token: str, username: str, is_admin: bool = False) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, "pass123456")


def _make_key(client, token: str, name: str) -> int:
    r = client.post("/api/apikeys", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _insert_run(meta_db, api_key_id, status: str, days_ago: int, *, flow_id=None) -> None:
    """直接插一条 Key 归属的 flow_runs（UTC naive 时间，days_ago 天前）。"""
    conn = meta_db  # sqlite3.Connection（由 fixture 提供，测试内同步读写）
    ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn.execute(
        "INSERT INTO flow_runs (flow_id, version, api_key_id, schedule_id, source, status,"
        " cancel_requested, duration_ms, error, row_count, params_keys, params, output,"
        " node_outputs, node_durations, result_snapshot, request_params_masked,"
        " output_preview, created_at)"
        " VALUES (?, ?, ?, NULL, 'open', ?, 0, 0, '', 0, '[]', NULL, NULL, NULL, NULL, NULL,"
        " NULL, NULL, ?)",
        (flow_id, "v1", api_key_id, status, ts),
    )
    conn.commit()


def _today_sh() -> str:
    return datetime.now(timezone.utc).astimezone(SHANGHAI).date().isoformat()


def _day(offset: int) -> str:
    return (datetime.now(timezone.utc).astimezone(SHANGHAI).date() - timedelta(days=offset)).isoformat()


def _usage(client, token: str, days: int | None = None) -> list[dict]:
    path = "/api/apikeys/usage" + (f"?days={days}" if days is not None else "")
    r = client.get(path, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _by_key(items: list[dict]) -> dict[int, dict]:
    return {x["api_key_id"]: x for x in items}


def test_usage_aggregates_counts_and_daily(client, tmp_path):
    """造 6 类运行（今天/1/2/4/10/40 天前 + 无 Key 运行），逐项断言聚合。"""
    meta_db_path = tmp_path / "meta.db"
    conn = __import__("sqlite3").connect(meta_db_path)

    token = _login(client, "admin", "admin123")
    kid_a = _make_key(client, token, "聚合KeyA")
    kid_b = _make_key(client, token, "零调用KeyB")

    # Key A：窗口内 8 条（今天2ok / 昨天1ok+1error / 前天1限流 / 4天前1ok / 10天前2ok）
    for _ in range(2):
        _insert_run(conn, kid_a, "ok", 0)
    _insert_run(conn, kid_a, "ok", 1)
    _insert_run(conn, kid_a, "error", 1)
    _insert_run(conn, kid_a, "rate_limited", 2)
    _insert_run(conn, kid_a, "ok", 4)
    for _ in range(2):
        _insert_run(conn, kid_a, "ok", 10)
    # 窗口外（40 天前，超过默认 30 天窗口）：不计 total，但仍是全历史首次调用
    _insert_run(conn, kid_a, "ok", 40)
    # 无 Key 归属的运行（user 限流路径）：不计入任何 Key
    _insert_run(conn, None, "rate_limited", 0)
    # 其它 Key 的运行
    _insert_run(conn, kid_b, "ok", 0)

    usage = _by_key(_usage(client, token))

    a = usage[kid_a]
    assert a["total"] == 8, a  # 2+1+1+1+1+2（40 天前不计）
    assert a["success"] == 6, a  # 2+1+1+2
    assert a["failed"] == 1, a
    assert a["rate_limited"] == 1, a
    # 近 7 天数组：固定 7 项、日期连续（旧→新，与 MonitorPage 趋势一致）、逐日计数（10 天前/40 天前不在 7 天窗口）
    daily = a["daily"]
    assert [d["date"] for d in daily] == [_day(6 - i) for i in range(7)], daily
    assert [d["total"] for d in daily] == [0, 0, 1, 0, 1, 2, 2], daily
    assert a["first_used_at"] is not None
    # 首次调用 = 40 天前那条（全历史最早，窗口外也计入）
    first_dt = datetime.fromisoformat(a["first_used_at"])
    assert (datetime.now(timezone.utc).replace(tzinfo=None) - first_dt.replace(tzinfo=None)) > timedelta(days=39), a["first_used_at"]

    b = usage[kid_b]
    assert b["total"] == 1 and b["success"] == 1 and b["failed"] == 0 and b["rate_limited"] == 0, b

    conn.close()


def test_usage_zero_usage_key_returns_zeros(client, tmp_path):
    """有 Key 但无任何运行 → total/success/failed/rate_limited 全 0，daily 7 项补 0。"""
    meta_db_path = tmp_path / "meta.db"
    conn = __import__("sqlite3").connect(meta_db_path)

    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "冷清Key")

    usage = _by_key(_usage(client, token))
    u = usage[kid]
    assert u["total"] == 0 and u["success"] == 0 and u["failed"] == 0 and u["rate_limited"] == 0
    assert u["first_used_at"] is None
    assert len(u["daily"]) == 7
    assert all(d["total"] == 0 for d in u["daily"])
    assert [d["date"] for d in u["daily"]] == [_day(6 - i) for i in range(7)]

    conn.close()


def test_usage_no_runs_at_all(client, tmp_path):
    """库里一条运行都没有 → 每个 Key 仍返回（全 0 聚合），不 404。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "空库Key")

    usage = _usage(client, token)
    assert [x["api_key_id"] for x in usage] == [kid]
    u = usage[0]
    assert u["total"] == 0 and u["success"] == 0 and u["failed"] == 0 and u["rate_limited"] == 0
    assert len(u["daily"]) == 7


def test_usage_window_respects_days_param(client, tmp_path):
    """days=7：7 天前的运行不计入 total（10 天前 2 条被排除）。"""
    meta_db_path = tmp_path / "meta.db"
    conn = __import__("sqlite3").connect(meta_db_path)

    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "窗口Key")
    _insert_run(conn, kid, "ok", 0)
    _insert_run(conn, kid, "error", 3)
    for _ in range(2):
        _insert_run(conn, kid, "ok", 10)

    usage = _by_key(_usage(client, token, days=7))
    u = usage[kid]
    assert u["total"] == 2 and u["success"] == 1 and u["failed"] == 1, u
    assert u["first_used_at"] is not None  # 首次调用仍取全历史
    conn.close()


def test_usage_invalid_days_400(client):
    token = _login(client, "admin", "admin123")
    for bad in (0, -1, 366, 1000):
        r = client.get(f"/api/apikeys/usage?days={bad}", headers=_auth(token))
        assert r.status_code == 400, f"days={bad} → {r.status_code}"


def test_usage_non_admin_sees_only_own_keys(client, tmp_path):
    """普通用户只见本人 Key 的统计；管理员全量。"""
    meta_db_path = tmp_path / "meta.db"
    conn = __import__("sqlite3").connect(meta_db_path)

    admin_tok = _login(client, "admin", "admin123")
    kid_admin = _make_key(client, admin_tok, "管理员Key")
    _insert_run(conn, kid_admin, "ok", 0)

    user_tok = _make_user(client, admin_tok, "alice", is_admin=False)
    kid_alice = _make_key(client, user_tok, "AliceKey")
    _insert_run(conn, kid_alice, "ok", 0)
    _insert_run(conn, kid_alice, "error", 1)

    # 普通用户：只有自己的 Key，且看不到管理员 Key 的调用量
    usage = _usage(client, user_tok)
    assert [x["api_key_id"] for x in usage] == [kid_alice], usage
    assert usage[0]["total"] == 2 and usage[0]["success"] == 1 and usage[0]["failed"] == 1

    # 管理员：两个 Key 都可见
    usage_admin = _by_key(_usage(client, admin_tok))
    assert set(usage_admin) == {kid_admin, kid_alice}
    assert usage_admin[kid_admin]["total"] == 1
    assert usage_admin[kid_alice]["total"] == 2

    conn.close()
