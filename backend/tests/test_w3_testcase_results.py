"""W3 测试用例结果持久化：FlowTestCase 最近一次运行结果（last_pass / last_run_at）。

覆盖：
- 新建用例：last_pass / last_run_at 均为 None（从未跑过）
- 单个 run：结果落库（通过 True，时间非空）
- run-all：通过/失败用例都写回（失败也写 False，时间非空）
- 存量库（无 last_pass / last_run_at 列）init_db 迁移补列不炸，旧数据 NULL 可见
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine  # noqa: F401  # 与 test_run13 保持一致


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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client, token) -> int:
    """常量 2 行 → 输出（与 test_run13 同款基准流程）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "W3 回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_case(client, token, flow_id: int, name: str, expected: dict | None) -> int:
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": name, "params": {}, "expected": expected},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _list_cases(client, token, flow_id: int) -> list[dict]:
    r = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _find(cases: list[dict], case_id: int) -> dict:
    return next(c for c in cases if c["id"] == case_id)


def test_untested_case_fields_are_none(client):
    """新建用例从未跑过：列表响应带 last_pass / last_run_at 且均为 None。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "未跑用例", {"records": [{"a": 1, "b": 2}], "count": 1})

    row = _find(_list_cases(client, token, flow_id), case_id)
    assert "last_pass" in row and row["last_pass"] is None
    assert "last_run_at" in row and row["last_run_at"] is None


def test_run_single_persists_result(client):
    """单个 run 通过：last_pass=True 落库，last_run_at 非空 ISO。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "基准", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is True

    row = _find(_list_cases(client, token, flow_id), case_id)
    assert row["last_pass"] is True
    assert row["last_run_at"]  # 非空
    from datetime import datetime

    assert datetime.fromisoformat(row["last_run_at"]).year >= 2024


def test_run_all_mixed_persists_pass_and_fail(client):
    """run-all 通过/失败混合：通过用例写 True，失败用例也写 False，时间均落库。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    good_id = _create_case(client, token, flow_id, "应通过", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2})
    bad_id = _create_case(client, token, flow_id, "应失败", {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3})

    # 跑之前两个都是从未跑过
    rows = {c["id"]: c for c in _list_cases(client, token, flow_id)}
    assert rows[good_id]["last_pass"] is None and rows[bad_id]["last_pass"] is None

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["passed"] == 1 and body["failed"] == 1, body

    rows = {c["id"]: c for c in _list_cases(client, token, flow_id)}
    assert rows[good_id]["last_pass"] is True
    assert rows[bad_id]["last_pass"] is False
    assert rows[good_id]["last_run_at"] and rows[bad_id]["last_run_at"]


def test_run_single_error_path_persists_false(client):
    """单跑异常路径（DSL 报错）：也写 last_pass=False 与时间。"""
    token = _login(client)
    flow_id = _make_flow(client, token)
    case_id = _create_case(client, token, flow_id, "会报错", {"records": [{"a": 1}], "count": 1})

    # 改成必失败的 DSL：SQL 引用不存在的数据源
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(f"/api/flows/{flow_id}", json={"name": "W3 回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 200

    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is False
    assert r.json()["error"]

    row = _find(_list_cases(client, token, flow_id), case_id)
    assert row["last_pass"] is False
    assert row["last_run_at"]


def test_existing_db_migrates_result_columns(tmp_path, monkeypatch):
    """存量库（flow_testcases 无结果列）init_db 后自动补列，旧数据 NULL 可见，不 500。"""
    import sqlite3

    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
            nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
            created_at DATETIME
        );
        CREATE TABLE flows (
            id INTEGER PRIMARY KEY, name VARCHAR(128), description TEXT, dsl JSON,
            current_version VARCHAR(16), archived BOOLEAN, starred BOOLEAN,
            deleted_at DATETIME, owner_id INTEGER, created_at DATETIME, updated_at DATETIME
        );
        -- 旧版 flow_testcases：无 last_pass / last_run_at 列
        CREATE TABLE flow_testcases (
            id INTEGER PRIMARY KEY, flow_id INTEGER, name VARCHAR(128), params JSON,
            expected JSON, owner_id INTEGER, created_at DATETIME, updated_at DATETIME
        );
        INSERT INTO flows (id, name, description, dsl, current_version, archived, starred, deleted_at, owner_id, created_at, updated_at)
        VALUES (1, '存量流程', '', '{"nodes":[{"id":"n1","type":"constant","label":"常量","config":{"fields":["a"],"rows":[{"a":1}]}},{"id":"n2","type":"output","label":"输出","config":{"fields":[]}}],"edges":[{"id":"e1","source":"n1","target":"n2"}]}', '', 0, 0, NULL, NULL, '2026-01-01 00:00:00', '2026-01-01 00:00:00');
        INSERT INTO flow_testcases (id, flow_id, name, params, expected, owner_id, created_at, updated_at)
        VALUES (1, 1, '存量用例', '{}', NULL, NULL, '2026-01-01 00:00:00', '2026-01-01 00:00:00');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    client = TestClient(app)
    token = _login(client)

    # 存量用例可见：结果字段为 NULL（从未跑过），不 500
    r = client.get("/api/flows/1/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["name"] == "存量用例"
    assert rows[0]["last_pass"] is None
    assert rows[0]["last_run_at"] is None

    # 迁移后的库可以正常跑用例并落库
    r = client.post("/api/testcases/1/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pass"] is True

    rows = client.get("/api/flows/1/testcases", headers=_auth(token)).json()
    assert rows[0]["last_pass"] is True
    assert rows[0]["last_run_at"]
