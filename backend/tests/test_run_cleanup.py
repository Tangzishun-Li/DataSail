"""H1 运行历史清理与保留策略：DELETE 单条 + POST cleanup 批量清理。

覆盖：
- 单条删除：删除后 GET 列表不再出现 / 详情 404 / 行物理删除（含快照 JSON 列）；
- 权限：不存在 404、他人流程的运行 403（管理员全量）、匿名 401；
- 批量清理：keep_recent 保留最近 N 条、默认 100、keep_recent=0 清空、
  flow_id 限定、before 时间过滤（含时区归一）、普通用户仅作用自己的运行、
  幂等（二次调用 deleted=0）、非法参数 422。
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


def _make_flow(client, token: str, name: str = "H1 流程") -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": _constant_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _debug_run(client, token: str, flow_id: int, params: dict | None = None) -> int:
    """试运行并返回新产生的运行 id（debug-run 响应不带 run_id，按列表增量判定）。"""
    before = set(_run_ids(client, token, flow_id))
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": params or {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    after = _run_ids(client, token, flow_id)
    new = [i for i in after if i not in before]
    assert len(new) == 1, f"试运行应恰好产生一条新记录: {new}"
    return new[0]


def _set_run_created_at(meta_db, run_id: int, dt: datetime):
    """直接改库把运行时间拨到历史时刻（UTC naive，与 DB 列口径一致）。"""
    conn = sqlite3.connect(meta_db)
    conn.execute("UPDATE flow_runs SET created_at = ? WHERE id = ?", (dt.strftime("%Y-%m-%d %H:%M:%S.%f"), run_id))
    conn.commit()
    conn.close()


def _run_ids(client, token: str, flow_id: int | None = None) -> list[int]:
    params = {}
    if flow_id is not None:
        params["flow_id"] = flow_id
    r = client.get("/api/runs", params={**params, "limit": 500}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return [x["id"] for x in r.json()["items"]]


def _db_run_rows(meta_db) -> int:
    conn = sqlite3.connect(meta_db)
    n = conn.execute("SELECT COUNT(*) FROM flow_runs").fetchone()[0]
    conn.close()
    return n


# ============ 单条删除 ============

def test_delete_single_run(client, tmp_path):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r1 = _debug_run(client, token, fid)
    r2 = _debug_run(client, token, fid)
    assert r1 != r2

    # 删除带快照的运行：行内 JSON 列（result_snapshot 等）随行物理删除
    r = client.delete(f"/api/runs/{r1}", headers=_auth(token))
    assert r.status_code == 204, r.text

    # 列表不再出现；详情 404；库中行数 -1（另一条仍在）
    assert r1 not in _run_ids(client, token, fid)
    assert client.get(f"/api/runs/{r1}", headers=_auth(token)).status_code == 404
    assert _db_run_rows(tmp_path / "meta.db") == 1  # 另一条仍在
    assert _run_ids(client, token, fid) == [r2]


def test_delete_twice_404(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    rid = _debug_run(client, token, fid)
    assert client.delete(f"/api/runs/{rid}", headers=_auth(token)).status_code == 204
    assert client.delete(f"/api/runs/{rid}", headers=_auth(token)).status_code == 404


def test_delete_missing_run_404(client):
    token = _admin_token(client)
    assert client.delete("/api/runs/999999", headers=_auth(token)).status_code == 404


def test_delete_requires_login(client):
    assert client.delete("/api/runs/1").status_code == 401


def test_delete_other_users_run_403(client, tmp_path):
    admin = _admin_token(client)
    alice = _create_user(client, admin, "alice")
    bob = _create_user(client, admin, "bob")
    ta = _login(client, "alice", "pass123456")
    tb = _login(client, "bob", "pass123456")

    fid_a = _make_flow(client, ta, "A 的流程")
    rid_a = _debug_run(client, ta, fid_a)

    # Bob 删 Alice 的运行 → 403（写操作明确拒绝，与读接口 404 口径区分）
    r = client.delete(f"/api/runs/{rid_a}", headers=_auth(tb))
    assert r.status_code == 403, r.text
    # 记录仍在
    assert rid_a in _run_ids(client, ta, fid_a)
    # 管理员全量可删
    assert client.delete(f"/api/runs/{rid_a}", headers=_auth(admin)).status_code == 204
    assert rid_a not in _run_ids(client, ta, fid_a)


# ============ 批量清理 ============

def test_cleanup_keep_recent(client, tmp_path):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    ids = [_debug_run(client, token, fid) for _ in range(5)]

    r = client.post("/api/runs/cleanup", json={"flow_id": fid, "keep_recent": 2}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 3}

    remain = _run_ids(client, token, fid)
    assert sorted(remain) == sorted(ids[-2:])  # 保留最近 2 条（id 最大）
    assert _db_run_rows(tmp_path / "meta.db") == 2


def test_cleanup_default_keep_100(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    ids = [_debug_run(client, token, fid) for _ in range(3)]

    # 不传 keep_recent：默认 100，3 ≤ 100 不删
    r = client.post("/api/runs/cleanup", json={"flow_id": fid}, headers=_auth(token))
    assert r.json() == {"deleted": 0}
    assert sorted(_run_ids(client, token, fid)) == sorted(ids)


def test_cleanup_keep_zero_deletes_all(client, tmp_path):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    ids = [_debug_run(client, token, fid) for _ in range(3)]

    r = client.post("/api/runs/cleanup", json={"flow_id": fid, "keep_recent": 0}, headers=_auth(token))
    assert r.json() == {"deleted": 3}
    assert _run_ids(client, token, fid) == []
    assert _db_run_rows(tmp_path / "meta.db") == 0


def test_cleanup_before_filter(client, tmp_path):
    """before 只删早于该时刻的记录：保留最近 N 条与时间过滤叠加。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    ids = [_debug_run(client, token, fid) for _ in range(3)]
    meta_db = tmp_path / "meta.db"
    old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
    recent = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    _set_run_created_at(meta_db, ids[0], old)
    _set_run_created_at(meta_db, ids[1], recent)

    # before=10 天前：只命中 30 天前那条；keep_recent=2 ≥ 命中数 → 不删
    r = client.post(
        "/api/runs/cleanup",
        json={"flow_id": fid, "before": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(), "keep_recent": 2},
        headers=_auth(token),
    )
    assert r.json() == {"deleted": 0}

    # keep_recent=0 + before=10 天前：删除 30 天前那条，昨天的保留
    r = client.post(
        "/api/runs/cleanup",
        json={"flow_id": fid, "before": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(), "keep_recent": 0},
        headers=_auth(token),
    )
    assert r.json() == {"deleted": 1}
    remain = _run_ids(client, token, fid)
    assert ids[0] not in remain and ids[1] in remain and ids[2] in remain


