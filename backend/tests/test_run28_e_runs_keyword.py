"""Run28-E 运行历史关键词筛选：GET /api/runs?q=（error 文本 / 流程名 ILIKE 模糊匹配）。

覆盖（对照验收清单）：
- q 命中 error 文本（大小写不敏感，%q% 子串匹配）；
- q 不命中 → 空列表；
- q 空串 / 纯空白 → 等同不传（返回全部）；
- q 与 status 叠加（AND）；
- q 与 flow_id 叠加（AND）；
- 特殊字符 % _ 转义：按字面量匹配，不当作 LIKE 通配符；
- q 命中流程名（加分项，与 error 匹配二选一；大小写不敏感）；
- 匿名 401 保持。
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
    """标准造数：flow A「AlphaConnect」1 条 ok + flow B「BetaFlow」2 条 error，
    error 文本经 DB 直改受控（r1 含 connect 但 ok 态，供状态叠加用例使用）。"""
    token = _login(client, "admin", "admin123")
    auth = _auth(token)
    fa = _make_flow(client, auth, "AlphaConnect", _constant_dsl())
    r1 = _debug_run(client, token, fa)
    fb = _make_flow(client, auth, "BetaFlow", _fail_dsl())
    r2 = _debug_run(client, token, fb)
    r3 = _debug_run(client, token, fb)
    db_path = str(tmp_path / "meta.db")
    _set_error_text(db_path, r1, "connect ignored")
    _set_error_text(db_path, r2, "connect timeout")
    _set_error_text(db_path, r3, "CONNECT reset")
    return {"token": token, "auth": auth, "fa": fa, "fb": fb, "r1": r1, "r2": r2, "r3": r3, "db": db_path}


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


def _fail_dsl() -> dict:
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


def _set_error_text(db_path: str, run_id: int, text: str):
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE flow_runs SET error = ? WHERE id = ?", (text, run_id))
    conn.commit()
    conn.close()


def _insert_run(db_path: str, flow_id: int, status: str, error: str) -> int:
    """直插一条受控运行（特殊字符用例：error 含 % _ 字面量）。"""
    conn = sqlite3.connect(db_path)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    cur = conn.execute(
        "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count,"
        " params_keys, error, cancel_requested, created_at) VALUES (?, ?, ?, ?, 0, 0, '[]', ?, 0, ?)",
        (flow_id, "draft", "debug", status, error, now),
    )
    conn.commit()
    run_id = cur.lastrowid
    conn.close()
    return run_id


def _ids(items: list[dict]) -> set[int]:
    return {x["id"] for x in items}


def test_q_matches_error_case_insensitive(client, seeded):
    """q 命中 error 文本：子串匹配 + 大小写不敏感。"""
    items = _list_runs(client, seeded["token"], q="connect")
    assert _ids(items) == {seeded["r1"], seeded["r2"], seeded["r3"]}
    r = client.get("/api/runs", params={"q": "connect", "limit": 500}, headers=seeded["auth"])
    assert r.json()["total"] == 3


def test_q_no_match(client, seeded):
    items = _list_runs(client, seeded["token"], q="nonexistent-keyword-xyz")
    assert items == []
    r = client.get("/api/runs", params={"q": "nonexistent-keyword-xyz"}, headers=seeded["auth"])
    assert r.json()["total"] == 0


def test_q_empty_string_equals_not_passed(client, seeded):
    """空串 / 纯空白 q 等同不传：返回全部。"""
    assert len(_list_runs(client, seeded["token"])) == 3
    assert _ids(_list_runs(client, seeded["token"], q="")) == {seeded["r1"], seeded["r2"], seeded["r3"]}
    assert _ids(_list_runs(client, seeded["token"], q="   ")) == {seeded["r1"], seeded["r2"], seeded["r3"]}


def test_q_stacks_with_status(client, seeded):
    """q 与 status 叠加：AND 语义——ok 运行 error 也含关键词时不命中 error 筛选。"""
    assert _ids(_list_runs(client, seeded["token"], q="connect", status="error")) == {seeded["r2"], seeded["r3"]}
    assert _ids(_list_runs(client, seeded["token"], q="connect", status="ok")) == {seeded["r1"]}


def test_q_stacks_with_flow_id(client, seeded):
    """q 与 flow_id 叠加：只在该流程内匹配。"""
    assert _ids(_list_runs(client, seeded["token"], q="connect", flow_id=seeded["fa"])) == {seeded["r1"]}
    assert _ids(_list_runs(client, seeded["token"], q="connect", flow_id=seeded["fb"])) == {seeded["r2"], seeded["r3"]}


def test_q_special_chars_escaped(client, seeded):
    """% _ 按字面量匹配：q=% 不因通配符命中全部，只命中含字面 % 的行。"""
    r_special = _insert_run(seeded["db"], seeded["fa"], "error", "disk 50%_full")
    r_plain = _insert_run(seeded["db"], seeded["fa"], "error", "connection refused")

    assert _ids(_list_runs(client, seeded["token"], q="%")) == {r_special}
    assert _ids(_list_runs(client, seeded["token"], q="_")) == {r_special}
    assert _ids(_list_runs(client, seeded["token"], q="50%_f")) == {r_special}
    assert _ids(_list_runs(client, seeded["token"], q="50%_full")) == {r_special}
    assert _ids(_list_runs(client, seeded["token"], q="refused")) == {r_plain}


def test_q_matches_flow_name(client, seeded):
    """加分项：q 命中流程名（大小写不敏感）——返回该流程运行（error 不含该词，纯靠流程名命中）。"""
    assert _ids(_list_runs(client, seeded["token"], q="alphaconnect")) == {seeded["r1"]}
    assert _ids(_list_runs(client, seeded["token"], q="BETA")) == {seeded["r2"], seeded["r3"]}
    # flow_name 字段照常返回（CSV 导出依赖）
    items = _list_runs(client, seeded["token"], q="AlphaConnect")
    assert all(x["flow_name"] == "AlphaConnect" for x in items)


def test_q_anonymous_401(client):
    r = client.get("/api/runs", params={"q": "connect"})
    assert r.status_code == 401
