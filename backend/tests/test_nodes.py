"""执行引擎单测：每个节点类型 + 完整流程 + 分支路由 + 参数注入。"""
from __future__ import annotations

import json
import ssl
import urllib.request

import pytest

from app.engine import Engine, Flow, Node, Edge
from app.engine.dsl import DataFrame
from app.engine.nodes import (
    execute_branch, execute_chart, execute_join, execute_output, execute_sql_source,
    execute_start, execute_transform, safe_eval,
)
from app.engine.dsl import (
    Aggregation, BranchConfig, ChartConfig, ChartSeries, ComputeExpr, FilterRule, JoinConfig, MapField,
    OutputConfig, OutputField, SortField, SqlSourceConfig, StartConfig, TransformConfig,
)
from app.engine.validator import DslValidationError, topological_order, validate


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


def test_transform_aggregate_median():
    """median：排序取中位（奇数取中间，偶数取两中间值均值）。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": 30},
            {"g": "a", "v": 20},
            {"g": "b", "v": 5},
            {"g": "b", "v": 15},
            {"g": "b", "v": None},
            {"g": "c", "v": None},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[Aggregation(field="v", func="median", as_="med")],
    )
    out = execute_transform(cfg, df)
    by_g = {r["g"]: r["med"] for r in out.records}
    assert by_g["a"] == 20.0       # 奇数：中间值
    assert by_g["b"] == 10.0       # 偶数：(5+15)/2
    assert by_g["c"] is None       # 全空组回退 None


def test_transform_aggregate_percentile():
    """percentile：线性插值分位（numpy 式 linear），p=0/p=50/p=100 边界。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": 10},
            {"g": "a", "v": 20},
            {"g": "a", "v": 30},
            {"g": "a", "v": 40},
        ]
    )
    # 4 个数：p=25 → idx=0.75 → 10 + (20-10)*0.75 = 17.5
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="v", func="percentile", as_="p25", percentile_p=25),
            Aggregation(field="v", func="percentile", as_="p50", percentile_p=50),
            Aggregation(field="v", func="percentile", as_="p0", percentile_p=0),
            Aggregation(field="v", func="percentile", as_="p100", percentile_p=100),
        ],
    )
    out = execute_transform(cfg, df)
    row = out.records[0]
    assert row["p25"] == 17.5
    assert row["p50"] == 25.0
    assert row["p0"] == 10
    assert row["p100"] == 40


def test_transform_aggregate_string_agg():
    """string_agg：按分组拼接字段（默认逗号；自定义分隔符；跳过 None）。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "tag": "x"},
            {"g": "a", "tag": "y"},
            {"g": "a", "tag": None},
            {"g": "b", "tag": "z"},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="tag", func="string_agg", as_="tags"),
            Aggregation(field="tag", func="string_agg", as_="tags2", separator=" | "),
        ],
    )
    out = execute_transform(cfg, df)
    by_g = {r["g"]: r for r in out.records}
    assert by_g["a"]["tags"] == "x,y"      # 默认逗号，None 跳过
    assert by_g["a"]["tags2"] == "x | y"
    assert by_g["b"]["tags"] == "z"
    # 全空组回退 None
    df2 = DataFrame.from_records([{"g": "c", "tag": None}])
    out2 = execute_transform(
        TransformConfig(operation="aggregate", group_by=["g"], aggregations=[Aggregation(field="tag", func="string_agg", as_="tags")]),
        df2,
    )
    assert out2.records[0]["tags"] is None


def test_transform_aggregate_first_last():
    """first/last：缺省按输入顺序；order_by 升/降序 + None 恒排最后 + 多字段排序。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": "c1", "seq": 2},
            {"g": "a", "v": "c2", "seq": 1},
            {"g": "a", "v": "c3", "seq": None},
            {"g": "a", "v": "c4", "seq": 3},
            {"g": "b", "v": "x"},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="v", func="first", as_="f_default"),
            Aggregation(field="v", func="last", as_="l_default"),
            Aggregation(field="v", func="first", as_="f_seq", order_by=[SortField(field="seq", order="asc")]),
            Aggregation(field="v", func="last", as_="l_seq", order_by=[SortField(field="seq", order="asc")]),
            Aggregation(field="v", func="first", as_="f_seq_desc", order_by=[SortField(field="seq", order="desc")]),
        ],
    )
    out = execute_transform(cfg, df)
    by_g = {r["g"]: r for r in out.records}
    # 无 order_by：输入顺序
    assert by_g["a"]["f_default"] == "c1"
    assert by_g["a"]["l_default"] == "c4"
    # 按 seq 升序（None 排最后）：c2(1) → c1(2) → c4(3) → c3(None)
    assert by_g["a"]["f_seq"] == "c2"
    assert by_g["a"]["l_seq"] == "c3"
    # 按 seq 降序（None 仍排最后）：c4(3) → c1(2) → c2(1) → c3(None)
    assert by_g["a"]["f_seq_desc"] == "c4"
    # 单条组：first=last
    assert by_g["b"]["f_default"] == "x"
    assert by_g["b"]["l_default"] == "x"


