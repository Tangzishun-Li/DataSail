"""执行引擎单测：每个节点类型 + 完整流程 + 分支路由 + 参数注入。"""
from __future__ import annotations

from app.engine import Engine, Flow, Node, Edge
from app.engine.dsl import DataFrame
from app.engine.nodes import (
    execute_branch, execute_join, execute_output, execute_sql_source,
    execute_start, execute_transform, safe_eval,
)
from app.engine.dsl import (
    Aggregation, BranchConfig, ComputeExpr, FilterRule, JoinConfig, MapField,
    OutputConfig, OutputField, SqlSourceConfig, StartConfig, TransformConfig,
)
from app.engine.validator import DslValidationError, topological_order, validate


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


# ---------- start 节点 ----------

def test_start_fills_defaults_and_validates():
    cfg = StartConfig(params=[
        {"name": "status", "type": "string", "required": True},
        {"name": "min_amount", "type": "float", "default": 100.0},
        {"name": "page", "type": "integer", "default": 1},
    ])
    df = execute_start(cfg, {"status": "PAID"})
    assert df.records == [{"status": "PAID", "min_amount": 100.0, "page": 1}]


def test_start_coerces_types():
    cfg = StartConfig(params=[
        {"name": "page", "type": "integer", "required": True},
        {"name": "flag", "type": "boolean", "required": True},
        {"name": "amount", "type": "float", "required": True},
    ])
    df = execute_start(cfg, {"page": "3", "flag": "true", "amount": "9.5"})
    assert df.records == [{"page": 3, "flag": True, "amount": 9.5}]


def test_start_missing_required_raises():
    cfg = StartConfig(params=[{"name": "status", "type": "string", "required": True}])
    try:
        execute_start(cfg, {})
        assert False, "应当报缺少必填参数"
    except ValueError as exc:
        assert "status" in str(exc)


def test_start_passes_through_extra_params():
    cfg = StartConfig(params=[])
    df = execute_start(cfg, {"anything": 42})
    assert df.records == [{"anything": 42}]


# ---------- join 节点 ----------

