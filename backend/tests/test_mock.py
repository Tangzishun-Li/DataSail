"""W8 示例数据（mock）模式测试：生成行数/类型正确/确定性可复现/与真实模式互斥。"""
from __future__ import annotations

from datetime import date, timedelta

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import MockColumn, SqlSourceConfig
from app.engine.nodes import execute_sql_source, execute_sql_source_mock, parse_select_columns
from app.engine.validator import DslValidationError, validate


def _mock_cfg(**overrides) -> SqlSourceConfig:
    base: dict[str, Any] = dict(
        datasource_id=1,
        sql="SELECT id, name FROM users",
        mock_rows=5,
        mock_columns=[
            MockColumn(name="id", type="number"),
            MockColumn(name="name", type="string"),
            MockColumn(name="created_at", type="date"),
            MockColumn(name="active", type="bool"),
        ],
    )
    base.update(overrides)
    return SqlSourceConfig(**base)


def _exploding_provider(datasource_id: int):
    raise AssertionError(f"mock 模式不应连接数据库（datasource_id={datasource_id}）")


# ---------- 行数与类型 ----------

def test_mock_generates_n_rows_without_db():
    cfg = _mock_cfg(mock_rows=7)
    df = execute_sql_source(cfg, {}, _exploding_provider, flow_id=1, node_id="sql1")
    assert df.row_count == 7
    assert {c.name for c in df.schema} == {"id", "name", "created_at", "active"}


def test_mock_types_correct():
    df = execute_sql_source_mock(_mock_cfg(), flow_id=1, node_id="sql1")
    today = date.today()
    for i, rec in enumerate(df.records):
        assert isinstance(rec["id"], int) and 1 <= rec["id"] <= 9999, f"number 类型/范围: {rec['id']!r}"
        assert rec["name"] == f"name_{i}", f"字符串应为「字段名_序号」: {rec['name']!r}"
        d = date.fromisoformat(rec["created_at"])
        assert today - timedelta(days=90) <= d <= today, f"日期应近 90 天: {rec['created_at']!r}"
        assert isinstance(rec["active"], bool)


# ---------- 确定性 ----------

def test_mock_deterministic_same_seed():
    a = execute_sql_source_mock(_mock_cfg(), flow_id=1, node_id="sql1")
    b = execute_sql_source_mock(_mock_cfg(), flow_id=1, node_id="sql1")
    assert a.records == b.records


def test_mock_different_seed_differs():
    a = execute_sql_source_mock(_mock_cfg(), flow_id=1, node_id="sql1")
    b = execute_sql_source_mock(_mock_cfg(), flow_id=1, node_id="sql2")
    assert a.records != b.records, "换节点种子应不同 → 数据不同"


def test_mock_deterministic_flow_id_none():
    """种子拼接对 None flow_id 也稳定（引擎直跑无库流程时 flow.id 可能为 None）。"""
    a = execute_sql_source_mock(_mock_cfg(), flow_id=None, node_id="sql1")
    b = execute_sql_source_mock(_mock_cfg(), flow_id=None, node_id="sql1")
    assert a.records == b.records


# ---------- 字段字典缺省：从 SQL SELECT 列表解析 ----------

def test_mock_columns_default_from_sql():
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, o.amount AS total, status FROM orders o WHERE status = 'PAID'",
        mock_rows=3,
    )
    df = execute_sql_source(cfg, {}, _exploding_provider, flow_id=1, node_id="sql1")
    assert df.row_count == 3
    names = [c.name for c in df.schema]
    assert names == ["user_id", "total", "status"], names
    # 未声明类型 → 全部 string（「字段名_序号」）
    assert all(isinstance(r["user_id"], str) and r["user_id"].startswith("user_id_") for r in df.records)


def test_parse_select_columns_helpers():
    assert parse_select_columns("SELECT id, name FROM t") == ["id", "name"]
    assert parse_select_columns("SELECT t.id AS uid, t.name FROM t") == ["uid", "name"]
    assert parse_select_columns("SELECT COUNT(*) AS cnt FROM t") == ["cnt"]
    assert parse_select_columns("SELECT * FROM t") == []
    assert parse_select_columns("") == []
    assert parse_select_columns("UPDATE t SET a=1") == []