def test_transform_aggregate_first_last_multi_key():
    """first/last 多字段排序：先主键后次键（与 sort 节点语义一致）。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": "p1", "k1": 1, "k2": 9},
            {"g": "a", "v": "p2", "k1": 1, "k2": 3},
            {"g": "a", "v": "p3", "k1": 2, "k2": 5},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="v", func="first", as_="f", order_by=[SortField(field="k1"), SortField(field="k2")]),
            Aggregation(field="v", func="last", as_="l", order_by=[SortField(field="k1"), SortField(field="k2")]),
        ],
    )
    out = execute_transform(cfg, df)
    row = out.records[0]
    assert row["f"] == "p2"  # k1=1,k2=3 最小
    assert row["l"] == "p3"  # k1=2 最大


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


def test_transform_compute_field_template():
    """C6：{{字段}} 模板语法与手写字段名等价（字段选择器插入的语法）。"""
    df = DataFrame.from_records([{"price": 100, "qty": 3}, {"price": 50, "qty": 2}])
    cfg = TransformConfig(
        operation="compute",
        expressions=[ComputeExpr(as_="total", expr="price * {{qty}}")],
    )
    out = execute_transform(cfg, df)
    assert [r["total"] for r in out.records] == [300, 100]
    # 函数 + 模板混用
    cfg2 = TransformConfig(
        operation="compute",
        expressions=[ComputeExpr(as_="tag", expr="upper({{name}})")],
    )
    out2 = execute_transform(cfg2, DataFrame.from_records([{"name": "ab"}]))
    assert out2.records == [{"name": "ab", "tag": "AB"}]


def test_transform_filter_expr_template():
    df = DataFrame.from_records([{"v": 1}, {"v": 50}, {"v": 999}])
    cfg = TransformConfig(operation="filter", rules=[FilterRule(expr="{{v}} >= 50")])
    out = execute_transform(cfg, df)
    assert [r["v"] for r in out.records] == [50, 999]


def test_safe_eval_field_template():
    assert safe_eval("{{a}} + {{b}}", {"a": 1, "b": 2}) == 3
    assert safe_eval("upper({{name}})", {"name": "xy"}) == "XY"
    # 模板带空白也合法
    assert safe_eval("{{ a }} * 2", {"a": 21}) == 42
    # 三目 + 模板混用
    assert safe_eval("{{a}} if {{a}} > 5 else 0", {"a": 7}) == 7
    # 渲染后仍受安全限制：禁止调用非内置函数
    try:
        safe_eval("{{x}}(1)", {"x": 1})
        assert False, "应当拒绝"
    except Exception:
        pass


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


# ---------- Run62-E 字段级格式化 ----------

def test_output_decimal_places():
    """数值小数位数格式化"""
    df = DataFrame.from_records([
        {"amount": 123.456789, "price": 10.1},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="amount", as_="amount", decimal_places=2),
        OutputField(field="price", as_="price", decimal_places=0),
    ])
    out = execute_output(cfg, df)
    assert out["records"][0]["amount"] == 123.46
    assert out["records"][0]["price"] == 10.0


def test_output_date_format():
    """日期格式化"""
    df = DataFrame.from_records([
        {"created_at": "2026-08-19T15:30:00"},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="created_at", as_="date", date_format="%Y/%m/%d"),
    ])
    out = execute_output(cfg, df)
    assert out["records"][0]["date"] == "2026/08/19"


def test_output_string_truncate():
    """字符串截断"""
    df = DataFrame.from_records([
        {"desc": "这是一个很长的描述文字，需要截断"},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="desc", as_="desc", string_max_length=5),
    ])
    out = execute_output(cfg, df)
    assert out["records"][0]["desc"] == "这是一个很…"


def test_output_no_format_passthrough():
    """无格式化参数时原样透传（向后兼容）"""
    df = DataFrame.from_records([
        {"amount": 123.456789, "desc": "测试"},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="amount", as_="val"),
        OutputField(field="desc", as_="text"),
    ])
    out = execute_output(cfg, df)
    assert out["records"][0]["val"] == 123.456789
    assert out["records"][0]["text"] == "测试"


def test_output_combined_formats():
    """同时使用多种格式化"""
    df = DataFrame.from_records([
        {"amount": 99.999, "created": "2026-01-15 10:30:00", "name": "很长的名字"},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="amount", as_="金额", decimal_places=1),
        OutputField(field="created", as_="日期", date_format="%Y-%m-%d"),
        OutputField(field="name", as_="名称", string_max_length=3),
    ])
    out = execute_output(cfg, df)
    r = out["records"][0]
    assert r["金额"] == 100.0
    assert r["日期"] == "2026-01-15"
    assert r["名称"] == "很长的…"


def test_output_decimal_places_rounding():
    """四舍五入验证"""
    df = DataFrame.from_records([
        {"v": 1.235}, {"v": 1.245}, {"v": 1.255},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="v", as_="v", decimal_places=2),
    ])
    out = execute_output(cfg, df)
    vals = [r["v"] for r in out["records"]]
    assert vals == [1.24, 1.25, 1.25]


def test_output_string_no_truncate_when_short():
    """短字符串不截断"""
    df = DataFrame.from_records([
        {"name": "短"},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="name", as_="name", string_max_length=10),
    ])
    out = execute_output(cfg, df)
    assert out["records"][0]["name"] == "短"


def test_output_format_none_passthrough():
    """None 值不格式化"""
    df = DataFrame.from_records([
        {"amount": None, "desc": None},
    ])
    cfg = OutputConfig(fields=[
        OutputField(field="amount", as_="a", decimal_places=2),
        OutputField(field="desc", as_="d", string_max_length=5),
    ])
    out = execute_output(cfg, df)
    assert out["records"][0]["a"] is None
    assert out["records"][0]["d"] is None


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


# ---------- Run60-C：right / full / cross ----------

def test_join_right_keeps_unmatched():
    """右连接：以右表为主，左表未命中补 None，左侧 key 列不输出。"""
    left = DataFrame.from_records([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    right = DataFrame.from_records([{"pid": 1, "qty": 10}, {"pid": 9, "qty": 90}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="right", left_key="id", right_key="pid")
    out = execute_join(cfg, left, right)
    assert out.row_count == 2
    by_pid = {r["pid"]: r for r in out.records}
    assert by_pid[1]["qty"] == 10
    assert by_pid[1]["name"] == "a"
    # 右表未命中的行：左侧字段补 None，左 key 列不输出
    assert by_pid[9]["qty"] == 90
    assert by_pid[9]["name"] is None
    assert "id" not in by_pid[9]


def test_join_right_autoprefix_collision():
    """右连接：左表（次表）字段与右表重名时自动加 r_ 前缀。"""
    left = DataFrame.from_records([{"id": 1, "qty": 5}])
    right = DataFrame.from_records([{"id": 1, "qty": 10, "price": 9.9}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="right", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    # 右表为主：右侧 qty 保留原名，左侧 qty 加 r_ 前缀；左 key 列不输出
    assert out.records == [{"id": 1, "qty": 10, "price": 9.9, "r_qty": 5}]


def test_join_full_keeps_both_unmatched():
    """全连接：左右未命中均补 None，两侧 key 列都保留。"""
    left = DataFrame.from_records([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    right = DataFrame.from_records([{"pid": 1, "qty": 10}, {"pid": 9, "qty": 90}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="full", left_key="id", right_key="pid")
    out = execute_join(cfg, left, right)
    assert out.row_count == 3
    by_id = {r["id"]: r for r in out.records if r.get("id") is not None}
    by_pid = {r["pid"]: r for r in out.records if r.get("pid") is not None}
    # 左表命中行：左右字段都保留，两侧 key 同值
    assert by_id[1]["name"] == "a" and by_id[1]["qty"] == 10
    # 左表未命中行：右侧字段 None
    assert by_id[2]["name"] == "b" and by_id[2]["qty"] is None
    # 右表未命中行：左侧字段 None
    assert by_pid[9]["qty"] == 90 and by_pid[9]["name"] is None


def test_join_full_key_collision_autoprefix():
    """全连接：右表字段与左表重名时自动加 r_ 前缀（右侧 key 列也重名规避）。"""
    left = DataFrame.from_records([{"id": 1, "qty": 5}, {"id": 2, "qty": 6}])
    right = DataFrame.from_records([{"id": 1, "qty": 10}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="full", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    # 右表 id 与左表 id 重名 → r_id；右表 qty 与左表 qty 重名 → r_qty
    hit = [r for r in out.records if r["id"] == 1][0]
    assert hit["r_id"] == 1 and hit["r_qty"] == 10 and hit["qty"] == 5
    miss = [r for r in out.records if r["id"] == 2][0]
    assert miss["qty"] == 6 and miss["r_id"] is None and miss["r_qty"] is None


def test_join_cross_cartesian():
    """笛卡尔积：左 2 行 × 右 3 行 = 6 行。"""
    left = DataFrame.from_records([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    right = DataFrame.from_records([{"x": 10}, {"x": 20}, {"x": 30}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="cross", left_key="", right_key="")
    out = execute_join(cfg, left, right)
    assert out.row_count == 6
    pairs = {(r["id"], r["x"]) for r in out.records}
    assert pairs == {(1, 10), (1, 20), (1, 30), (2, 10), (2, 20), (2, 30)}
    assert not out.truncated


def test_join_cross_max_rows_truncates():
    """笛卡尔积超过 max_rows 上限被截断并打 truncated/warning 标记。"""
    left = DataFrame.from_records([{"i": i} for i in range(5)])
    right = DataFrame.from_records([{"j": j} for j in range(5)])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="cross",
                     left_key="", right_key="", max_rows=10)
    out = execute_join(cfg, left, right)
    assert out.row_count == 10
    assert out.truncated is True
    assert "10000" not in out.warning and "截断" in out.warning
    assert out.warning == "笛卡尔积结果超过 10 行已截断"


def test_join_cross_max_rows_zero_unlimited():
    """max_rows=0 表示不限制：6 行笛卡尔积全保留。"""
    left = DataFrame.from_records([{"i": i} for i in range(2)])
    right = DataFrame.from_records([{"j": j} for j in range(3)])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="cross",
                     left_key="", right_key="", max_rows=0)
    out = execute_join(cfg, left, right)
    assert out.row_count == 6
    assert not out.truncated


def test_join_type_whitelist_rejects_unknown():
    """join_type 白名单：非法类型（如 outer）构造 JoinConfig 即报错。"""
    import pytest
    with pytest.raises(Exception):
        JoinConfig(left_node="l", right_node="r", join_type="outer", left_key="id", right_key="id")


def test_join_max_rows_rejects_negative():
    """max_rows 为负值构造 JoinConfig 即报错（ge=0）。"""
    import pytest
    with pytest.raises(Exception):
        JoinConfig(left_node="l", right_node="r", join_type="cross",
                   left_key="", right_key="", max_rows=-1)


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


# ---------- csv_source ----------

def test_csv_source_basic():
    from app.engine.dsl import CsvSourceConfig
    from app.engine.nodes import execute_csv_source
    cfg = CsvSourceConfig(
        csv_text="id,name,amount\n1,apple,3.5\n2,banana,7\n3,,1.2\n",
    )
    df = execute_csv_source(cfg)
    assert df.row_count == 3
    assert [c.name for c in df.schema] == ["id", "name", "amount"]
    assert df.records[0] == {"id": 1, "name": "apple", "amount": 3.5}
    assert df.records[1]["amount"] == 7  # 整数自动识别
    assert df.records[2]["name"] is None  # 空单元格 → null


def test_csv_source_no_header_and_delimiter():
    from app.engine.dsl import CsvSourceConfig
    from app.engine.nodes import execute_csv_source
    cfg = CsvSourceConfig(csv_text="a\t1\tx\nb\t2\ty\n", delimiter="\t", has_header=False)
    df = execute_csv_source(cfg)
    assert [c.name for c in df.schema] == ["col0", "col1", "col2"]
    assert df.records[0] == {"col0": "a", "col1": 1, "col2": "x"}


def test_csv_source_empty_and_blank_lines():
    from app.engine.dsl import CsvSourceConfig
    from app.engine.nodes import execute_csv_source
    assert execute_csv_source(CsvSourceConfig(csv_text="")).row_count == 0
    df = execute_csv_source(CsvSourceConfig(csv_text="a,b\n1,2\n\n3,4\n"))
    assert df.row_count == 2


def test_csv_source_through_engine_full_flow():
    from app.engine.engine import Engine
    f = _flow("csv-flow", [
        Node(id="c", type="csv_source", config={
            "csv_text": "city,sales\nbeijing,100\nshanghai,200\n",
        }),
        Node(id="t", type="transform", config={"operation": "aggregate", "group_by": [], "aggregations": [{"field": "sales", "func": "sum", "as": "total"}]}),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="c", target="t"),
        Edge(id="e2", source="t", target="o"),
    ])
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(f)
    assert result.error is None
    assert result.output["records"][0]["total"] == 300


# ---------- http_source ----------

class _StubHttpServer:
    """本地最小 HTTP 桩：返回固定 JSON，记录收到的请求。"""

    def __init__(self, handler):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        self.received: list[dict] = []

        class H(BaseHTTPRequestHandler):
            def _respond(self):
                self.server.received.append({
                    "path": self.path,
                    "method": self.command,
                    "body": self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", errors="replace"),
                    "headers": dict(self.headers),
                })
                payload = handler(self)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self): self._respond()
            def do_POST(self): self._respond()

            def log_message(self, *args):  # 静默
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.server.received = self.received
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def url(self, path="/api"):  # noqa: A003
        return f"http://127.0.0.1:{self.port}{path}"


def test_http_source_get_array():
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    def handler(req):
        return [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]

    stub = _StubHttpServer(handler)
    try:
        df = execute_http_source(HttpSourceConfig(method="GET", url=stub.url(), timeout=5), {})
        assert df.row_count == 2
        assert df.records[0]["name"] == "a"
    finally:
        stub.close()


def test_http_source_post_with_template_and_data_path():
    import json as _json
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    def handler(req):
        return {"code": 0, "data": {"items": [{"q": 1}, {"q": 2}]}}

    stub = _StubHttpServer(handler)
    try:
        cfg = HttpSourceConfig(
            method="POST",
            url=stub.url("/search?kw={{kw}}"),
            headers={"X-Token": "{{token}}"},
            body=_json.dumps({"query": "{{kw}}", "page": "{{page}}"}),
            params={"kw": "input.kw", "token": "secret-1", "page": "2"},
            data_path="data.items",
            timeout=5,
        )
        df = execute_http_source(cfg, {"kw": "苹果", "page": 2})
        assert df.row_count == 2
        assert df.records[1]["q"] == 2
        rec = stub.received[0]
        # 非 ASCII 字符自动百分号编码
        assert rec["path"] == "/search?kw=%E8%8B%B9%E6%9E%9C"
        assert rec["headers"].get("X-Token") == "secret-1"
        body = json.loads(rec["body"])
        assert body == {"query": "苹果", "page": "2"}
    finally:
        stub.close()


def test_http_source_object_single_row():
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    def handler(req):
        return {"name": "datasail", "version": 1}

    stub = _StubHttpServer(handler)
    try:
        df = execute_http_source(HttpSourceConfig(url=stub.url(), timeout=5), {})
        assert df.row_count == 1
        assert df.records[0]["version"] == 1
    finally:
        stub.close()


def test_http_source_error_propagates():
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    def handler(req):
        return {"bad": "not list nor dict content"}

    stub = _StubHttpServer(handler)
    try:
        cfg = HttpSourceConfig(url=stub.url(), data_path="data.items", timeout=5)
        try:
            execute_http_source(cfg, {})
            assert False, "应当抛错"
        except RuntimeError as exc:
            assert "data_path" in str(exc) or "无法解析" in str(exc)
    finally:
        stub.close()


def _self_signed_cert_pair() -> tuple[bytes, bytes]:
    """用 cryptography 现场生成 127.0.0.1 自签证书（cert_pem, key_pem）。"""
    import datetime as _dt
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = _dt.datetime.now(_dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(days=1))
        .not_valid_after(now + _dt.timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return cert_pem, key_pem


class _StubHttpsServer:
    """本地自签 HTTPS 桩（Run39-C SSL 验证开关测试）：返回固定 JSON。"""

    def __init__(self, cert_pem: bytes, key_pem: bytes, handler):
        import tempfile
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class H(BaseHTTPRequestHandler):
            def _respond(self):
                payload = handler(self)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self): self._respond()

            def log_message(self, *args):  # 静默
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        with tempfile.NamedTemporaryFile(suffix=".crt", delete=False) as cf, \
                tempfile.NamedTemporaryFile(suffix=".key", delete=False) as kf:
            cf.write(cert_pem)
            kf.write(key_pem)
            cert_path, key_path = cf.name, kf.name
        tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_ctx.load_cert_chain(cert_path, key_path)
        self.server.socket = tls_ctx.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def url(self, path="/api"):  # noqa: A003
        return f"https://127.0.0.1:{self.port}{path}"


def test_http_source_ssl_verify_default_true_blocks_self_signed():
    """Run39-C：ssl_verify 默认开——自签证书直接抛可读错误（含关闭开关提示）。"""
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    cert_pem, key_pem = _self_signed_cert_pair()
    stub = _StubHttpsServer(cert_pem, key_pem, lambda req: [{"id": 1}])
    try:
        with pytest.raises(RuntimeError) as ei:
            execute_http_source(HttpSourceConfig(url=stub.url(), timeout=5), {})
        msg = str(ei.value)
        assert "证书验证失败" in msg
        assert "关闭 SSL 验证" in msg
    finally:
        stub.close()


def test_http_source_ssl_verify_false_accepts_self_signed():
    """Run39-C：ssl_verify=False 跳过证书校验，自签 HTTPS API 正常取数。"""
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    cert_pem, key_pem = _self_signed_cert_pair()
    stub = _StubHttpsServer(cert_pem, key_pem, lambda req: [{"id": 1, "name": "ok"}])
    try:
        df = execute_http_source(HttpSourceConfig(url=stub.url(), ssl_verify=False, timeout=5), {})
        assert df.row_count == 1
        assert df.records[0]["name"] == "ok"
    finally:
        stub.close()


def test_http_source_ssl_verify_passes_ssl_context(monkeypatch):
    """Run39-C：verify 参数透传——关闭时传入 CERT_NONE 上下文，开启时用默认上下文。"""
    from app.engine.dsl import HttpSourceConfig
    from app.engine.nodes import execute_http_source

    captured: dict = {}
    orig_init = urllib.request.HTTPSHandler.__init__

    def fake_init(self, debuglevel=0, context=None):
        captured["context"] = context
        orig_init(self, debuglevel=debuglevel, context=context)

    monkeypatch.setattr(urllib.request.HTTPSHandler, "__init__", fake_init)

    def handler(req):
        return [{"id": 1}]

    # 默认开：不传自定义上下文（走 urllib 默认严格校验）
    stub = _StubHttpServer(handler)
    try:
        execute_http_source(HttpSourceConfig(url=stub.url(), timeout=5), {})
        assert captured.get("context") is None
    finally:
        stub.close()

    # 关闭：传 CERT_NONE 上下文（不校验证书、不查主机名）
    captured.clear()
    stub2 = _StubHttpServer(handler)
    try:
        execute_http_source(HttpSourceConfig(url=stub2.url(), ssl_verify=False, timeout=5), {})
        ctx = captured.get("context")
        assert ctx is not None
        assert ctx.verify_mode == ssl.CERT_NONE
        assert ctx.check_hostname is False
    finally:
        stub2.close()


def test_float_noise_cleaned_at_ingestion():
    """P1-3：SQLite REAL / 浮点累加噪声（12779.609999999999）入库即 round 6 位。"""
    df = DataFrame.from_records(
        [
            {"margin": 12779.609999999999, "sum_noise": 28992.749999999996, "clean": 1},
        ]
    )
    assert df.records[0]["margin"] == 12779.61
    assert df.records[0]["sum_noise"] == 28992.75
    assert df.records[0]["clean"] == 1


def test_constant_node_cleans_float_noise():
    """P1-3：常量节点声明 fields 直构 DataFrame 的路径同样清理浮点噪声。"""
    from app.engine.dsl import ConstantConfig
    from app.engine.nodes import execute_constant

    cfg = ConstantConfig(
        fields=["amount"],
        rows=[{"amount": 12779.609999999999}],
    )
    out = execute_constant(cfg)
    assert out.records[0]["amount"] == 12779.61


def test_aggregate_sum_rounds_float_noise():
    """P1-3：聚合 sum 的浮点累加噪声在 finalize 时清理。"""
    from app.engine.dsl import Aggregation, TransformConfig
    from app.engine.nodes import execute_transform

    cfg = TransformConfig(operation="aggregate", group_by=[], aggregations=[Aggregation(field="amount", func="sum", as_="total")])
    df = _df([{"amount": 0.1}, {"amount": 0.2}])
    out = execute_transform(cfg, df)
    assert out.records[0]["total"] == 0.3


def test_aggregate_avg_rounds_float_noise():
    """P1-3：聚合 avg 的除法噪声在 finalize 时 round 6（0.6000000000000001/3 → 0.2）。"""
    from app.engine.dsl import Aggregation, TransformConfig
    from app.engine.nodes import execute_transform

    cfg = TransformConfig(
        operation="aggregate",
        group_by=[],
        aggregations=[Aggregation(field="amount", func="avg", as_="mean")],
    )
    df = _df([{"amount": 0.1}, {"amount": 0.2}, {"amount": 0.3}])
    out = execute_transform(cfg, df)
    assert out.records[0]["mean"] == 0.2  # 未 round 会是 0.20000000000000004


def test_aggregate_min_max_clean_via_from_records():
    """P1-3：聚合 min/max 的原值本身带噪声时，入库即清理。"""
    from app.engine.dsl import Aggregation, TransformConfig
    from app.engine.nodes import execute_transform

    cfg = TransformConfig(
        operation="aggregate",
        group_by=[],
        aggregations=[
            Aggregation(field="amount", func="min", as_="lo"),
            Aggregation(field="amount", func="max", as_="hi"),
        ],
    )
    df = _df([{"amount": 28992.749999999996}, {"amount": 12779.609999999999}])
    out = execute_transform(cfg, df)
    assert out.records[0]["lo"] == 12779.61
    assert out.records[0]["hi"] == 28992.75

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


def test_chart_aggregate_median():
    """图表节点聚合方式新增 median：奇数取中间，偶数取均值。"""
    df = DataFrame.from_records(
        [{"g": "a", "v": 10}, {"g": "a", "v": 30}, {"g": "a", "v": 20}, {"g": "b", "v": 5}, {"g": "b", "v": 15}]
    )
    out = execute_chart(
        ChartConfig(chart_type="bar", x_field="g", series=[ChartSeries(field="v")], aggregate="median"),
        df,
    )
    values = out["chart"]["series"][0]["values"]
    assert dict(zip(out["chart"]["x_values"], values)) == {"a": 20, "b": 10.0}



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


# ---------- NodeType 契约（R3 清理：Literal 去重后成员全集） ----------

def test_nodetype_literal_contract():
    """契约：NodeType 为单一去重列表，恰好覆盖全部 19 种节点；未知类型被 Node 拒绝。

    防回归：历次 Run13/16 追加节点时 Literal 直接续写产生重复成员（合并残留），
    本用例锁定成员全集与唯一性——误删/误加/再引入重复都会被 pytest 抓住。
    （B5 子流程节点并入后由 16 → 17 成员，B4 消息推送节点并入后 17 → 18，
    Run65-P1-5 表单数据源节点并入后 18 → 19，INTEG 合并时同步更新。）
    """
    import pytest
    from pydantic import ValidationError

    from app.engine.dsl import NodeType

    members = list(NodeType.__args__)
    assert len(members) == len(set(members)), f"NodeType 存在重复成员: {members}"
    assert set(members) == {
        "start", "sql_source", "join", "transform", "branch", "output",
        "union", "constant", "script", "http_source", "csv_source",
        "excel_source", "note", "chart", "validate", "window", "subflow",
        "notify", "form_source",
    }
    for t in members:
        assert Node(id="x", type=t).type == t
    with pytest.raises(ValidationError):
        Node.model_validate({"id": "x", "type": "bogus"})




# ---------- Run32-C：节点禁用/跳过（disabled=True 跳过执行 + 输出空帧 + skipped 标记） ----------
# Run21-D 曾以 enabled=False 实现「跳过 + 透传」；Run32-C 改为 disabled 字段 + 空帧语义，
# 旧 enabled 字段作为别名兼容（enabled=False ≡ disabled=True）。

def _qfa_flow(*, transform_disabled: bool = False):
    """查询 → 转换(filter) → 输出 的标准流（转换节点按需禁用）。"""
    return _flow(
        "q-f-a",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT user_id, amount FROM orders",
                "params": {},
            }),
            Node(id="n2", type="transform", disabled=transform_disabled, config={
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


def test_disabled_transform_skipped_empty_frame_downstream_ok(engine):
    """禁用 transform（disabled=True）：不执行过滤，输出空帧 {schema: [], records: []}，
    标记 skipped；下游输出节点正常执行（空输入 → 空输出），不崩溃。"""
    flow = _qfa_flow(transform_disabled=True)
    result = engine.run(flow)
    assert result.error is None, result.error
    # 禁用节点：跳过执行器 → 空数据帧（不是透传上游数据）
    assert result.node_status["n2"] == "skipped"
    assert result.node_outputs["n2"].schema == []
    assert result.node_outputs["n2"].records == []
    # 下游输出节点照常执行：空输入 → 空输出（不崩溃）
    assert result.node_status["n3"] == "ok"
    assert result.output == {"records": [], "count": 0}
    # 上游正常执行
    assert result.node_status["n1"] == "ok"


def test_disabled_sql_source_not_executed(engine):
    """禁用 sql_source（disabled=True）：不执行查询（数据源不存在也不报错），输出空帧。"""
    flow = _flow(
        "disabled-src",
        [
            # datasource_id=999 不存在——一旦执行必然 RuntimeError；禁用则必须跳过
            Node(id="n1", type="sql_source", disabled=True, config={
                "datasource_id": 999,
                "sql": "SELECT * FROM nonexistent",
                "params": {},
            }),
            Node(id="n2", type="output", config={"fields": []}),
        ],
        [Edge(id="e1", source="n1", target="n2")],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.output == {"records": [], "count": 0}
    # 禁用节点标记 skipped（Run32-C：runs 详情可见「已跳过」）
    assert result.node_status["n1"] == "skipped"
    assert result.node_outputs["n1"].schema == []
    assert result.node_outputs["n1"].records == []


def test_disabled_node_skips_required_validation():
    """禁用节点跳过必填校验：空 SQL/未选数据源不再 422（保存/发布不阻塞）。"""
    from app.engine.validator import validate
    from app.runner import build_flow_model

    nodes = [
        Node(id="n1", type="sql_source", disabled=True, config={
            "datasource_id": None, "sql": "", "params": {},
        }),
        Node(id="n2", type="output", disabled=True, config={"fields": []}),
    ]
    flow = _flow("bad-disabled", nodes, [Edge(id="e1", source="n1", target="n2")])
    # validate（发布/试运行路径）与 build_flow_model（保存路径）都不再抛错
    order = validate(flow)
    assert [n.id for n in order] == ["n1", "n2"]
    build_flow_model(1, "bad-disabled", flow.model_dump(), allow_empty=True)
    # 对照组：同一节点启用时必填校验照常拦截——空 SQL 在 build_flow_model 被
    # SqlGuardError「SQL 不能为空」拦截；非法配置（timeout=-1）被 validate 422
    flow2 = _flow(
        "bad-enabled",
        [
            Node(id="n1", type="sql_source", config={"datasource_id": None, "sql": "", "params": {}}),
            Node(id="n2", type="output", config={"fields": []}),
        ],
        [Edge(id="e1", source="n1", target="n2")],
    )
    from app.engine.sqlguard import SqlGuardError

    with pytest.raises(SqlGuardError):
        build_flow_model(1, "bad-enabled", flow2.model_dump(), allow_empty=True)
    flow3 = _flow(
        "bad-config",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1, "sql": "SELECT 1", "params": {}, "timeout": -1,
            }),
            Node(id="n2", type="output", config={"fields": []}),
        ],
        [Edge(id="e1", source="n1", target="n2")],
    )
    with pytest.raises(DslValidationError):
        validate(flow3)


def test_old_dsl_without_disabled_defaults_enabled(engine):
    """旧 DSL 无 disabled 字段 → 默认启用：节点照常执行（回归：行为与改动前一致）。"""
    # 直接以 dict 形状构造（模拟旧 DSL 原始 JSON，不含 disabled 键）
    node_dict = {
        "id": "n2", "type": "transform",
        "config": {"operation": "filter", "rules": [{"expr": "amount > 100"}]},
    }
    n = Node(**node_dict)
    assert n.disabled is False
    flow = _qfa_flow(transform_disabled=False)
    # 等价性：显式 disabled=False 与缺省行为一致
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.output["count"] == 4  # 过滤生效
    assert result.node_status["n2"] == "ok"


def test_legacy_enabled_alias_maps_to_disabled(engine):
    """Run21-D 遗留 enabled 字段别名：enabled=False ≡ disabled=True（旧流程不丢禁用态）。"""
    # 只有 enabled 键 → 映射为 disabled
    n = Node.model_validate({"id": "x", "type": "output", "config": {}, "enabled": False})
    assert n.disabled is True
    n2 = Node.model_validate({"id": "x", "type": "output", "config": {}, "enabled": True})
    assert n2.disabled is False
    # 显式 disabled 优先于遗留 enabled（两者冲突时以 disabled 为准）
    n3 = Node.model_validate({"id": "x", "type": "output", "config": {}, "disabled": False, "enabled": False})
    assert n3.disabled is False
    # 序列化只写新字段（enabled 不落盘，避免双字段噪音）
    dumped = n.model_dump()
    assert dumped["disabled"] is True and "enabled" not in dumped
    # 引擎侧：旧 enabled=False 的 DSL 照常跳过（别名生效）
    flow = _flow(
        "legacy-enabled",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1, "sql": "SELECT user_id, amount FROM orders", "params": {},
            }),
            Node(id="n2", type="transform", enabled=False, config={
                "operation": "filter", "rules": [{"expr": "amount > 100"}],
            }),
            Node(id="n3", type="output", config={"fields": []}),
        ],
        [Edge(id="e1", source="n1", target="n2"), Edge(id="e2", source="n2", target="n3")],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.node_status["n2"] == "skipped"
    assert result.output == {"records": [], "count": 0}


def test_validator_accepts_disabled_field():
    """校验器接受 disabled 字段：True 节点仍参与拓扑，字段随模型往返。"""
    from app.engine.validator import validate

    flow = _qfa_flow(transform_disabled=True)
    order = validate(flow)  # 不抛错 = 字段被接受
    assert [n.id for n in order] == ["n1", "n2", "n3"]
    dumped = {n.id: n.model_dump() for n in flow.nodes}
    assert dumped["n2"]["disabled"] is True
    assert dumped["n1"]["disabled"] is False  # 缺省补 False

    # 反向：DSL 字典形状（含 disabled 键）→ Node 解析
    n = Node.model_validate({"id": "x", "type": "output", "config": {}, "disabled": True})
    assert n.disabled is True


def test_disabled_branch_outputs_empty(engine):
    """禁用 branch：不判断条件，两条出边下游都收到空帧（下游不崩溃）。"""
    flow = _flow(
        "disabled-branch",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1, "sql": "SELECT user_id, amount FROM orders", "params": {},
            }),
            Node(id="n2", type="branch", disabled=True, config={"condition": "amount > 100"}),
            Node(id="n3", type="output", config={"fields": []}),
            Node(id="n4", type="output", config={"fields": []}),
        ],
        [
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3", condition=True),
            Edge(id="e3", source="n2", target="n4", condition=False),
        ],
    )
    result = engine.run(flow)
    assert result.error is None, result.error
    # 禁用 branch：不路由数据 → 两条出边下游都拿到空帧（条件未求值、不崩溃）
    assert result.outputs["n3"]["count"] == 0
    assert result.outputs["n4"]["count"] == 0
    assert result.node_status["n2"] == "skipped"
    assert result.node_outputs["n2"].schema == []
    assert result.node_outputs["n2"].records == []


# ---- Run62-B: variance / stddev ----


def test_transform_aggregate_variance():
    """基本方差计算：ddof=1 样本方差。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": 2},
            {"g": "a", "v": 4},
            {"g": "a", "v": 4},
            {"g": "a", "v": 4},
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
            {"g": "a", "v": 7},
            {"g": "a", "v": 9},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[Aggregation(field="v", func="variance", as_="var")],
    )
    out = execute_transform(cfg, df)
    # numpy.var([2,4,4,4,5,5,7,9], ddof=1) = 4.571428571428571
    assert abs(out.records[0]["var"] - 4.571428571428571) < 0.001