def test_cleanup_before_naive_iso_treated_as_utc(client, tmp_path):
    """naive ISO（无时区）按 UTC 处理，与 DB 列口径一致。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    rid = _debug_run(client, token, fid)
    meta_db = tmp_path / "meta.db"
    _set_run_created_at(meta_db, rid, datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=5))

    r = client.post(
        "/api/runs/cleanup",
        json={"flow_id": fid, "before": "2000-01-01T00:00:00", "keep_recent": 0},
        headers=_auth(token),
    )
    assert r.json() == {"deleted": 0}  # 2000 年早于一切 → 无命中

    r = client.post(
        "/api/runs/cleanup",
        json={"flow_id": fid, "before": "2099-01-01T00:00:00", "keep_recent": 0},
        headers=_auth(token),
    )
    assert r.json() == {"deleted": 1}


def test_cleanup_flow_id_scope(client):
    token = _admin_token(client)
    f1 = _make_flow(client, token, "流程一")
    f2 = _make_flow(client, token, "流程二")
    ids1 = [_debug_run(client, token, f1) for _ in range(3)]
    ids2 = [_debug_run(client, token, f2) for _ in range(2)]

    # 只清流程一：keep_recent=0 → 删 3 条，流程二不动
    r = client.post("/api/runs/cleanup", json={"flow_id": f1, "keep_recent": 0}, headers=_auth(token))
    assert r.json() == {"deleted": 3}
    assert _run_ids(client, token, f1) == []
    assert sorted(_run_ids(client, token, f2)) == sorted(ids2)


def test_cleanup_scoped_to_own_flows(client, tmp_path):
    """普通用户清理只作用于自己流程的运行；管理员全量。"""
    admin = _admin_token(client)
    _create_user(client, admin, "alice")
    _create_user(client, admin, "bob")
    ta = _login(client, "alice", "pass123456")
    tb = _login(client, "bob", "pass123456")

    fa = _make_flow(client, ta, "A 流程")
    fb = _make_flow(client, tb, "B 流程")
    ids_a = [_debug_run(client, ta, fa) for _ in range(3)]
    ids_b = [_debug_run(client, tb, fb) for _ in range(2)]

    # Alice 清理（keep_recent=0）：只删自己的 3 条，Bob 的 2 条不动
    r = client.post("/api/runs/cleanup", json={"keep_recent": 0}, headers=_auth(ta))
    assert r.json() == {"deleted": 3}
    assert _run_ids(client, ta, fa) == []
    assert sorted(_run_ids(client, tb, fb)) == sorted(ids_b)

    # 管理员清理：全量（含 Bob 剩余）
    r = client.post("/api/runs/cleanup", json={"keep_recent": 0}, headers=_auth(admin))
    assert r.json() == {"deleted": 2}
    assert _db_run_rows(tmp_path / "meta.db") == 0


def test_cleanup_idempotent(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    for _ in range(4):
        _debug_run(client, token, fid)

    first = client.post("/api/runs/cleanup", json={"flow_id": fid, "keep_recent": 1}, headers=_auth(token))
    assert first.json() == {"deleted": 3}
    second = client.post("/api/runs/cleanup", json={"flow_id": fid, "keep_recent": 1}, headers=_auth(token))
    assert second.json() == {"deleted": 0}
    assert len(_run_ids(client, token, fid)) == 1


def test_cleanup_requires_login(client):
    assert client.post("/api/runs/cleanup", json={"keep_recent": 1}).status_code == 401


def test_cleanup_invalid_params_422(client):
    token = _admin_token(client)
    assert client.post("/api/runs/cleanup", json={"keep_recent": -1}, headers=_auth(token)).status_code == 422
    assert client.post("/api/runs/cleanup", json={"keep_recent": 10**9}, headers=_auth(token)).status_code == 422
    assert client.post("/api/runs/cleanup", json={"before": "not-a-date"}, headers=_auth(token)).status_code == 422