def test_mock_empty_sql_falls_back_to_col():
    cfg = SqlSourceConfig(datasource_id=1, sql="", mock_rows=2)
    df = execute_sql_source(cfg, {}, _exploding_provider, flow_id=1, node_id="sql1")
    assert df.row_count == 2
    assert [c.name for c in df.schema] == ["col"]


# ---------- 与真实模式互斥 ----------

def test_mock_off_connects_real_db(engine, external_db):
    """mock_rows=0（默认）时行为不变：仍走 provider 连真实库。"""
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, amount FROM orders WHERE status = 'PAID'",
        mock_rows=0,
    )
    df = execute_sql_source(cfg, {}, engine.connection_provider, flow_id=1, node_id="sql1")
    assert df.row_count == 4
    assert {r["user_id"] for r in df.records} == {1, 2, 3}


def test_mock_ignores_broken_sql_and_params():
    """mock 模式不执行 SQL：语法/参数缺失都不影响（无库演示场景）。"""
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELEC nonsense {{missing_param}}",
        mock_rows=2,
        params={"missing_param": "input.x"},
    )
    df = execute_sql_source(cfg, {}, _exploding_provider, flow_id=1, node_id="sql1")
    assert df.row_count == 2


# ---------- 引擎级：node_mocked 标记 + 全流程无库跑通 ----------

def _sql_node(node_id: str = "sql1", **cfg_overrides) -> Node:
    cfg = dict(
        datasource_id=1,
        sql="SELECT id, amount FROM orders",
        mock_rows=5,
        mock_columns=[{"name": "id", "type": "number"}, {"name": "amount", "type": "number"}],
    )
    cfg.update(cfg_overrides)
    return Node(id=node_id, type="sql_source", config=cfg)


def test_engine_run_mock_flow_without_provider():
    """无 provider 也能跑通含 SQL 节点的流程（验收：无库环境可跑通）。"""
    engine = Engine(_exploding_provider)  # 真实模式一碰就炸 → mock 必须全程不连库
    flow = Flow(
        id=42,
        name="mock-flow",
        nodes=[
            Node(id="start1", type="start", config={"params": []}),
            _sql_node("sql1"),
            Node(id="out1", type="output", config={}),
        ],
        edges=[
            Edge(id="e1", source="start1", target="sql1"),
            Edge(id="e2", source="sql1", target="out1"),
        ],
    )
    result = engine.run(flow, {})
    assert result.error is None, result.error
    assert result.node_mocked.get("sql1") is True
    assert result.node_outputs["sql1"].row_count == 5
    assert result.node_outputs["out1"].row_count == 5


def test_engine_mock_flag_absent_when_off(engine, external_db):
    flow = Flow(
        id=1,
        name="real-flow",
        nodes=[_sql_node("sql1", mock_rows=0)],
        edges=[],
    )
    result = engine.run(flow, {})
    assert result.error is None, result.error
    assert result.node_mocked == {}


def test_engine_mock_reproducible_across_runs():
    engine = Engine(_exploding_provider)
    flow = Flow(id=7, name="mock-flow", nodes=[_sql_node("sql1")], edges=[])
    r1 = engine.run(flow, {})
    r2 = engine.run(flow, {})
    assert r1.node_outputs["sql1"].records == r2.node_outputs["sql1"].records


# ---------- validator：mock 配置早拦截 ----------

def _validate_flow_with_sql_cfg(cfg: dict):
    flow = Flow(
        id=1,
        name="v",
        nodes=[Node(id="sql1", type="sql_source", config=cfg)],
        edges=[],
    )
    return validate(flow)


