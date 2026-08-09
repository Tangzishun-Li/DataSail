"""W1 引擎护栏：SQL 执行超时 + 行数上限截断。

覆盖：超时触发（SQLite 方言兜底路径）、行数截断、0 值不限、
默认值无感知、恰好 N 行不误截断、validator 早拦截负值、
连接超时方言参数、保存 422 早拦截、试运行/开放端口截断透出。
"""
from __future__ import annotations

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event

from app.datasource import DEFAULT_CONNECT_TIMEOUT, build_engine_from_record
from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import OutputConfig, SqlSourceConfig
from app.engine.nodes import execute_output, execute_sql_source
from app.engine.validator import DslValidationError, validate
from app.models import DataSource


def _engine(db_path):
    return create_engine(f"sqlite:///{db_path}")


def _slow_engine(db_path, sleep_ms: int = 600):
    """挂一个 sleep_ms 自定义函数，模拟慢查询（SQLite 方言兜底路径）。"""
    engine = create_engine(f"sqlite:///{db_path}")

    @event.listens_for(engine, "connect")
    def _add_sleep(dbapi_conn, record):
        dbapi_conn.create_function("sleep_ms", 1, lambda ms: time.sleep(ms / 1000))

    return engine


# ---------- 执行超时 ----------

def test_sql_timeout_trigger_sqlite_fallback(external_db):
    """SQLite 无 statement_timeout：Python 侧并发超时兜底，抛「SQL 执行超时（Ns）」。"""
    engine = _slow_engine(external_db)
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT sleep_ms(600), user_id FROM orders LIMIT 3",
        timeout=0.1,
        max_rows=0,  # 本用例只测超时，不测截断
    )
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match=r"SQL 执行超时（0\.1s）"):
        execute_sql_source(cfg, {}, lambda ds_id: engine)
    # 主线程没有被后台挂起的查询拖住（0.1s 超时 + 余量，远小于查询自身 1.8s）
    assert time.monotonic() - t0 < 0.5


def test_sql_timeout_fast_query_passes(external_db):
    """快查询在超时时间内正常返回，不误伤。"""
    engine = _engine(external_db)
    cfg = SqlSourceConfig(datasource_id=1, sql="SELECT COUNT(*) AS c FROM orders", timeout=5)
    df = execute_sql_source(cfg, {}, lambda ds_id: engine)
    assert df.records[0]["c"] == 5
    assert df.truncated is False


def test_sql_timeout_zero_means_unlimited(external_db):
    """timeout=0 = 不限：不走并发超时，慢查询也能跑完。"""
    engine = _slow_engine(external_db, sleep_ms=150)
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT sleep_ms(150), user_id FROM orders LIMIT 1",
        timeout=0,
        max_rows=0,
    )
    df = execute_sql_source(cfg, {}, lambda ds_id: engine)
    assert df.row_count == 1


# ---------- 行数上限截断 ----------

def test_sql_max_rows_truncates_with_marker(external_db):
    """超过 max_rows：截断 + 帧带 _truncated + warning，数据仍返回（成功语义不变）。"""
    engine = _engine(external_db)
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, amount FROM orders ORDER BY id",
        max_rows=2,
    )
    df = execute_sql_source(cfg, {}, lambda ds_id: engine)
    assert df.row_count == 2
    assert df.truncated is True
    assert df.warning == "结果超过 2 行已截断"
    # 输出节点：截断标记透传到开放端口/试运行面板响应
    out = execute_output(OutputConfig(fields=[]), df)
    assert out["_truncated"] is True
    assert out["warning"] == "结果超过 2 行已截断"
    assert out["count"] == 2


def test_sql_max_rows_exact_no_truncation(external_db):
    """恰好 max_rows 行不算截断（LIMIT N+1 探测「是否还有更多」）。"""
    engine = _engine(external_db)
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, amount FROM orders ORDER BY id",
        max_rows=5,  # orders 正好 5 行
    )
    df = execute_sql_source(cfg, {}, lambda ds_id: engine)
    assert df.row_count == 5
    assert df.truncated is False
    assert df.warning == ""


def test_sql_max_rows_zero_means_unlimited(external_db):
    """max_rows=0 = 不限：全量返回、无截断标记。"""
    engine = _engine(external_db)
    cfg = SqlSourceConfig(datasource_id=1, sql="SELECT user_id FROM orders", max_rows=0)
    df = execute_sql_source(cfg, {}, lambda ds_id: engine)
    assert df.row_count == 5
    assert df.truncated is False


def test_sql_defaults_no_perception_change(external_db):
    """默认值 30s / 50000 行：不配置时现有流程无感知变化（数据照常全量返回）。"""
    cfg = SqlSourceConfig(datasource_id=1, sql="SELECT user_id FROM orders")
    assert cfg.timeout == 30.0
    assert cfg.max_rows == 50000
    engine = _engine(external_db)
    df = execute_sql_source(cfg, {}, lambda ds_id: engine)
    assert df.row_count == 5
    assert df.truncated is False
    assert df.warning == ""


def test_sql_max_rows_works_with_params(external_db):
    """LIMIT 包裹与绑定参数兼容：{{status}} 照常绑定。"""
    engine = _engine(external_db)
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, amount FROM orders WHERE status = '{{status}}' ORDER BY id",
        params={"status": "input.status"},
        max_rows=2,
    )
    df = execute_sql_source(cfg, {"status": "PAID"}, lambda ds_id: engine)
    assert df.row_count == 2
    assert df.truncated is True
    assert {r["user_id"] for r in df.records} == {1, 2}


# ---------- 端到端：截断标记传到输出节点 / 试运行面板 ----------