def test_join_inner():
    left = DataFrame.from_records([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"}])
    right = DataFrame.from_records([{"pid": 1, "qty": 10}, {"pid": 3, "qty": 30}, {"pid": 9, "qty": 90}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="pid")
    out = execute_join(cfg, left, right)
    assert out.row_count == 2
    assert {r["id"] for r in out.records} == {1, 3}
    assert {r["qty"] for r in out.records} == {10, 30}


def test_join_left_keeps_unmatched():
    left = DataFrame.from_records([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    right = DataFrame.from_records([{"pid": 1, "qty": 10}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="left", left_key="id", right_key="pid")
    out = execute_join(cfg, left, right)
    assert out.row_count == 2
    by_id = {r["id"]: r for r in out.records}
    assert by_id[1]["qty"] == 10
    assert by_id[2]["qty"] is None


def test_join_key_collision_autoprefix():
    left = DataFrame.from_records([{"id": 1, "qty": 5}])
    right = DataFrame.from_records([{"id": 1, "qty": 10, "price": 9.9}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "qty": 5, "r_qty": 10, "price": 9.9}]


def test_join_right_prefix():
    left = DataFrame.from_records([{"id": 1, "name": "a"}])
    right = DataFrame.from_records([{"pid": 1, "name": "b"}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="pid", right_prefix="inv_")
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "name": "a", "inv_name": "b"}]


# ---------- sort / limit ----------

def test_transform_sort_multi_field():
    df = DataFrame.from_records([
        {"g": 2, "v": 1}, {"g": 1, "v": 9}, {"g": 1, "v": 3}, {"g": 2, "v": 0},
    ])
    cfg = TransformConfig(
        operation="sort",
        sort_by=[{"field": "g", "order": "asc"}, {"field": "v", "order": "desc"}],
    )
    out = execute_transform(cfg, df)
    assert [(r["g"], r["v"]) for r in out.records] == [(1, 9), (1, 3), (2, 1), (2, 0)]


def test_transform_sort_none_last():
    df = DataFrame.from_records([{"v": 5}, {"v": None}, {"v": 1}])
    cfg = TransformConfig(operation="sort", sort_by=[{"field": "v", "order": "desc"}])
    out = execute_transform(cfg, df)
    assert out.records == [{"v": 5}, {"v": 1}, {"v": None}]


def test_transform_limit():
    df = DataFrame.from_records([{"i": i} for i in range(10)])
    cfg = TransformConfig(operation="limit", limit=3, offset=2)
    out = execute_transform(cfg, df)
    assert [r["i"] for r in out.records] == [2, 3, 4]


# ---------- 新节点完整流程 ----------

def test_full_flow_start_sql_join_transform_output(engine):
    """开始节点 → 查询商品 → 查询入库 → join → 聚合 → 输出（进销存场景）。"""
    flow = _flow(
        "inventory",
        [
            Node(id="s", type="start", config={
                "params": [{"name": "min_stock", "type": "integer", "default": 0}],
            }),
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id AS pid, amount AS qty FROM orders WHERE status = 'PAID'",
                "params": {},
            }),
            Node(id="n2", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id AS pid, amount AS price FROM orders",
                "params": {},
            }),
            Node(id="n3", type="join", config={
                "left_node": "n1", "right_node": "n2",
                "join_type": "inner", "left_key": "pid", "right_key": "pid",
            }),
            Node(id="n4", type="transform", config={
                "operation": "compute",
                "expressions": [{"as": "stock_value", "expr": "qty * price"}],
            }),
            Node(id="n5", type="transform", config={
                "operation": "filter", "rules": [{"expr": "stock_value >= min_stock"}],
            }),
            Node(id="n6", type="output", config={
                "fields": [{"field": "pid", "as": "productId"}, {"field": "stock_value", "as": "stockValue"}],
            }),
        ],
        [
            Edge(id="e1", source="s", target="n1"),
            Edge(id="e2", source="s", target="n2"),
            Edge(id="e3", source="n1", target="n3"),
            Edge(id="e4", source="n2", target="n3"),
            Edge(id="e5", source="n3", target="n4"),
            Edge(id="e6", source="n4", target="n5"),
            Edge(id="e7", source="n5", target="n6"),
        ],
    )
    result = engine.run(flow, {})  # min_stock 不传，验证「开始」节点默认值 0 生效
    assert result.error is None, result.error
    # PAID 4 行 × 全表 5 行 按 user 连接：1(1×2) + 2(1×1) + 3(2×2) = 7
    assert result.output["count"] == 7
    by_pid = {}
    for r in result.output["records"]:
        by_pid.setdefault(r["productId"], []).append(r["stockValue"])
    assert 999.0 * 999.0 in by_pid[2]
    assert 199.0 * 199.0 in by_pid[1]


def test_join_unknown_ref_rejected():
    flow = _flow(
        "bad-join",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1, "sql": "SELECT 1 AS x", "params": {},
            }),
            Node(id="n2", type="join", config={
                "left_node": "n1", "right_node": "ghost", "join_type": "inner",
                "left_key": "x", "right_key": "x",
            }),
        ],
        [Edge(id="e1", source="n1", target="n2")],
    )
    from app.engine.validator import DslValidationError as DVE
    try:
        validate(flow)
        assert False, "应当拒绝不存在的右表引用"
    except DVE:
        pass


def test_sql_params_resolve_through_start_defaults(engine):
    """开始节点声明的默认值必须能进入 SQL 绑定参数（分页场景）。"""
    flow = _flow(
        "paged",
        [
            Node(id="s", type="start", config={
                "params": [
                    {"name": "page_size", "type": "integer", "default": 3},
                    {"name": "offset", "type": "integer", "default": 1},
                ],
            }),
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id FROM orders ORDER BY user_id LIMIT {{page_size}} OFFSET {{offset}}",
                "params": {},
            }),
            Node(id="n2", type="output", config={"fields": []}),
        ],
        [
            Edge(id="e1", source="s", target="n1"),
            Edge(id="e2", source="n1", target="n2"),
        ],
    )
    result = engine.run(flow, {})  # 不传参数，走默认值 3 / 1
    assert result.error is None, result.error
    assert result.output["count"] == 3
    # 全表 [1,1,2,3,3]，OFFSET 1 跳过首行后取 3 条 → [1,2,3]
    assert [r["user_id"] for r in result.output["records"]] == [1, 2, 3]


# ---------- union / constant / script ----------

def _df(records):
    return DataFrame.from_records(records)


def test_union_merges_rows_and_aligns_schema():
    from app.engine.dsl import UnionConfig
    from app.engine.nodes import execute_union
    a = _df([{"id": 1, "v": "a"}, {"id": 2, "v": "b"}])
    b = _df([{"id": 3, "v": "c"}])
    out = execute_union(UnionConfig(operation="union"), [a, b])
    assert out.row_count == 3
    assert {r["id"] for r in out.records} == {1, 2, 3}