def test_transform_aggregate_stddev():
    """基本标准差计算：方差的平方根。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": 2},
            {"g": "a", "v": 4},
            {"g": "a", "v": 4},
            {"g": "a", "v": 4},
            {"g": "a", "v": 5},
            {"g": "a", "v": 5},
            {"g": "a", "v": 7},
            {"g": "a", "v": 9},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[Aggregation(field="v", func="stddev", as_="sd")],
    )
    out = execute_transform(cfg, df)
    # sqrt(4.571428571428571) = 2.138089935299395
    assert abs(out.records[0]["sd"] - 2.138089935299395) < 0.001


def test_transform_aggregate_variance_single_value():
    """单值组返回 None（ddof=1 需至少 2 个点）。"""
    df = DataFrame.from_records([{"g": "a", "v": 42}])
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="v", func="variance", as_="var"),
            Aggregation(field="v", func="stddev", as_="sd"),
        ],
    )
    out = execute_transform(cfg, df)
    assert out.records[0]["var"] is None
    assert out.records[0]["sd"] is None


def test_transform_aggregate_variance_empty_group():
    """空组返回 None。"""
    df = DataFrame.from_records([{"g": "a", "v": None}])
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[Aggregation(field="v", func="variance", as_="var")],
    )
    out = execute_transform(cfg, df)
    assert out.records[0]["var"] is None


def test_transform_aggregate_variance_negative():
    """负值方差计算正确。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": -3},
            {"g": "a", "v": -1},
            {"g": "a", "v": 1},
            {"g": "a", "v": 3},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[Aggregation(field="v", func="variance", as_="var")],
    )
    out = execute_transform(cfg, df)
    # numpy.var([-3,-1,1,3], ddof=1) = 6.666666666666667
    assert abs(out.records[0]["var"] - 6.666666666666667) < 0.001


