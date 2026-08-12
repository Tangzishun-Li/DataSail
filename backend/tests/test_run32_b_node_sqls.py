"""Run32-B 节点「最终 SQL 回显」：参数渲染后的实际执行 SQL 落库 + 详情返回。

覆盖：
- 引擎级：sql_source（含 {{param}}）执行后 RunResult.node_sqls 含替换后值，
  非 SQL 节点（transform 等）不产生条目，mock 模式不产生条目；
- 缓存命中路径：node_sqls 仍记录（回显不依赖「本次是否真执行」）；
- API 级：试运行（debug）→ 详情接口返回 node_sqls 且含替换后值；
  开放端口全量运行 → node_sqls 摘要落库；
- 老数据兼容：无引擎结果（rate_limited）node_sqls 保持 None，详情不报错；
- 权限：他人流程的运行详情 404（node_sqls 不泄露）；
- render_sql_final 字面量渲染（引号转义 / NULL / 数值）。
"""
from __future__ import annotations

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


def _sql_flow_dsl(**sql_cfg_extra) -> dict:
    """sql_source(orders, {{status}}) + transform + output 的流程。

    transform 是「无 SQL 节点」对照组：不应产生 node_sqls 条目。
    """
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查订单",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT user_id, amount FROM orders WHERE status = '{{status}}' AND amount > {{min_amount}}",
                    "params": {"status": "input.status", "min_amount": "input.min_amount"},
                    **sql_cfg_extra,
                },
            },
            {
                "id": "n2",
                "type": "transform",
                "label": "过滤",
                "config": {"operation": "filter", "rules": [{"expr": "amount >= 0"}]},
            },
            {
                "id": "n3",
                "type": "output",
                "label": "输出",
                "config": {"fields": [{"field": "user_id", "as": "user_id"}, {"field": "amount", "as": "amount"}]},
            },
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _make_flow(client, token: str, name: str, dsl: dict) -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _run_detail(client, token: str, run_id: int) -> dict:
    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _make_datasource(client, token: str, external_db) -> int:
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


# ============ 引擎级 ============