def test_union_aligns_missing_columns_with_null():
    from app.engine.dsl import UnionConfig
    from app.engine.nodes import execute_union
    a = _df([{"id": 1, "v": "a"}])
    b = _df([{"id": 2, "w": "x"}])
    out = execute_union(UnionConfig(operation="union"), [a, b])
    assert out.row_count == 2
    assert out.records[1]["v"] is None and out.records[0]["w"] is None


def test_union_intersect_keeps_common_records():
    from app.engine.dsl import UnionConfig
    from app.engine.nodes import execute_union
    a = _df([{"id": 1, "v": "a"}, {"id": 2, "v": "b"}])
    b = _df([{"id": 2, "v": "b"}, {"id": 3, "v": "c"}])
    out = execute_union(UnionConfig(operation="intersect"), [a, b])
    assert out.row_count == 1 and out.records[0]["id"] == 2


def test_union_except_keeps_only_first_input_rows():
    from app.engine.dsl import UnionConfig
    from app.engine.nodes import execute_union
    a = _df([{"id": 1, "v": "a"}, {"id": 2, "v": "b"}])
    b = _df([{"id": 2, "v": "b"}])
    out = execute_union(UnionConfig(operation="except"), [a, b])
    assert out.row_count == 1 and out.records[0]["id"] == 1


def test_constant_inline_data():
    from app.engine.dsl import ConstantConfig
    from app.engine.nodes import execute_constant
    cfg = ConstantConfig(fields=["k", "v"], rows=[{"k": "a", "v": 1}, {"k": "b", "v": 2}])
    out = execute_constant(cfg)
    assert out.row_count == 2
    assert [c.name for c in out.schema] == ["k", "v"]


def test_script_sequential_expressions():
    from app.engine.dsl import ComputeExpr, ScriptConfig
    from app.engine.nodes import execute_script
    cfg = ScriptConfig(expressions=[
        ComputeExpr(as_="gross", expr="price * qty"),
        ComputeExpr(as_="tax", expr="gross * 0.06"),
    ])
    out = execute_script(cfg, _df([{"price": 10, "qty": 3}]))
    assert out.records[0]["gross"] == 30
    assert abs(out.records[0]["tax"] - 1.8) < 1e-9


def test_union_through_engine_two_inputs():
    from app.engine.dsl import UnionConfig
    from app.engine.engine import Engine
    from app.engine.nodes import execute_constant
    from app.engine.validator import topological_order
    f = _flow("union-flow", [
        Node(id="c1", type="constant", config={"fields": ["id"], "rows": [{"id": 1}]}),
        Node(id="c2", type="constant", config={"fields": ["id"], "rows": [{"id": 2}]}),
        Node(id="u", type="union", config={"operation": "union"}),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="c1", target="u"),
        Edge(id="e2", source="c2", target="u"),
        Edge(id="e3", source="u", target="o"),
    ])
    topological_order(f)
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(f)
    assert result.error is None
    assert result.output["count"] == 2


def test_transform_limit_expression_param():
    from app.engine.dsl import TransformConfig
    from app.engine.nodes import execute_transform
    cfg = TransformConfig(operation="limit", limit="input.top_n", offset=0)
    df = _df([{"id": i} for i in range(10)])
    out = execute_transform(cfg, df, {"top_n": 3})
    assert out.row_count == 3 and out.records[0]["id"] == 0 and out.records[-1]["id"] == 2


def test_transform_limit_missing_param_raises():
    from app.engine.dsl import TransformConfig
    from app.engine.nodes import execute_transform
    cfg = TransformConfig(operation="limit", limit="input.top_n", offset=0)
    df = _df([{"id": 1}])
    try:
        execute_transform(cfg, df, {})
        assert False, "应当抛 KeyError"
    except KeyError:
        pass


# ---------- chart 节点（B2：图表可视化） ----------

from app.engine.dsl import ChartConfig, ChartSeries
from app.engine.nodes import execute_chart


def _chart_df():
    return DataFrame.from_records(
        [
            {"region": "east", "amount": 100, "orders": 2},
            {"region": "east", "amount": 50, "orders": 3},
            {"region": "west", "amount": 300, "orders": 1},
            {"region": "north", "amount": 120.5, "orders": 5},
            {"region": "north", "amount": 300, "orders": 1},
        ]
    )