def test_transform_aggregate_variance_group_by():
    """多组分组方差计算正确。"""
    df = DataFrame.from_records(
        [
            {"g": "a", "v": 1},
            {"g": "a", "v": 3},
            {"g": "a", "v": 5},
            {"g": "b", "v": 10},
            {"g": "b", "v": 20},
            {"g": "b", "v": 30},
        ]
    )
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="v", func="variance", as_="var"),
            Aggregation(field="v", func="stddev", as_="sd"),
        ],
    )
    out = execute_transform(cfg, df)
    by_g = {r["g"]: r for r in out.records}
    # numpy.var([1,3,5], ddof=1) = 4.0
    assert by_g["a"]["var"] == 4.0
    assert by_g["a"]["sd"] == 2.0
    # numpy.var([10,20,30], ddof=1) = 100.0
    assert by_g["b"]["var"] == 100.0
    assert by_g["b"]["sd"] == 10.0


def test_transform_aggregate_variance_matches_numpy():
    """与标准公式对比验证：已知数据集的方差/标准差。"""
    # [10, 12, 23, 23, 16, 23, 21, 16] — mean=18, population var=24.75, sample var=28.285714
    data = [10, 12, 23, 23, 16, 23, 21, 16]
    df = DataFrame.from_records([{"g": "a", "v": x} for x in data])
    cfg = TransformConfig(
        operation="aggregate",
        group_by=["g"],
        aggregations=[
            Aggregation(field="v", func="variance", as_="var"),
            Aggregation(field="v", func="stddev", as_="sd"),
        ],
    )
    out = execute_transform(cfg, df)
    # ddof=1: sum of sq diffs = 28+28+28+28+28+28+28+28 = ... let me compute properly
    # mean=18, diffs: -8,-6,5,5,-2,5,3,-2, sq: 64,36,25,25,4,25,9,4 = 192
    # sample var = 192/7 ≈ 27.428571
    assert abs(out.records[0]["var"] - 27.428571) < 0.001
    assert abs(out.records[0]["sd"] - 5.237229) < 0.001
