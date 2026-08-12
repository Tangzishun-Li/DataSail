"""Run28-B API Key 调用明细下钻：GET /api/apikeys/{key_id}/runs 分页列表。

覆盖（对照验收清单）：
- 字段正确性：run_id/created_at/flow_id/flow_name/version/status/duration_ms/
  row_count/error 逐项断言 + 新→旧排序 + total；
- 分页：limit/offset 分页（首 10 条 → 续页 → 越界空页），total 恒定；
- status 可选过滤：精确匹配（ok/error/rate_limited），与 limit 组合；
- 空 Key 空列表：items=[] total=0；
- 越权 404：普通用户查他人 Key → 404；不存在 Key → 404（管理员同理）；
- 与 /usage 聚合口径一致性抽査：明细条数与聚合 total/success/failed 一致；
- 权限：管理员全量（可看他人 Key 明细），普通用户仅本人 Key；
- 参数边界：limit=0 / limit=501 / offset=-1 → 422；
- flow_name join：流程存在返回名称，孤儿行（流程已删）返回空名。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient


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


@pytest.fixture()
def conn(tmp_path):
    c = sqlite3.connect(tmp_path / "meta.db", timeout=20)
    c.execute("PRAGMA busy_timeout=15000")
    yield c
    c.close()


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


def _insert_flow(conn, name: str, owner_id: int | None = None) -> int:
    """直插一条流程（不发布，仅作 flow_name join 目标）。"""
    cur = conn.execute(
        "INSERT INTO flows (name, description, dsl, current_version, archived, starred,"
        " deleted_at, open_disabled, tags, owner_id, created_at, updated_at)"
        " VALUES (?, '', '{}', '', 0, 0, NULL, 0, '[]', ?, datetime('now'), datetime('now'))",
        (name, owner_id),
    )
    conn.commit()
    return cur.lastrowid


def _insert_run(conn, api_key_id, status: str, *, flow_id=None, version="v1",
                duration_ms=0, error="", row_count=0, minutes_ago=0) -> None:
    """直插一条 Key 归属的 flow_runs（UTC naive，时间可微调保证排序断言）。"""
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn.execute(
        "INSERT INTO flow_runs (flow_id, version, api_key_id, schedule_id, source, status,"
        " cancel_requested, duration_ms, error, row_count, params_keys, params, output,"
        " node_outputs, node_durations, result_snapshot, request_params_masked,"
        " output_preview, created_at)"
        " VALUES (?, ?, ?, NULL, 'open', ?, 0, ?, ?, ?, '[]', NULL, NULL, NULL, NULL, NULL,"
        " NULL, NULL, ?)",
        (flow_id, version, api_key_id, status, duration_ms, error, row_count, ts),
    )
    conn.commit()


def _runs(client, token: str, key_id: int, **params) -> tuple[int, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    r = client.get(f"/api/apikeys/{key_id}/runs?{qs}" if qs else f"/api/apikeys/{key_id}/runs", headers=_auth(token))
    return r.status_code, (r.json() if r.status_code == 200 else {})


def test_runs_fields_order_and_total(client, conn):
    """字段投影完整 + 新→旧排序 + total；created_at/flow_name/error 原文返回。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "明细Key")
    fid = _insert_flow(conn, "客户查询流程")
    _insert_run(conn, kid, "ok", flow_id=fid, version="v2", duration_ms=123, row_count=5, minutes_ago=3)
    _insert_run(conn, kid, "error", flow_id=fid, version="v1", duration_ms=45, error="DSL 执行失败：列不存在", row_count=0, minutes_ago=1)
    _insert_run(conn, kid, "rate_limited", flow_id=None, version="v1", duration_ms=0, error="", row_count=0, minutes_ago=0)

    code, body = _runs(client, token, kid)
    assert code == 200
    assert body["total"] == 3, body
    items = body["items"]
    assert [i["run_id"] for i in items] == [i["run_id"] for i in sorted(items, key=lambda x: -x["run_id"])]
    first = items[0]
    assert set(first) == {
        "run_id", "created_at", "flow_id", "flow_name", "version", "status",
        "duration_ms", "row_count", "error",
    }, first.keys()
    assert first["status"] == "rate_limited" and first["flow_id"] is None and first["flow_name"] == ""
    assert first["created_at"] is not None
    err = items[1]
    assert err["status"] == "error" and err["error"] == "DSL 执行失败：列不存在"
    assert err["flow_name"] == "客户查询流程" and err["version"] == "v1"
    assert err["duration_ms"] == 45 and err["row_count"] == 0
    ok = items[2]
    assert ok["status"] == "ok" and ok["version"] == "v2" and ok["duration_ms"] == 123 and ok["row_count"] == 5