def test_engine_records_node_sqls(external_db):
    """sql_source 执行后 RunResult.node_sqls 含替换后值；transform 无条目。"""
    from sqlalchemy import create_engine

    from app.engine import Edge, Engine, Flow, Node

    engine = create_engine(f"sqlite:///{external_db}")
    flow = Flow(
        id=1,
        name="sql-flow",
        nodes=[
            Node(
                id="n1",
                type="sql_source",
                config={
                    "datasource_id": 1,
                    "sql": "SELECT user_id, amount FROM orders WHERE status = '{{status}}' AND amount > {{min_amount}}",
                    "params": {"status": "input.status", "min_amount": "input.min_amount"},
                },
            ),
            Node(
                id="n2",
                type="transform",
                config={"operation": "filter", "rules": [{"expr": "amount >= 0"}]},
            ),
            Node(id="n3", type="output", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2"), Edge(id="e2", source="n2", target="n3")],
    )
    result = Engine(lambda ds_id: engine).run(flow, {"status": "PAID", "min_amount": 100})
    assert result.error is None
    assert result.node_sqls["n1"] == (
        "SELECT user_id, amount FROM orders WHERE status = 'PAID' AND amount > 100"
    )
    # 无 SQL 节点（transform / output）不产生 node_sqls 条目
    assert "n2" not in result.node_sqls
    assert "n3" not in result.node_sqls


def test_engine_node_sqls_mock_mode_no_entry(external_db):
    """mock 模式不执行 SQL → 不产生 node_sqls 条目。"""
    from sqlalchemy import create_engine

    from app.engine import Edge, Engine, Flow, Node

    engine = create_engine(f"sqlite:///{external_db}")
    flow = Flow(
        id=1,
        name="mock-flow",
        nodes=[
            Node(
                id="n1",
                type="sql_source",
                config={
                    "datasource_id": 1,
                    "sql": "SELECT user_id FROM orders WHERE status = '{{status}}'",
                    "params": {"status": "input.status"},
                    "mock_rows": 3,
                },
            ),
            Node(id="n2", type="output", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )
    result = Engine(lambda ds_id: engine).run(flow, {"status": "PAID"})
    assert result.error is None
    assert result.node_mocked.get("n1") is True
    assert "n1" not in result.node_sqls


def test_engine_node_sqls_cache_hit_still_records(external_db):
    """缓存命中路径同样记录 node_sqls（回显不依赖「本次是否真执行」）。"""
    from sqlalchemy import create_engine

    from app.engine import Edge, Engine, Flow, Node
    from app.engine.cache import ResultCache

    engine = create_engine(f"sqlite:///{external_db}")
    flow = Flow(
        id=1,
        name="cache-flow",
        nodes=[
            Node(
                id="n1",
                type="sql_source",
                config={
                    "datasource_id": 1,
                    "sql": "SELECT user_id, amount FROM orders WHERE status = '{{status}}'",
                    "params": {"status": "input.status"},
                    "cache_ttl": 60,
                },
            ),
            Node(id="n2", type="output", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )
    eng = Engine(lambda ds_id: engine, cache=ResultCache())
    r1 = eng.run(flow, {"status": "PAID"})
    assert r1.node_sqls["n1"] == "SELECT user_id, amount FROM orders WHERE status = 'PAID'"
    r2 = eng.run(flow, {"status": "PAID"})
    assert r2.node_cached["n1"] is True
    assert r2.node_sqls["n1"] == "SELECT user_id, amount FROM orders WHERE status = 'PAID'"


# ============ render_sql_final 字面量渲染 ============

def test_render_sql_final_literals():
    """字符串引号转义 / NULL / 数值 / 布尔 / 引号包裹模板。"""
    from app.engine.nodes.common import render_sql_final

    assert render_sql_final(
        "SELECT * FROM t WHERE name = {{n}}",
        {"n": "input.n"},
        {"n": "O'Brien"},
    ) == "SELECT * FROM t WHERE name = 'O''Brien'"
    assert render_sql_final(
        "SELECT * FROM t WHERE a > {{a}} AND b = {{b}}",
        {"a": "input.a", "b": "input.b"},
        {"a": 100, "b": None},
    ) == "SELECT * FROM t WHERE a > 100 AND b = NULL"
    # 模板自带引号（'{{status}}'）→ 值不重复加引号
    assert render_sql_final(
        "SELECT * FROM t WHERE status = '{{status}}'",
        {"status": "input.status"},
        {"status": "PAID"},
    ) == "SELECT * FROM t WHERE status = 'PAID'"
    # 缺参与 render_sql_template 同款报错
    with pytest.raises(KeyError, match="未提供"):
        render_sql_final("SELECT * FROM t WHERE x = {{missing}}", {}, {})


# ============ API 级：试运行 ============

def test_debug_run_detail_returns_node_sqls(client, external_db):
    """带 {{param}} 的流程试运行后，详情接口返回 node_sqls 且含替换后值。"""
    token = _login(client)
    headers = _auth(token)
    _make_datasource(client, token, external_db)
    flow_id = _make_flow(client, token, "SQL回显", _sql_flow_dsl())

    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"status": "PAID", "min_amount": 100}},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    runs = client.get("/api/runs?source=debug", headers=headers).json()["items"]
    assert runs, "试运行应写入运行历史"
    detail = _run_detail(client, token, runs[0]["id"])
    assert detail["node_sqls"] == {
        "n1": "SELECT user_id, amount FROM orders WHERE status = 'PAID' AND amount > 100"
    }
    # 无 SQL 节点不进 node_sqls（transform n2 / output n3）
    assert "n2" not in detail["node_sqls"]
    assert "n3" not in detail["node_sqls"]


def test_debug_run_node_sqls_null_without_params(client, external_db):
    """无参数替换时（模板无 {{}}），node_sqls 记录原样 SQL（不报错）。"""
    token = _login(client)
    headers = _auth(token)
    _make_datasource(client, token, external_db)
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查",
                "config": {"datasource_id": 1, "sql": "SELECT COUNT(*) AS c FROM orders", "params": {}},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    flow_id = _make_flow(client, token, "无参SQL", dsl)
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    runs = client.get("/api/runs?source=debug", headers=headers).json()["items"]
    detail = _run_detail(client, token, runs[0]["id"])
    assert detail["node_sqls"] == {"n1": "SELECT COUNT(*) AS c FROM orders"}


# ============ API 级：全量运行（open） ============

def test_open_run_persists_node_sqls(client, external_db):
    """开放端口全量运行同样落 node_sqls。"""
    token = _login(client)
    headers = _auth(token)
    _make_datasource(client, token, external_db)
    flow_id = _make_flow(client, token, "SQL回显-open", _sql_flow_dsl())
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).status_code == 200

    r = client.get(f"/api/open/{flow_id}/v1?status=PAID&min_amount=100", headers=headers)
    assert r.status_code == 200, r.text

    runs = client.get("/api/runs?source=open", headers=headers).json()["items"]
    assert len(runs) == 1
    detail = _run_detail(client, token, runs[0]["id"])
    assert detail["node_sqls"] == {
        "n1": "SELECT user_id, amount FROM orders WHERE status = 'PAID' AND amount > 100"
    }


# ============ 老数据兼容 ============

def test_rate_limited_run_node_sqls_stays_null(client):
    """限流拒绝没有引擎结果 → node_sqls 保持 None（老语义兼容，详情不报错）。"""
    token = _login(client)
    flow_id = _make_flow(client, token, "限流", {"nodes": [], "edges": []})

    from app import db as db_module
    from app.runner import record_run

    with db_module.SessionLocal() as db:
        run = record_run(
            db,
            flow_id=flow_id,
            version="v1",
            source="open",
            status="rate_limited",
            params_keys=[],
        )
        rid = run.id
    detail = _run_detail(client, token, rid)
    assert detail["node_sqls"] is None
    assert detail["node_outputs"] is None
    assert detail["has_detail"] is False


# ============ 权限 ============

def test_node_sqls_not_visible_to_other_user(client, external_db):
    """他人流程的运行详情 404——node_sqls（含参数真实值）不泄露给非 owner。"""
    token = _login(client)
    headers = _auth(token)
    _make_datasource(client, token, external_db)
    flow_id = _make_flow(client, token, "SQL回显-私有", _sql_flow_dsl())

    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"status": "PAID", "min_amount": 100}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    runs = client.get("/api/runs?source=debug", headers=headers).json()["items"]
    run_id = runs[0]["id"]

    # 建一个普通用户
    client.post(
        "/api/users",
        json={"username": "other", "password": "other123", "nickname": "其他"},
        headers=headers,
    )
    r2 = client.post("/api/auth/login", json={"username": "other", "password": "other123"})
    assert r2.status_code == 200, r2.text
    other_headers = _auth(r2.json()["access_token"])

    assert client.get(f"/api/runs/{run_id}", headers=other_headers).status_code == 404