def test_chart_bar_sum_multi_series():
    """柱状图：按 x 分组 sum 聚合，多系列各出一列数值。"""
    cfg = ChartConfig(
        chart_type="bar",
        x_field="region",
        series=[
            ChartSeries(field="amount", as_="total_amount", label="总金额"),
            ChartSeries(field="orders", as_="order_count", label="订单数"),
        ],
        aggregate="sum",
    )
    out = execute_chart(cfg, _chart_df())
    assert out["chart"]["type"] == "bar"
    assert out["chart"]["x"] == "region"
    assert out["chart"]["x_values"] == ["east", "west", "north"]
    s0, s1 = out["chart"]["series"]
    assert s0["label"] == "总金额" and s0["values"] == [150, 300, 420.5]
    assert s1["label"] == "订单数" and s1["values"] == [5, 1, 6]
    # records = 聚合后的数据帧
    assert out["records"][0] == {"region": "east", "total_amount": 150, "order_count": 5}
    assert [c["name"] for c in out["schema"]] == ["region", "total_amount", "order_count"]


def test_chart_aggregate_functions():
    """聚合方式：avg/count/min/max。"""
    df = DataFrame.from_records(
        [{"g": "a", "v": 10}, {"g": "a", "v": 20}, {"g": "a", "v": None}, {"g": "b", "v": 5}]
    )
    for func, expect in [
        ("avg", {"a": 15.0, "b": 5.0}),
        ("count", {"a": 2, "b": 1}),   # count 只数非空
        ("min", {"a": 10, "b": 5}),
        ("max", {"a": 20, "b": 5}),
        ("sum", {"a": 30, "b": 5}),
    ]:
        out = execute_chart(
            ChartConfig(chart_type="line", x_field="g", series=[ChartSeries(field="v")], aggregate=func),
            df,
        )
        values = out["chart"]["series"][0]["values"]
        assert dict(zip(out["chart"]["x_values"], values)) == expect, func


def test_chart_string_numbers_coerced():
    """字符串数字（如 CSV 导入）也能参与数值聚合。"""
    df = DataFrame.from_records([{"g": "a", "v": "1,200"}, {"g": "a", "v": "300"}, {"g": "b", "v": "x"}])
    out = execute_chart(
        ChartConfig(chart_type="bar", x_field="g", series=[ChartSeries(field="v")], aggregate="sum"),
        df,
    )
    assert out["chart"]["series"][0]["values"] == [1500, None]


def test_chart_pie_uses_first_series():
    """饼图：只取第一个系列。"""
    df = DataFrame.from_records([{"g": "a", "v": 1}, {"g": "b", "v": 2}, {"g": "a", "v": 3}])
    out = execute_chart(
        ChartConfig(
            chart_type="pie",
            x_field="g",
            series=[ChartSeries(field="v", label="占比"), ChartSeries(field="v", as_="v2")],
            aggregate="sum",
        ),
        df,
    )
    assert out["chart"]["type"] == "pie"
    assert out["chart"]["x_values"] == ["a", "b"]
    assert out["chart"]["series"][0]["values"] == [4, 2]
    assert len(out["chart"]["series"]) == 2  # 配置仍含多系列，前端只用第一个


def test_chart_empty_input():
    """空输入：不报错，返回空图。"""
    out = execute_chart(
        ChartConfig(chart_type="bar", x_field="g", series=[ChartSeries(field="v")]),
        DataFrame.empty(),
    )
    assert out["records"] == [] and out["chart"]["x_values"] == []
    assert out["chart"]["series"][0]["values"] == []


def test_chart_missing_config_raises():
    try:
        execute_chart(ChartConfig(x_field="", series=[]), _chart_df())
        assert False, "应当报配置缺失"
    except ValueError as exc:
        assert "X 轴" in str(exc) or "系列" in str(exc)


def test_full_flow_chart_node(engine):
    """查询 → 聚合 → 图表节点：最终输出含 chart 配置。"""
    flow = _flow(
        "chart-flow",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id, amount, region FROM orders",
                "params": {},
            }),
            Node(id="n2", type="chart", config={
                "chart_type": "bar",
                "x_field": "region",
                "series": [{"field": "amount", "as": "total", "label": "销售额"}],
                "aggregate": "sum",
            }),
        ],
        [Edge(id="e1", source="n1", target="n2")],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.output["chart"]["type"] == "bar"
    assert result.output["chart"]["x_values"] == ["east", "west", "north"]
    assert result.output["chart"]["series"][0]["values"] == [249.0, 999.0, 420.5]
    # 节点自身输出帧 = 聚合后的数据帧（debug 面板直接渲染）
    node_df = result.node_outputs["n2"]
    assert node_df.records == result.output["records"]
