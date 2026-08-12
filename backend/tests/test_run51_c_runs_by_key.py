"""Run51-C 运行历史按 API Key 筛选：GET /api/runs?api_key_id=N。

覆盖（对照验收清单）：
- 按 key_id 过滤命中：仅返回该 Key 的 open 运行（含成功/失败/限流各状态），
  其它 Key 与无 Key（debug）运行排除，total 正确，响应结构 {items,total} 不变；
- 与 source/status 组合：api_key_id 不强制 source（单独传即可命中），
  与 source=open AND 叠加不缩水、与 source=debug 组合为空、与 status 组合精确；
- 越权 404：普通用户查他人 Key → 404（不泄露存在性），不存在 Key → 404，
  管理员全量（可查他人 Key）；流程归属作用域仍生效（他人流程上的运行不可见）；
- 无 key 参数行为不变：不传 api_key_id 时全量可见（与改动前一致）；
- 软删 Key 兼容：Key 删除后旧运行仍保留在历史中（api_key_id 原样、无级联清理、
  全量列表可见），但按该 id 过滤 → 404（Key 行已不存在，与 /api/apikeys/{id}/runs 同语义）。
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


def _make_user(client, token: str, username: str) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, "pass123456")


def _make_key(client, token: str, name: str, flow_id: int | None = None,
              rate_limit_per_minute: int = 60) -> int:
    body: dict = {"name": name}
    if flow_id is not None:
        body["flow_id"] = flow_id
    body["rate_limit_per_minute"] = rate_limit_per_minute
    r = client.post("/api/apikeys", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _insert_flow(conn, name: str, owner_id: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO flows (name, description, dsl, current_version, archived, starred,"
        " deleted_at, open_disabled, tags, owner_id, created_at, updated_at)"
        " VALUES (?, '', '{}', '', 0, 0, NULL, 0, '[]', ?, datetime('now'), datetime('now'))",
        (name, owner_id),
    )
    conn.commit()
    return cur.lastrowid


def _insert_run(conn, api_key_id, status: str, *, flow_id=None, source: str = "open",
                version="v1", minutes_ago=0) -> None:
    """直插一条 flow_runs（UTC naive；api_key_id 非空即 Key 鉴权的 open 运行）。"""
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn.execute(
        "INSERT INTO flow_runs (flow_id, version, api_key_id, schedule_id, source, status,"
        " cancel_requested, duration_ms, error, row_count, params_keys, params, output,"
        " node_outputs, node_durations, result_snapshot, request_params_masked,"
        " output_preview, created_at)"
        " VALUES (?, ?, ?, NULL, ?, ?, 0, 0, '', 0, '[]', NULL, NULL, NULL, NULL, NULL,"
        " NULL, NULL, ?)",
        (flow_id, version, api_key_id, source, status, ts),
    )
    conn.commit()


def _runs(client, token: str, **params) -> tuple[int, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    r = client.get(f"/api/runs?{qs}" if qs else "/api/runs", headers=_auth(token))
    return r.status_code, (r.json() if r.status_code == 200 else {})


def _setup_alice(client, conn) -> tuple[str, int, int, int, str]:
    """alice：流程 flowA + Key KA/KB + 各来源运行（KA ok/error、KB ok/rate_limited、debug）。"""
    admin_tok = _login(client, "admin", "admin123")
    alice_tok = _make_user(client, admin_tok, "alice")
    flow_id = _insert_flow(conn, "alice流程", owner_id=_user_id(client, admin_tok, "alice"))
    kid_a = _make_key(client, alice_tok, "KeyA", flow_id=flow_id)
    kid_b = _make_key(client, alice_tok, "KeyB", flow_id=flow_id)
    _insert_run(conn, kid_a, "ok", flow_id=flow_id, minutes_ago=3)
    _insert_run(conn, kid_a, "error", flow_id=flow_id, minutes_ago=2)
    _insert_run(conn, kid_b, "ok", flow_id=flow_id, minutes_ago=1)
    _insert_run(conn, kid_b, "rate_limited", flow_id=flow_id, minutes_ago=0)
    _insert_run(conn, None, "ok", flow_id=flow_id, source="debug", minutes_ago=4)
    return alice_tok, flow_id, kid_a, kid_b, admin_tok


def _user_id(client, admin_tok: str, username: str) -> int:
    r = client.get("/api/users", headers=_auth(admin_tok))
    return next(u["id"] for u in r.json() if u["username"] == username)


def test_filter_by_key_id_hits_and_excludes(client, conn):
    """按 key_id 过滤命中：只返回该 Key 的调用（含成功/失败/限流），结构 {items,total} 不变。"""
    alice_tok, _, kid_a, kid_b, _ = _setup_alice(client, conn)

    code, body = _runs(client, alice_tok, api_key_id=kid_a)
    assert code == 200
    assert body["total"] == 2, body
    items = body["items"]
    assert all(i["api_key_id"] == kid_a for i in items), [i["api_key_id"] for i in items]
    assert {i["status"] for i in items} == {"ok", "error"}, [i["status"] for i in items]
    # 响应结构不变：仍含 id/flow_id/source/status 等既有字段
    assert set(items[0]) >= {"id", "flow_id", "api_key_id", "source", "status", "created_at"}

    code, body = _runs(client, alice_tok, api_key_id=kid_b)
    assert code == 200
    assert body["total"] == 2
    assert {i["status"] for i in body["items"]} == {"ok", "rate_limited"}
    assert all(i["source"] == "open" for i in body["items"])


def test_no_source_required_and_combine_with_source_status(client, conn):
    """api_key_id 不强制 source；与 source/status 参数 AND 叠加精确。"""
    alice_tok, _, kid_a, kid_b, _ = _setup_alice(client, conn)

    # 单独 api_key_id（不带 source）即命中——语义：直接过滤 FlowRun.api_key_id
    code, body = _runs(client, alice_tok, api_key_id=kid_a)
    assert code == 200 and body["total"] == 2
    # 与 source=open 组合：同量不缩水
    code, body = _runs(client, alice_tok, api_key_id=kid_a, source="open")
    assert code == 200 and body["total"] == 2
    # 与 source=debug 组合：open 运行被排除 → 空
    code, body = _runs(client, alice_tok, api_key_id=kid_a, source="debug")
    assert code == 200 and body["total"] == 0 and body["items"] == []
    # 与 status 组合：精确过滤
    code, body = _runs(client, alice_tok, api_key_id=kid_a, status="error")
    assert code == 200 and body["total"] == 1 and body["items"][0]["status"] == "error"
    code, body = _runs(client, alice_tok, api_key_id=kid_b, status="rate_limited")
    assert code == 200 and body["total"] == 1 and body["items"][0]["status"] == "rate_limited"


def test_cross_user_404_and_admin_full(client, conn):
    """越权防枚举：他人 Key 404、不存在 Key 404；管理员全量可查他人 Key。"""
    alice_tok, _, kid_a, _, admin_tok = _setup_alice(client, conn)
    bob_tok = _make_user(client, admin_tok, "bob")

    # bob 查 alice 的 Key → 404（不泄露存在性）
    code, _ = _runs(client, bob_tok, api_key_id=kid_a)
    assert code == 404
    # 不存在的 Key → 404（管理员同理）
    code, _ = _runs(client, alice_tok, api_key_id=999999)
    assert code == 404
    code, _ = _runs(client, admin_tok, api_key_id=999999)
    assert code == 404
    # 管理员全量：可查 alice 的 Key 且结果一致
    code, body = _runs(client, admin_tok, api_key_id=kid_a)
    assert code == 200 and body["total"] == 2


def test_flow_scope_still_applies(client, conn):
    """流程归属作用域仍生效：他人流程上的运行（即使 api_key_id 是本人 Key）不可见。"""
    alice_tok, flow_a, kid_a, _, admin_tok = _setup_alice(client, conn)
    bob_tok = _make_user(client, admin_tok, "bob")
    flow_b = _insert_flow(conn, "bob流程", owner_id=_user_id(client, admin_tok, "bob"))
    # 直插：bob 的流程上挂一条 api_key_id=alice 的 Key 的运行（DB 层防御场景）
    _insert_run(conn, kid_a, "ok", flow_id=flow_b, minutes_ago=1)

    code, body = _runs(client, alice_tok, api_key_id=kid_a)
    assert code == 200 and body["total"] == 2, body  # bob 流程上的运行被 flow 归属过滤
    assert all(i["flow_id"] == flow_a for i in body["items"])
    # 无 key 参数时同样只可见本人流程
    code, body = _runs(client, alice_tok)
    assert code == 200 and all(i["flow_id"] == flow_a for i in body["items"])


def test_no_key_param_behavior_unchanged(client, conn):
    """不传 api_key_id：行为与改动前一致——本人流程全部运行可见（Key 运行 + debug）。"""
    alice_tok, flow_id, kid_a, kid_b, _ = _setup_alice(client, conn)
    code, body = _runs(client, alice_tok)
    assert code == 200
    assert body["total"] == 5, body  # KA×2 + KB×2 + debug×1
    sources = {i["source"] for i in body["items"]}
    assert sources == {"open", "debug"}, sources
    key_ids = {i["api_key_id"] for i in body["items"]}
    assert key_ids == {kid_a, kid_b, None}, key_ids
    assert all(i["flow_id"] == flow_id for i in body["items"])


def test_deleted_key_runs_remain(client, conn):
    """软删 Key 兼容：Key 删除后旧运行仍保留（无级联、api_key_id 原样、全量列表可见），
    但按该 id 过滤 → 404（Key 行已不存在，与 /api/apikeys/{id}/runs 同语义）。"""
    alice_tok, flow_id, kid_a, kid_b, admin_tok = _setup_alice(client, conn)

    # 删除 KeyB（物理删行，运行历史不动）
    r = client.delete(f"/api/apikeys/{kid_b}", headers=_auth(alice_tok))
    assert r.status_code == 204

    # 全量列表：KeyB 的旧运行仍在，api_key_id 原样保留
    code, body = _runs(client, alice_tok)
    assert code == 200 and body["total"] == 5, body
    b_runs = [i for i in body["items"] if i["api_key_id"] == kid_b]
    assert len(b_runs) == 2, b_runs
    assert {i["status"] for i in b_runs} == {"ok", "rate_limited"}
    assert all(i["flow_id"] == flow_id for i in b_runs)

    # 按已删 Key 过滤 → 404（本人/管理员一致）
    code, _ = _runs(client, alice_tok, api_key_id=kid_b)
    assert code == 404
    code, _ = _runs(client, admin_tok, api_key_id=kid_b)
    assert code == 404

    # 未删 Key 的过滤不受影响
    code, body = _runs(client, alice_tok, api_key_id=kid_a)
    assert code == 200 and body["total"] == 2