def test_engine_propagates_truncation_to_output(external_db):
    """sql_source 截断 → 输出节点结果带 _truncated，中间输出帧也带标记。"""
    engine = _engine(external_db)
    flow = Flow(
        id=1,
        name="截断流程",
        nodes=[
            Node(
                id="n1",
                type="sql_source",
                config={"datasource_id": 1, "sql": "SELECT user_id, amount FROM orders", "max_rows": 2},
            ),
            Node(id="n2", type="output", config={}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )
    result = Engine(connection_provider=lambda ds_id: engine).run(flow)
    assert result.error is None, result.error
    out = result.outputs["n2"]
    assert out["_truncated"] is True
    assert "已截断" in out["warning"]
    assert out["count"] == 2
    assert result.node_outputs["n1"].truncated is True


def test_engine_truncation_survives_downstream_transform(external_db):
    """截断标记沿数据流传递：transform 产生的新帧同样标注（数据不完整）。"""
    engine = _engine(external_db)
    flow = Flow(
        id=1,
        name="截断+转换",
        nodes=[
            Node(
                id="n1",
                type="sql_source",
                config={"datasource_id": 1, "sql": "SELECT user_id, amount FROM orders", "max_rows": 3},
            ),
            Node(
                id="n2",
                type="transform",
                config={"operation": "compute", "expressions": [{"as": "double", "expr": "amount * 2"}]},
            ),
            Node(id="n3", type="output", config={}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
        ],
    )
    result = Engine(connection_provider=lambda ds_id: engine).run(flow)
    assert result.error is None, result.error
    assert result.outputs["n3"]["_truncated"] is True
    assert result.node_outputs["n2"].truncated is True


# ---------- validator：timeout/max_rows 数字且 ≥0 ----------

def _flow_with_sql_config(**extra):
    cfg = {"datasource_id": 1, "sql": "SELECT 1", **extra}
    return Flow(
        id=1,
        name="v",
        nodes=[
            Node(id="n1", type="sql_source", config=cfg),
            Node(id="n2", type="output", config={}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )


def test_validator_rejects_negative_timeout():
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_sql_config(timeout=-1))


def test_validator_rejects_negative_max_rows():
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_sql_config(max_rows=-5))


def test_validator_accepts_zero_and_positive():
    flow = _flow_with_sql_config(timeout=0, max_rows=0)
    assert [n.id for n in validate(flow)] == ["n1", "n2"]


# ---------- 连接超时（方言参数） ----------

def _ds(db_type: str, **kw) -> DataSource:
    base = dict(name="库", db_type=db_type, host="127.0.0.1", database="db",
                username="u", password_encrypted=None, options={})
    base.update(kw)
    return DataSource(**base)


def test_engine_connect_timeout_mysql():
    engine = build_engine_from_record(_ds("mysql"))
    assert f"connect_timeout={DEFAULT_CONNECT_TIMEOUT}" in str(engine.url)


def test_engine_connect_timeout_postgresql():
    engine = build_engine_from_record(_ds("postgresql"))
    assert f"connect_timeout={DEFAULT_CONNECT_TIMEOUT}" in str(engine.url)


def test_engine_connect_timeout_sqlite_unaffected(tmp_path):
    engine = build_engine_from_record(
        _ds("sqlite", options={"path": str(tmp_path / "x.db")})
    )
    # 注意：tmp 目录名可能含 connect_timeout，这里只查「带 = 的 query 参数」
    assert "connect_timeout=" not in str(engine.url)


# ---------- API：保存 422 早拦截 + 试运行/开放端口截断透出 ----------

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


def _flow_dsl(**sql_cfg_extra) -> dict:
    """sql_source(orders) + output 的流程 DSL。"""
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查订单",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT user_id, amount FROM orders WHERE status = '{{status}}'",
                    "params": {"status": "input.status"},
                    **sql_cfg_extra,
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"fields": [{"field": "user_id", "as": "user_id"}, {"field": "amount", "as": "amount"}]},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def test_api_save_rejects_negative_timeout(client):
    token = _login(client)
    dsl = _flow_dsl(timeout=-1)
    r = client.post("/api/flows", json={"name": "x", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 422, r.text


def test_api_save_accepts_zero_values(client):
    token = _login(client)
    dsl = _flow_dsl(timeout=0, max_rows=0)
    r = client.post("/api/flows", json={"name": "x", "dsl": dsl}, headers=_auth(token))
    assert r.status_code in (200, 201), r.text


def test_debug_run_reports_truncation(client, external_db):
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    assert r.status_code in (200, 201), r.text
    dsl = _flow_dsl(max_rows=1)
    r = client.post("/api/flows", json={"name": "截断", "dsl": dsl}, headers=headers)
    assert r.status_code in (200, 201), r.text
    flow_id = r.json()["id"]

    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"status": "PAID"}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    n1 = body["node_outputs"]["n1"]
    assert n1["_truncated"] is True
    assert n1["warning"] == "结果超过 1 行已截断"
    assert len(n1["records"]) == 1
    # 截断不改变成功语义：节点状态 ok、无错误
    assert body["node_status"]["n1"] == "ok"
    assert not body["node_errors"]
    # 输出帧同样带标记（execute_output 透传）
    assert body["output"]["_truncated"] is True


def test_open_api_reports_truncation_warning(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    dsl = _flow_dsl(max_rows=1)
    r = client.post("/api/flows", json={"name": "截断", "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    r = client.get(
        f"/api/open/{flow_id}/v1?status=PAID",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["warnings"]["n1"] == "结果超过 1 行已截断"
    assert body["result"]["_truncated"] is True
    assert body["result"]["count"] == 1
