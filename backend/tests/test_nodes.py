"""执行引擎单测：每个节点类型 + 完整流程 + 分支路由 + 参数注入。"""
from __future__ import annotations

from app.engine import Engine, Flow, Node, Edge
from app.engine.dsl import DataFrame
from app.engine.nodes import (
    execute_branch, execute_output, execute_sql_source, execute_transform, safe_eval,
)
from app.engine.dsl import (
    Aggregation, BranchConfig, ComputeExpr, FilterRule, MapField, OutputConfig,
    OutputField, SqlSourceConfig, TransformConfig,
)
from app.engine.validator import DslValidationError, topological_order


def _flow(name, nodes, edges) -> Flow:
    return Flow(id=1, name=name, nodes=nodes, edges=edges)


# ---------- sql_source ----------

def test_sql_source_with_params(engine, external_db):
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, amount FROM orders WHERE status = '{{status}}' AND amount > {{min_amount}}",
        params={"status": "input.status", "min_amount": "input.min_amount"},
    )
    df = execute_sql_source(cfg, {"status": "PAID", "min_amount": 100}, engine.connection_provider)
    assert df.row_count == 4
    assert {r["user_id"] for r in df.records} == {1, 2, 3}
    assert all(r["amount"] > 100 for r in df.records)


def test_sql_source_injection_attempt_safe(engine, external_db):
    """参数值带 SQL 也只会被当作绑定值，不会注入。"""
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT user_id, amount FROM orders WHERE status = '{{status}}'",
        params={"status": "input.status"},
    )
    df = execute_sql_source(
        cfg,
        {"status": "PAID' OR '1'='1"},
        engine.connection_provider,
    )
    assert df.row_count == 0  # 没有命中，而不是全表


def test_sql_source_missing_param(engine):
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="SELECT 1 WHERE 1 = {{x}}",
        params={"x": "input.x"},
    )
    try:
        execute_sql_source(cfg, {}, engine.connection_provider)
        assert False, "应当抛 KeyError"
    except KeyError:
        pass


def test_sql_source_rejects_write(engine):
    cfg = SqlSourceConfig(
        datasource_id=1,
        sql="DELETE FROM orders",
        params={},
    )
    from app.engine.sqlguard import SqlGuardError
    try:
        execute_sql_source(cfg, {}, engine.connection_provider)
        assert False, "应当拦截写 SQL"
    except SqlGuardError:
        pass


# ---------- transform ----------

def test_transform_map(engine):
    df = DataFrame.from_records([{"a": 1, "b": "x"}, {"a": 2, "b": "y"}])
    cfg = TransformConfig(
        operation="map",
        fields=[MapField(field="a", as_="id"), MapField(field="b", as_="name")],
    )
    out = execute_transform(cfg, df)
    assert out.records == [{"id": 1, "name": "x"}, {"id": 2, "name": "y"}]


def test_transform_map_with_cast():
    df = DataFrame.from_records([{"a": "12"}])
    cfg = TransformConfig(operation="map", fields=[MapField(field="a", as_="n", cast="int")])
    out = execute_transform(cfg, df)
    assert out.records == [{"n": 12}]


def test_transform_filter_expr():
    df = DataFrame.from_records([{"v": 1}, {"v": 50}, {"v": 999}])
    cfg = TransformConfig(operation="filter", rules=[FilterRule(expr="v >= 50")])
    out = execute_transform(cfg, df)
    assert [r["v"] for r in out.records] == [50, 999]


def test_transform_filter_structured():
    df = DataFrame.from_records([{"v": 1}, {"v": 50}, {"v": 999}])
    cfg = TransformConfig(
        operation="filter",
        rules=[FilterRule(field="v", op="gt", value=10), FilterRule(field="v", op="lt", value=100)],
    )
    out = execute_transform(cfg, df)
    assert [r["v"] for r in out.records] == [50]


