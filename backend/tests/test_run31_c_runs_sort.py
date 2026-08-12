"""Run31-C 运行历史列表排序：GET /api/runs?sort=&order=。

覆盖（对照验收清单）：
- 各白名单字段排序断言：id / duration_ms / row_count / status / created_at × asc/desc；
- 非法 sort / order → 422（FastAPI Literal 校验）；
- 默认（不传参数）保持 id desc 不变；
- sort 与既有筛选（status）叠加；
- duration_ms / row_count 为 NULL 时排最后（asc/desc 两个方向一致，
  兜底 case 表达式；用可空列重建的表模拟存量库异常数据）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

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
def seeded(client, tmp_path):
    """标准造数：1 个流程 4 条运行，经 DB 直改受控
    duration_ms / row_count / status / created_at（互不相同，排序断言确定性）。"""
    token = _login(client, "admin", "admin123")
    auth = _auth(token)
    fa = _make_flow(client, auth, "SortFlow", _constant_dsl())
    runs = [_debug_run(client, token, fa) for _ in range(4)]
    r1, r2, r3, r4 = runs
    db_path = str(tmp_path / "meta.db")
    _set_run_fields(
        db_path,
        [
            (r1, 300, 10, "ok", "2026-01-01 10:00:00"),
            (r2, 100, 30, "error", "2026-01-01 10:10:00"),
            (r3, 200, 20, "ok", "2026-01-01 10:20:00"),
            (r4, 50, 5, "rate_limited", "2026-01-01 10:30:00"),
        ],
    )
    return {"token": token, "auth": auth, "fa": fa, "ids": [r1, r2, r3, r4]}


@pytest.fixture()
def nullable_runs(client, tmp_path):
    """NULL 兜底：把 flow_runs 重建为 duration_ms / row_count 可空（模拟存量库异常数据），
    直插 3 条运行——duration 1 条 NULL、row_count 1 条 NULL。"""
    token = _login(client, "admin", "admin123")
    fa = _make_flow(client, _auth(token), "NullFlow", _constant_dsl())
    db_path = str(tmp_path / "meta.db")
    conn = sqlite3.connect(db_path)
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='flow_runs'"
    ).fetchone()[0]
    sql = (
        sql.replace("duration_ms INTEGER NOT NULL", "duration_ms INTEGER")
        .replace("row_count INTEGER NOT NULL", "row_count INTEGER")
    )
    conn.execute("DROP TABLE flow_runs")
    conn.execute(sql)
    for idx_sql in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='flow_runs'"
    ):
        conn.execute(idx_sql[0])
    conn.commit()

    # 直插 3 条：a=100ms/10行，b=duration NULL/20行，c=200ms/row_count NULL
    ids = []
    for row in (
        (100, 10, "2026-02-01 10:00:00"),
        (None, 20, "2026-02-01 10:10:00"),
        (200, None, "2026-02-01 10:20:00"),
    ):
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count,"
            " params_keys, error, cancel_requested, created_at) VALUES (?, 'draft', 'debug',"
            " 'ok', ?, ?, '[]', '', 0, ?)",
            (fa, row[0], row[1], row[2]),
        )
        ids.append(cur.lastrowid)
    conn.commit()
    conn.close()
    return {"token": token, "auth": _auth(token), "a": ids[0], "b": ids[1], "c": ids[2]}


def _login(client: TestClient, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _constant_dsl() -> dict:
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


def _make_flow(client: TestClient, auth: dict, name: str, dsl: dict) -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": dsl}, headers=auth)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _debug_run(client: TestClient, token: str, flow_id: int) -> int:
    before = {x["id"] for x in _list_runs(client, token)}
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    after = {x["id"] for x in _list_runs(client, token)}
    new = after - before
    assert len(new) == 1, f"试运行应恰好产生一条新记录: {new}"
    return new.pop()


def _list_runs(client: TestClient, token: str, **params) -> list[dict]:
    r = client.get("/api/runs", params={**params, "limit": 500}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _set_run_fields(db_path: str, rows: list[tuple[int, int, int, str, str]]):
    """DB 直改：duration_ms / row_count / status / created_at 受控（created_at 为 UTC naive）。"""
    conn = sqlite3.connect(db_path)
    for run_id, dur, rows_cnt, status, created in rows:
        conn.execute(
            "UPDATE flow_runs SET duration_ms = ?, row_count = ?, status = ?, created_at = ? WHERE id = ?",
            (dur, rows_cnt, status, created, run_id),
        )
    conn.commit()
    conn.close()


def _ids(items: list[dict]) -> list[int]:
    return [x["id"] for x in items]


# ---------- 各白名单字段排序断言 ----------

def test_default_id_desc_unchanged(client, seeded):
    """不传 sort/order：保持默认 id desc（原行为不变）。"""
    items = _list_runs(client, seeded["token"])
    assert _ids(items) == list(reversed(seeded["ids"]))


def test_sort_id_asc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="id", order="asc")
    assert _ids(items) == seeded["ids"]


def test_sort_duration_desc(client, seeded):
    """耗时降序：300 → 200 → 100 → 50。"""
    items = _list_runs(client, seeded["token"], sort="duration_ms", order="desc")
    assert [x["duration_ms"] for x in items] == [300, 200, 100, 50]
    assert _ids(items) == [seeded["ids"][0], seeded["ids"][2], seeded["ids"][1], seeded["ids"][3]]


def test_sort_duration_asc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="duration_ms", order="asc")
    assert [x["duration_ms"] for x in items] == [50, 100, 200, 300]


def test_sort_row_count_desc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="row_count", order="desc")
    assert [x["row_count"] for x in items] == [30, 20, 10, 5]
    assert _ids(items) == [seeded["ids"][1], seeded["ids"][2], seeded["ids"][0], seeded["ids"][3]]


def test_sort_row_count_asc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="row_count", order="asc")
    assert [x["row_count"] for x in items] == [5, 10, 20, 30]


def test_sort_status_asc(client, seeded):
    """status 字符串升序：error < ok < rate_limited；同值 ok 两行集合一致。"""
    items = _list_runs(client, seeded["token"], sort="status", order="asc")
    statuses = [x["status"] for x in items]
    assert statuses[0] == "error" and statuses[-1] == "rate_limited"
    assert statuses[1] == statuses[2] == "ok"
    assert set(_ids(items)[1:3]) == {seeded["ids"][0], seeded["ids"][2]}


def test_sort_status_desc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="status", order="desc")
    statuses = [x["status"] for x in items]
    assert statuses[0] == "rate_limited" and statuses[-1] == "error"


def test_sort_created_at_asc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="created_at", order="asc")
    assert _ids(items) == seeded["ids"]


def test_sort_created_at_desc(client, seeded):
    items = _list_runs(client, seeded["token"], sort="created_at", order="desc")
    assert _ids(items) == list(reversed(seeded["ids"]))


# ---------- 非法值 422 ----------

def test_invalid_sort_422(client, seeded):
    r = client.get("/api/runs", params={"sort": "flow_name"}, headers=seeded["auth"])
    assert r.status_code == 422
    r = client.get("/api/runs", params={"sort": "total"}, headers=seeded["auth"])
    assert r.status_code == 422


def test_invalid_order_422(client, seeded):
    r = client.get("/api/runs", params={"order": "sideways"}, headers=seeded["auth"])
    assert r.status_code == 422
    r = client.get("/api/runs", params={"order": "ASC"}, headers=seeded["auth"])
    assert r.status_code == 422


# ---------- 与既有筛选叠加 ----------

def test_sort_stacks_with_status_filter(client, seeded):
    """sort 与 status 筛选叠加：只排序命中行。"""
    items = _list_runs(client, seeded["token"], sort="duration_ms", order="desc", status="ok")
    assert [(x["id"], x["duration_ms"]) for x in items] == [
        (seeded["ids"][0], 300),
        (seeded["ids"][2], 200),
    ]


# ---------- NULL 兜底：NULL 排最后（asc/desc 方向一致） ----------

def test_null_duration_last_both_directions(client, nullable_runs):
    """duration_ms 为 NULL 的行在 asc / desc 两个方向都排最后（b=NULL）。"""
    asc = _list_runs(client, nullable_runs["token"], sort="duration_ms", order="asc")
    assert _ids(asc) == [nullable_runs["a"], nullable_runs["c"], nullable_runs["b"]]
    desc = _list_runs(client, nullable_runs["token"], sort="duration_ms", order="desc")
    assert _ids(desc) == [nullable_runs["c"], nullable_runs["a"], nullable_runs["b"]]


def test_null_row_count_last_both_directions(client, nullable_runs):
    """row_count 为 NULL 的行在 asc / desc 两个方向都排最后（c=NULL）。"""
    asc = _list_runs(client, nullable_runs["token"], sort="row_count", order="asc")
    assert _ids(asc) == [nullable_runs["a"], nullable_runs["b"], nullable_runs["c"]]
    desc = _list_runs(client, nullable_runs["token"], sort="row_count", order="desc")
    assert _ids(desc) == [nullable_runs["b"], nullable_runs["a"], nullable_runs["c"]]