def test_runs_pagination(client, conn):
    """limit/offset 分页：首 10 条 → 续 10 条 → 越界空页，total 恒为 25。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "分页Key")
    for i in range(25):
        _insert_run(conn, kid, "ok", minutes_ago=i)

    code, page1 = _runs(client, token, kid, limit=10, offset=0)
    assert code == 200 and page1["total"] == 25 and len(page1["items"]) == 10
    assert [i["run_id"] for i in page1["items"]] == sorted((i["run_id"] for i in page1["items"]), reverse=True)

    _, page2 = _runs(client, token, kid, limit=10, offset=10)
    assert len(page2["items"]) == 10 and page2["total"] == 25
    ids1 = {i["run_id"] for i in page1["items"]}
    ids2 = {i["run_id"] for i in page2["items"]}
    assert not (ids1 & ids2)  # 两页无重叠

    _, page3 = _runs(client, token, kid, limit=10, offset=20)
    assert len(page3["items"]) == 5 and page3["total"] == 25

    _, beyond = _runs(client, token, kid, limit=10, offset=30)
    assert beyond["items"] == [] and beyond["total"] == 25


def test_runs_status_filter(client, conn):
    """status 过滤：精确匹配且与 limit 组合生效。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "过滤Key")
    for s in ("ok", "ok", "error", "rate_limited", "error"):
        _insert_run(conn, kid, s)

    code, body = _runs(client, token, kid, status="error")
    assert code == 200 and body["total"] == 2, body
    assert all(i["status"] == "error" for i in body["items"])

    _, body = _runs(client, token, kid, status="ok", limit=1)
    assert body["total"] == 2 and len(body["items"]) == 1

    _, body = _runs(client, token, kid, status="running")
    assert body["total"] == 0 and body["items"] == []


def test_runs_empty_key_empty_list(client, conn):
    """有 Key 但零调用 → items=[] total=0（200，不 404）。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "冷清Key")
    code, body = _runs(client, token, kid)
    assert code == 200
    assert body["items"] == [] and body["total"] == 0


def test_runs_unauthorized_404(client, conn):
    """越权隔离：普通用户查他人 Key → 404；不存在的 Key → 404（管理员同样）。"""
    admin_tok = _login(client, "admin", "admin123")
    kid_admin = _make_key(client, admin_tok, "管理员Key")
    _insert_run(conn, kid_admin, "ok")

    user_tok = _make_user(client, admin_tok, "alice", is_admin=False)
    code, _ = _runs(client, user_tok, kid_admin)
    assert code == 404, f"普通用户应 404，实际 {code}"

    code, _ = _runs(client, admin_tok, 99999)
    assert code == 404
    code, _ = _runs(client, user_tok, 99999)
    assert code == 404


def test_runs_consistency_with_usage(client, conn):
    """与 /usage 聚合口径一致：明细 total == 聚合 total，status 计数对得上。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "一致性Key")
    for s in ("ok", "ok", "ok", "error", "rate_limited"):
        _insert_run(conn, kid, s)

    code, body = _runs(client, token, kid)
    assert code == 200 and body["total"] == 5

    r = client.get("/api/apikeys/usage", headers=_auth(token))
    assert r.status_code == 200
    u = next(x for x in r.json() if x["api_key_id"] == kid)
    assert u["total"] == body["total"] == 5
    assert u["success"] == sum(1 for i in body["items"] if i["status"] == "ok")
    assert u["failed"] == sum(1 for i in body["items"] if i["status"] == "error")
    assert u["rate_limited"] == sum(1 for i in body["items"] if i["status"] == "rate_limited")


def test_runs_admin_all_nonadmin_only_own(client, conn):
    """管理员可看他人 Key 明细；普通用户查自己 Key 正常且看不到他人数据。"""
    admin_tok = _login(client, "admin", "admin123")
    kid_admin = _make_key(client, admin_tok, "管理员Key")
    _insert_run(conn, kid_admin, "ok")

    user_tok = _make_user(client, admin_tok, "bob", is_admin=False)
    kid_bob = _make_key(client, user_tok, "BobKey")
    _insert_run(conn, kid_bob, "error")

    # 管理员：两个 Key 的明细都可见
    code, body = _runs(client, admin_tok, kid_bob)
    assert code == 200 and body["total"] == 1 and body["items"][0]["status"] == "error"
    code, body = _runs(client, admin_tok, kid_admin)
    assert code == 200 and body["total"] == 1

    # 普通用户：自己的 Key 正常，他人 Key 404
    code, body = _runs(client, user_tok, kid_bob)
    assert code == 200 and body["total"] == 1
    code, _ = _runs(client, user_tok, kid_admin)
    assert code == 404


def test_runs_param_bounds_422(client, conn):
    """参数边界：limit=0 / limit=501 / offset=-1 → 422。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "边界Key")
    for params in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
        code, _ = _runs(client, token, kid, **params)
        assert code == 422, f"{params} → {code}"


def test_runs_orphan_flow_name_empty(client, conn):
    """孤儿行（flow_id 指向已物理删除的流程）→ outerjoin 补 NULL，flow_name 空串。"""
    token = _login(client, "admin", "admin123")
    kid = _make_key(client, token, "孤儿Key")
    fid = _insert_flow(conn, "将被删除流程")
    _insert_run(conn, kid, "ok", flow_id=fid)
    conn.execute("DELETE FROM flows WHERE id = ?", (fid,))
    conn.commit()

    code, body = _runs(client, token, kid)
    assert code == 200 and body["total"] == 1
    item = body["items"][0]
    assert item["flow_id"] == fid and item["flow_name"] == ""