def test_validator_accepts_mock_config():
    order = _validate_flow_with_sql_cfg(
        {
            "sql": "SELECT 1",
            "mock_rows": 10,
            "mock_columns": [
                {"name": "a", "type": "number"},
                {"name": "b", "type": "date"},
            ],
        }
    )
    assert [n.id for n in order] == ["sql1"]


def test_validator_rejects_bad_mock_type():
    with pytest.raises(DslValidationError, match="类型非法"):
        _validate_flow_with_sql_cfg(
            {"sql": "SELECT 1", "mock_rows": 3, "mock_columns": [{"name": "a", "type": "float"}]}
        )


def test_validator_rejects_missing_name():
    with pytest.raises(DslValidationError, match="缺少字段名"):
        _validate_flow_with_sql_cfg({"sql": "SELECT 1", "mock_columns": [{"type": "string"}]})


def test_validator_rejects_negative_rows():
    with pytest.raises(DslValidationError, match="mock_rows"):
        _validate_flow_with_sql_cfg({"sql": "SELECT 1", "mock_rows": -1})


def test_validator_rejects_non_int_rows():
    with pytest.raises(DslValidationError, match="mock_rows"):
        _validate_flow_with_sql_cfg({"sql": "SELECT 1", "mock_rows": "many"})


def test_validator_accepts_default_string_type():
    """mock_columns 缺省 type 视为 string（旧配置/手写 DSL 兼容）。"""
    _validate_flow_with_sql_cfg({"sql": "SELECT 1", "mock_columns": [{"name": "a"}]})


# ---------- API 级：保存/发布/开放端口 与 mock 模式联动（sqlguard 跳过） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时元数据库 + 测试客户端（与 test_api.py 同款，避免跨模块 fixture 依赖）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _api_login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _mock_api_flow_dsl(sql: str = "", mock_rows: int = 5) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {
                "datasource_id": None,
                "sql": sql,
                "mock_rows": mock_rows,
                "mock_columns": [{"name": "id", "type": "number"}],
            }},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def test_api_save_with_mock_empty_sql_ok(client):
    """mock 模式 SQL 不参与执行：空 SQL / 非 SELECT 都能保存（sqlguard 跳过）。"""
    token = _api_login(client)
    headers = _auth(token)
    for sql in ("", "UPDATE users SET x=1"):
        r = client.post("/api/flows", json={"name": "mock-flow", "description": "", "dsl": _mock_api_flow_dsl(sql)}, headers=headers)
        assert r.status_code == 201, f"sql={sql!r}: {r.text}"
        fid = r.json()["id"]
        # 试运行（无数据源也能跑）
        rr = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=headers)
        assert rr.status_code == 200, rr.text
        assert rr.json()["node_outputs"]["n2"]["mocked"] is True
        assert len(rr.json()["node_outputs"]["n2"]["records"]) == 5
        # 发布 + 开放端口调用（无库跑通全链路）
        pr = client.post(f"/api/flows/{fid}/publish", headers=headers)
        assert pr.status_code == 200, pr.text
        version = pr.json()["version"]
        kk = client.post("/api/apikeys", json={"name": "k", "flow_id": fid, "rate_limit_per_minute": 60}, headers=headers)
        assert kk.status_code == 201, kk.text
        raw_key = kk.json()["key"]
        or_ = client.post(f"/api/open/{fid}/{version}", json={}, headers={"Authorization": f"Bearer {raw_key}"})
        assert or_.status_code == 200, or_.text
        result = or_.json()["result"]
        assert result["count"] == 5
        assert len(result["records"]) == 5
        client.delete(f"/api/flows/{fid}", headers=headers)


def test_api_save_without_mock_still_requires_readonly_sql(client):
    """开关默认关闭：mock_rows=0 时空 SQL 保存仍被 sqlguard 拦截（不影响真实运行约束）。"""
    token = _api_login(client)
    dsl = _mock_api_flow_dsl(sql="", mock_rows=0)
    r = client.post("/api/flows", json={"name": "real-flow", "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 422
    assert "只允许 SELECT" in r.json()["detail"] or "SQL" in r.json()["detail"]