def test_transform_aggregate():
    df = DataFrame.from_records(
        [
            {"user_id": 1, "amount": 100, "status": "PAID"},
            {"user_id": 1, "amount": 50, "status": "REFUNDED"},
            {"user_id": 2, "amount": 300, "status": "PAID"},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["user_id"],
        aggregations=[
            Aggregation(field="amount", func="sum", as_="total"),
            Aggregation(field="status", func="count_distinct", as_="statuses"),
            Aggregation(field="amount", func="avg", as_="avg_amt"),
            Aggregation(field="user_id", func="count", as_="cnt"),
        ],
    )
    out = execute_transform(cfg, df)
    by_user = {r["user_id"]: r for r in out.records}
    assert by_user[1]["total"] == 150
    assert by_user[1]["statuses"] == 2
    assert by_user[1]["avg_amt"] == 75.0
    assert by_user[1]["cnt"] == 2
    assert by_user[2]["total"] == 300


def test_transform_dedup():
    df = DataFrame.from_records([{"a": 1, "b": "x"}, {"a": 1, "b": "x"}, {"a": 2, "b": "y"}])
    cfg = TransformConfig(operation="dedup", dedup_on=["a"])
    out = execute_transform(cfg, df)
    assert out.row_count == 2


def test_transform_compute():
    df = DataFrame.from_records([{"price": 100, "qty": 3}, {"price": 50, "qty": 2}])
    cfg = TransformConfig(
        operation="compute",
        expressions=[ComputeExpr(as_="total", expr="price * qty")],
    )
    out = execute_transform(cfg, df)
    assert [r["total"] for r in out.records] == [300, 100]


def test_safe_eval_rejects_dangerous():
    for bad in ["__import__('os').system('id')", "open('/etc/passwd')", "a.__class__", "globals()"]:
        try:
            safe_eval(bad, {"a": 1})
            assert False, f"应当拒绝: {bad}"
        except Exception:
            pass


# ---------- branch ----------

def test_branch_routing():
    df = DataFrame.from_records([{"v": 1}, {"v": 50}, {"v": 999}])
    cfg = BranchConfig(condition="v >= 50")
    t, f = execute_branch(cfg, df)
    assert [r["v"] for r in t.records] == [50, 999]
    assert [r["v"] for r in f.records] == [1]


# ---------- output ----------

def test_output_prune_and_rename():
    df = DataFrame.from_records([{"a": 1, "b": 2, "c": 3}])
    cfg = OutputConfig(fields=[OutputField(field="a", as_="id"), OutputField(field="c", as_="value")])
    out = execute_output(cfg, df)
    assert out == {"records": [{"id": 1, "value": 3}], "count": 1}


def test_output_all_fields():
    df = DataFrame.from_records([{"a": 1}])
    out = execute_output(OutputConfig(), df)
    assert out == {"records": [{"a": 1}], "count": 1}


# ---------- 完整流程 ----------

def test_full_flow_query_filter_output(engine):
    """查询 → 过滤 → 输出。"""
    flow = _flow(
        "q",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id, amount FROM orders",
                "params": {},
            }),
            Node(id="n2", type="transform", config={
                "operation": "filter", "rules": [{"expr": "amount > 100"}],
            }),
            Node(id="n3", type="output", config={
                "fields": [{"field": "user_id", "as": "userId"}, {"field": "amount", "as": "amount"}],
            }),
        ],
        [
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
        ],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.output["count"] == 4
    assert result.output["records"][0] == {"userId": 1, "amount": 199.0}


def test_full_flow_aggregate_and_branch(engine):
    """查询 → 聚合 → 分支 → 两条路 → 合并输出。"""
    flow = _flow(
        "agg-branch",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id, amount FROM orders WHERE status = 'PAID'",
                "params": {},
            }),
            Node(id="n2", type="transform", config={
                "operation": "aggregate",
                "group_by": ["user_id"],
                "aggregations": [{"field": "amount", "func": "sum", "as": "total"}],
            }),
            Node(id="n3", type="branch", config={"condition": "total >= 500"}),
            Node(id="n4", type="transform", config={
                "operation": "compute", "expressions": [{"as": "tier", "expr": "'VIP'"}],
            }),
            Node(id="n5", type="transform", config={
                "operation": "compute", "expressions": [{"as": "tier", "expr": "'NORMAL'"}],
            }),
            Node(id="n6", type="output", config={
                "fields": [
                    {"field": "user_id", "as": "userId"},
                    {"field": "total", "as": "total"},
                    {"field": "tier", "as": "tier"},
                ],
            }),
        ],
        [
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
            Edge(id="e3", source="n3", target="n4", condition=True),
            Edge(id="e4", source="n3", target="n5", condition=False),
            Edge(id="e5", source="n4", target="n6"),
            Edge(id="e6", source="n5", target="n6"),
        ],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    tiers = {r["userId"]: r["tier"] for r in result.output["records"]}
    assert tiers[2] == "VIP"   # 999
    assert tiers[3] == "NORMAL"  # 420.5 < 500
    assert tiers[1] == "NORMAL"  # 199


def test_cycle_detection():
    flow = _flow(
        "cycle",
        [
            Node(id="a", type="transform", config={"operation": "compute", "expressions": []}),
            Node(id="b", type="transform", config={"operation": "compute", "expressions": []}),
        ],
        [
            Edge(id="e1", source="a", target="b"),
            Edge(id="e2", source="b", target="a"),
        ],
    )
    try:
        topological_order(flow)
        assert False, "应当检测到环"
    except DslValidationError:
        pass


def test_missing_edge_target():
    flow = _flow(
        "bad",
        [Node(id="a", type="transform", config={"operation": "compute", "expressions": []})],
        [Edge(id="e1", source="a", target="nope")],
    )
    try:
        topological_order(flow)
        assert False, "应当报错"
    except DslValidationError:
        pass


def test_engine_error_captured_not_raised(engine):
    flow = _flow(
        "err",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 99,  # 不存在的库
                "sql": "SELECT * FROM missing",
                "params": {},
            }),
        ],
        [],
    )
    result = engine.run(flow)
    assert result.error is not None
    assert result.output is None
