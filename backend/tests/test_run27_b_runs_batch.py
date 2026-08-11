"""Run27-B 运行历史批量删除：POST /api/runs/batch-delete（ids 与 filter 二选一）。

覆盖（对照验收清单）：
- ids 模式：批量删除成功 {deleted, skipped} 计数、列表减、行物理删除；
- 越权/不存在跳过：普通用户批量删除 [自己的, 他人的, 幽灵 id] → 只删自己的，
  skipped 带 reason（forbidden/not_found），他人记录不动；
- 管理员全量可删任意运行；
- 同一请求内重复 id 只处理一次；
- 审计：ids 模式每条删除落一行（action=delete, resource=run, batch=True）；
- filter 模式：status 精确匹配只删该状态；older_than_days 只删早于 N 天；
  两者组合；普通用户 filter 仅作用自己流程（他人同状态运行不动）；
- filter 审计：汇总一行（resource_id=None，detail 记 count/筛选条件）；
- 参数校验：ids 与 filter 同时给 / 都不给 / ids 为空 / older_than_days=0 → 422；
- 匿名 401；单条 DELETE 端点不受影响（重复删除 404 语义保持）。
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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_user(client, token: str, username: str, password: str = "pass123456") -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _constant_dsl() -> dict:
    """无需数据源的常量 DSL：start → constant → output，试运行必成功。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _fail_dsl() -> dict:
    """失败 DSL：constant → script(1/0 必然抛错) → output。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "script", "label": "脚本", "config": {"expressions": [{"as": "boom", "expr": "1/0"}]}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ],
    }


def _make_flow(client, token: str, name: str = "批量删除流程", dsl: dict | None = None) -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": dsl or _constant_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _debug_run(client, token: str, flow_id: int) -> int:
    """试运行并返回新产生的运行 id（失败 DSL 的试运行也照常落历史行）。"""
    before = set(_run_ids(client, token, flow_id))
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    after = set(_run_ids(client, token, flow_id))
    new = [i for i in after if i not in before]
    assert len(new) == 1, f"试运行应恰好产生一条新记录: {new}"
    return new[0]


def _run_ids(client, token: str, flow_id: int | None = None) -> list[int]:
    params = {}
    if flow_id is not None:
        params["flow_id"] = flow_id
    r = client.get("/api/runs", params={**params, "limit": 500}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return [x["id"] for x in r.json()["items"]]


def _run_status(client, token: str, run_id: int) -> str:
    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["status"]


def _db_run_rows(meta_db) -> int:
    conn = sqlite3.connect(meta_db)
    n = conn.execute("SELECT COUNT(*) FROM flow_runs").fetchone()[0]
    conn.close()
    return n


def _set_run_created_at(meta_db, run_id: int, dt: datetime):
    """直接改库把运行时间拨到历史时刻（UTC naive，与 DB 列口径一致）。"""
    conn = sqlite3.connect(meta_db)
    conn.execute("UPDATE flow_runs SET created_at = ? WHERE id = ?", (dt.strftime("%Y-%m-%d %H:%M:%S.%f"), run_id))
    conn.commit()
    conn.close()


def _audit_items(client, token: str, **params) -> list[dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ============ ids 模式 ============

def test_batch_delete_by_ids(client, tmp_path):
    """批量删除自己的 3 条中的 2 条：{deleted:2, skipped:0}，列表只剩 1 条。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r1, r2, r3 = (_debug_run(client, token, fid) for _ in range(3))

    r = client.post("/api/runs/batch-delete", json={"ids": [r1, r2]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "skipped": []}

    assert _run_ids(client, token, fid) == [r3]
    assert _db_run_rows(tmp_path / "meta.db") == 1


def test_batch_delete_skips_forbidden_and_missing(client, tmp_path):
    """普通用户批量删除 [自己的, 他人的, 幽灵 id] → 只删自己的，其余 skipped 带原因。"""
    admin = _admin_token(client)
    alice = _create_user(client, admin, "alice")
    bob = _create_user(client, admin, "bob")
    ta = _login(client, "alice", "pass123456")
    tb = _login(client, "bob", "pass123456")

    fid_a = _make_flow(client, ta, "A 的流程")
    rid_a = _debug_run(client, ta, fid_a)
    fid_b = _make_flow(client, tb, "B 的流程")
    rid_b = _debug_run(client, tb, fid_b)

    r = client.post(
        "/api/runs/batch-delete",
        json={"ids": [rid_a, rid_b, 999999]},
        headers=_auth(ta),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "deleted": 1,
        "skipped": [
            {"id": rid_b, "reason": "forbidden"},
            {"id": 999999, "reason": "not_found"},
        ],
    }

    # 他人的运行完好无损；自己的已删
    assert rid_a not in _run_ids(client, ta, fid_a)
    assert rid_b in _run_ids(client, tb, fid_b)
    assert _db_run_rows(tmp_path / "meta.db") == 1


def test_batch_delete_admin_any(client, tmp_path):
    """管理员批量删除普通用户的运行 → 成功（管理员全量）。"""
    admin = _admin_token(client)
    alice = _create_user(client, admin, "alice")
    ta = _login(client, "alice", "pass123456")

    fid_a = _make_flow(client, ta, "A 的流程")
    rid_a = _debug_run(client, ta, fid_a)

    r = client.post("/api/runs/batch-delete", json={"ids": [rid_a]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    assert rid_a not in _run_ids(client, ta, fid_a)


def test_batch_delete_dedup_ids(client):
    """同一请求内重复 id 只处理一次。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    rid = _debug_run(client, token, fid)

    r = client.post("/api/runs/batch-delete", json={"ids": [rid, rid, rid]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    assert _run_ids(client, token, fid) == []


def test_batch_delete_audits_per_run(client):
    """ids 模式：每条删除落一行审计（action=delete, resource=run, batch=True）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r1, r2 = (_debug_run(client, token, fid) for _ in range(2))

    r = client.post("/api/runs/batch-delete", json={"ids": [r1, r2]}, headers=_auth(token))
    assert r.status_code == 200, r.text

    rows = _audit_items(client, token, action="delete", resource="run")
    batch_rows = [x for x in rows if x.get("detail", {}).get("batch")]
    assert len(batch_rows) == 2
    assert {x["resource_id"] for x in batch_rows} == {r1, r2}
    assert all(x["detail"]["flow_id"] == fid for x in batch_rows)


# ============ filter 模式 ============

def test_batch_delete_filter_status(client):
    """filter.status=error：只删失败运行，成功/限流等其余状态不动。"""
    token = _admin_token(client)
    fid_ok = _make_flow(client, token, "成功流程")
    fid_fail = _make_flow(client, token, "失败流程", dsl=_fail_dsl())
    ok_id = _debug_run(client, token, fid_ok)
    bad1 = _debug_run(client, token, fid_fail)
    bad2 = _debug_run(client, token, fid_fail)
    assert _run_status(client, token, ok_id) == "ok"
    assert _run_status(client, token, bad1) == "error"
    assert _run_status(client, token, bad2) == "error"

    r = client.post("/api/runs/batch-delete", json={"filter": {"status": "error"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "skipped": []}

    assert _run_ids(client, token, fid_fail) == []
    assert _run_ids(client, token, fid_ok) == [ok_id]


def test_batch_delete_filter_older_than_days(client, tmp_path):
    """filter.older_than_days=10：只删 30 天前的，昨天的保留；组合 status 只删该状态的历史。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    old_id = _debug_run(client, token, fid)
    recent_id = _debug_run(client, token, fid)
    _set_run_created_at(tmp_path / "meta.db", old_id, datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30))

    r = client.post("/api/runs/batch-delete", json={"filter": {"older_than_days": 10}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    assert _run_ids(client, token, fid) == [recent_id]


def test_batch_delete_filter_combined(client, tmp_path):
    """filter {status, older_than_days} 组合：仅命中「该状态且早于 N 天」。"""
    token = _admin_token(client)
    fid_ok = _make_flow(client, token, "成功流程")
    fid_fail = _make_flow(client, token, "失败流程", dsl=_fail_dsl())
    old_ok = _debug_run(client, token, fid_ok)
    old_bad = _debug_run(client, token, fid_fail)
    recent_bad = _debug_run(client, token, fid_fail)
    _set_run_created_at(tmp_path / "meta.db", old_ok, datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30))
    _set_run_created_at(tmp_path / "meta.db", old_bad, datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30))

    r = client.post(
        "/api/runs/batch-delete",
        json={"filter": {"status": "error", "older_than_days": 10}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    # 只有老失败被删：老成功（状态不符）与近失败（时间不符）保留
    assert _run_ids(client, token, fid_fail) == [recent_bad]
    assert _run_ids(client, token, fid_ok) == [old_ok]


def test_batch_delete_filter_scoped_to_own_flows(client, tmp_path):
    """普通用户 filter 仅作用自己流程：他人同状态运行不动。"""
    admin = _admin_token(client)
    alice = _create_user(client, admin, "alice")
    bob = _create_user(client, admin, "bob")
    ta = _login(client, "alice", "pass123456")
    tb = _login(client, "bob", "pass123456")

    fid_a = _make_flow(client, ta, "A 失败流程", dsl=_fail_dsl())
    rid_a = _debug_run(client, ta, fid_a)
    fid_b = _make_flow(client, tb, "B 失败流程", dsl=_fail_dsl())
    rid_b = _debug_run(client, tb, fid_b)
    assert _run_status(client, ta, rid_a) == "error"
    assert _run_status(client, tb, rid_b) == "error"

    r = client.post("/api/runs/batch-delete", json={"filter": {"status": "error"}}, headers=_auth(ta))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1, "skipped": []}
    assert rid_a not in _run_ids(client, ta, fid_a)
    assert rid_b in _run_ids(client, tb, fid_b)


def test_batch_delete_filter_audits_summary(client):
    """filter 模式：汇总一行审计（resource_id=None，detail 记 count/筛选条件）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "失败流程", dsl=_fail_dsl())
    _debug_run(client, token, fid)
    _debug_run(client, token, fid)

    r = client.post("/api/runs/batch-delete", json={"filter": {"status": "error"}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 2, "skipped": []}

    rows = _audit_items(client, token, action="delete", resource="run")
    batch_rows = [x for x in rows if x.get("detail", {}).get("batch")]
    assert len(batch_rows) == 1
    row = batch_rows[0]
    assert row["resource_id"] is None
    assert row["detail"]["count"] == 2
    assert row["detail"]["status"] == "error"
    assert row["detail"]["older_than_days"] is None


# ============ 参数校验 / 权限 ============

def test_batch_delete_requires_one_of_ids_or_filter(client):
    """ids 与 filter 同时给 / 都不给 → 422；空 ids → 422。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    rid = _debug_run(client, token, fid)

    r = client.post("/api/runs/batch-delete", json={"ids": [rid], "filter": {"status": "error"}}, headers=_auth(token))
    assert r.status_code == 422, r.text

    r = client.post("/api/runs/batch-delete", json={}, headers=_auth(token))
    assert r.status_code == 422, r.text

    r = client.post("/api/runs/batch-delete", json={"ids": []}, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "ids" in r.json()["detail"]

    r = client.post("/api/runs/batch-delete", json={"filter": {"older_than_days": 0}}, headers=_auth(token))
    assert r.status_code == 422, r.text

    # 参数非法不影响已有记录
    assert rid in _run_ids(client, token, fid)


def test_batch_delete_requires_login(client):
    assert client.post("/api/runs/batch-delete", json={"ids": [1]}).status_code == 401
    assert client.post("/api/runs/batch-delete", json={"filter": {"status": "error"}}).status_code == 401


def test_single_delete_unchanged(client):
    """单条 DELETE 端点保持原语义：删除后重复删 404。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    rid = _debug_run(client, token, fid)

    assert client.delete(f"/api/runs/{rid}", headers=_auth(token)).status_code == 204
    assert client.delete(f"/api/runs/{rid}", headers=_auth(token)).status_code == 404
