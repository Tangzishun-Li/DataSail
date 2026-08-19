"""Run 16 E2 窗口函数节点测试：over() 分区排序语义 + 配置校验 + API 422。

覆盖：分区重置、rank/dense_rank 并列语义、lag/lead 越界缺省填充、
多字段排序、输出保持输入行序、浮点 round 6、未知字段可读报错、
validator 单端口约束、保存非法配置 422。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine import Engine, Edge, Flow, Node
from app.engine.dsl import DataFrame, WindowConfig
from app.engine.nodes import execute_window
from app.engine.validator import DslValidationError, validate


def _df(records):
    return DataFrame.from_records(records)


# ---------- row_number / rank / dense_rank ----------

def test_window_row_number_partition_reset_and_input_order():
    """分区内独立编号（1 起），输出严格保持输入行序（SQL 窗口不重排行）。"""
    df = _df([
        {"product": "A", "sales": 10}, {"product": "B", "sales": 99},
        {"product": "A", "sales": 30}, {"product": "B", "sales": 50},
        {"product": "A", "sales": 20},
    ])
    out = execute_window(WindowConfig(
        function="row_number", partition_by=["product"],
        order_by=[{"field": "sales", "direction": "desc"}], alias="rn",
    ), df)
    # 行序 = 输入行序
    assert [r["sales"] for r in out.records] == [10, 99, 30, 50, 20]
    # 分区内按销量降序编号
    assert [(r["product"], r["sales"], r["rn"]) for r in out.records] == [
        ("A", 10, 3), ("B", 99, 1), ("A", 30, 1), ("B", 50, 2), ("A", 20, 2),
    ]
    # 输出 = 原帧 + 追加 alias 列（schema 变宽）
    assert [c.name for c in out.schema] == ["product", "sales", "rn"]


def test_window_row_number_no_partition():
    df = _df([{"v": 5}, {"v": 1}, {"v": 3}])
    out = execute_window(WindowConfig(function="row_number", order_by=[{"field": "v", "direction": "desc"}], alias="rn"), df)
    assert [r["rn"] for r in out.records] == [1, 3, 2]


def test_window_rank_ties_jump():
    """rank：并列同号，下一组跳号（SQL 语义 1,2,2,4）。"""
    df = _df([{"v": 10}, {"v": 20}, {"v": 20}, {"v": 30}])
    out = execute_window(WindowConfig(function="rank", order_by=[{"field": "v"}], alias="r"), df)
    assert [r["r"] for r in out.records] == [1, 2, 2, 4]


def test_window_dense_rank_ties_no_jump():
    """dense_rank：并列同号，下一组不跳号（1,2,2,3）。"""
    df = _df([{"v": 10}, {"v": 20}, {"v": 20}, {"v": 30}])
    out = execute_window(WindowConfig(function="dense_rank", order_by=[{"field": "v"}], alias="r"), df)
    assert [r["r"] for r in out.records] == [1, 2, 2, 3]


def test_window_rank_no_order_by_all_peers():
    """无排序字段时所有行并列 → rank 全 1（与 SQL 空 ORDER BY 语义一致）。"""
    df = _df([{"v": 1}, {"v": 2}, {"v": 3}])
    out = execute_window(WindowConfig(function="rank", alias="r"), df)
    assert [r["r"] for r in out.records] == [1, 1, 1]


# ---------- lag / lead ----------

def test_window_lag_default_fill():
    """lag：越界填 default（offset 1 首行；offset 2 前两行）。"""
    df = _df([
        {"d": "2024-01-01", "sales": 100},
        {"d": "2024-01-02", "sales": 150},
        {"d": "2024-01-03", "sales": 80},
    ])
    out = execute_window(WindowConfig(
        function="lag", order_by=[{"field": "d"}], field="sales", alias="prev", default="N/A",
    ), df)
    assert [r["prev"] for r in out.records] == ["N/A", 100, 150]

    out2 = execute_window(WindowConfig(
        function="lag", order_by=[{"field": "d"}], field="sales", alias="prev", offset=2,
    ), df)
    assert [r["prev"] for r in out2.records] == [None, None, 100]


def test_window_lead_fills_tail_default():
    df = _df([{"d": 1, "v": "a"}, {"d": 2, "v": "b"}, {"d": 3, "v": "c"}])
    out = execute_window(WindowConfig(
        function="lead", order_by=[{"field": "d"}], field="v", alias="next", default="END",
    ), df)
    assert [r["next"] for r in out.records] == ["b", "c", "END"]


def test_window_lag_default_field_is_first_order_by():
    """lag 不写 field 时默认取第一个排序字段的值。"""
    df = _df([{"d": 1, "sales": 10}, {"d": 2, "sales": 20}, {"d": 3, "sales": 30}])
    out = execute_window(WindowConfig(function="lag", order_by=[{"field": "sales", "direction": "desc"}], alias="prev"), df)
    # 全表按 sales 降序排列 [30,20,10]；输入行序下 prev = 该行在排序序列中的前一行 sales：
    # 10→20（前一行是 20），20→30，30 为首行越界 → None
    assert [r["prev"] for r in out.records] == [20, 30, None]


def test_window_lag_partition_boundary():
    """lag 只在分区内取值：分区首行越界填 default，不跨分区。"""
    df = _df([
        {"g": 1, "v": "a"}, {"g": 1, "v": "b"},
        {"g": 2, "v": "x"}, {"g": 2, "v": "y"},
    ])
    out = execute_window(WindowConfig(
        function="lag", partition_by=["g"], order_by=[{"field": "v"}], field="v", alias="prev", default="-",
    ), df)
    assert [r["prev"] for r in out.records] == ["-", "a", "-", "x"]


def test_window_lag_float_noise_rounded():
    """lag 取出的浮点值沿用项目 round 6 约定（12779.609999999999 → 12779.61）。"""
    df = _df([
        {"d": 1, "sales": 0.1},
        {"d": 2, "sales": 12779.609999999999},
        {"d": 3, "sales": 0.30000000000000004},
    ])
    out = execute_window(WindowConfig(function="lag", order_by=[{"field": "d"}], field="sales", alias="prev"), df)
    assert [r["prev"] for r in out.records] == [None, 0.1, 12779.61]


# ---------- 多字段排序 / 空输入 ----------

def test_window_multi_field_order():
    """多字段排序：全表按 (cat asc, amount desc) 排序后编号。"""
    df = _df([
        {"cat": "b", "amount": 5}, {"cat": "a", "amount": 3},
        {"cat": "a", "amount": 9}, {"cat": "b", "amount": 1},
    ])
    out = execute_window(WindowConfig(
        function="row_number",
        order_by=[{"field": "cat", "direction": "asc"}, {"field": "amount", "direction": "desc"}],
        alias="rn",
    ), df)
    # 排序序列: (a,9)=1, (a,3)=2, (b,5)=3, (b,1)=4；输出保持输入行序
    assert [(r["cat"], r["amount"], r["rn"]) for r in out.records] == [
        ("b", 5, 3), ("a", 3, 2), ("a", 9, 1), ("b", 1, 4),
    ]


def test_window_empty_frame():
    out = execute_window(WindowConfig(function="row_number", alias="rn"), DataFrame.empty())
    assert out.row_count == 0
    assert out.schema == []


# ---------- 未知字段 / 别名冲突 ----------

def test_window_unknown_partition_field_readable_error():
    df = _df([{"product": "A", "sales": 1}])
    with pytest.raises(ValueError) as exc:
        execute_window(WindowConfig(function="row_number", partition_by=["nope"], alias="rn"), df)
    assert "nope" in str(exc.value) and "product" in str(exc.value)


def test_window_unknown_order_by_field_readable_error():
    df = _df([{"v": 1}])
    with pytest.raises(ValueError) as exc:
        execute_window(WindowConfig(function="row_number", order_by=[{"field": "ghost"}], alias="rn"), df)
    assert "ghost" in str(exc.value)


def test_window_alias_collision_rejected():
    df = _df([{"v": 1}])
    with pytest.raises(ValueError) as exc:
        execute_window(WindowConfig(function="row_number", alias="v"), df)
    assert "重名" in str(exc.value)


# ---------- 配置校验（pydantic） ----------

def test_window_config_requires_alias():
    with pytest.raises(ValidationError):
        WindowConfig(function="row_number", alias="")
    with pytest.raises(ValidationError):
        WindowConfig(function="rank")


def test_window_config_rejects_bad_function():
    with pytest.raises(ValidationError):
        WindowConfig(function="sum", alias="x")


def test_window_config_rejects_offset_below_one():
    with pytest.raises(ValidationError):
        WindowConfig(function="lag", alias="p", offset=0, order_by=[{"field": "d"}])


def test_window_config_lag_needs_field_or_order():
    with pytest.raises(ValidationError):
        WindowConfig(function="lag", alias="p")


def test_window_config_rejects_empty_partition_name():
    with pytest.raises(ValidationError):
        WindowConfig(function="row_number", alias="rn", partition_by=["  "])


# ---------- validator（保存路径 422 前置） ----------

def _flow(nodes, edges) -> Flow:
    return Flow(id=1, name="w", nodes=nodes, edges=edges)


def test_validator_rejects_two_inputs():
    flow = _flow(
        [
            Node(id="c1", type="constant", config={"fields": ["v"], "rows": [{"v": 1}]}),
            Node(id="c2", type="constant", config={"fields": ["v"], "rows": [{"v": 2}]}),
            Node(id="w", type="window", config={
                "function": "row_number", "alias": "rn", "order_by": [{"field": "v"}],
            }),
        ],
        [
            Edge(id="e1", source="c1", target="w"),
            Edge(id="e2", source="c2", target="w"),
        ],
    )
    with pytest.raises(DslValidationError) as exc:
        validate(flow)
    assert "1 个输入端口" in str(exc.value)


def test_validator_rejects_bad_window_config():
    flow = _flow(
        [Node(id="w", type="window", config={"function": "row_number", "alias": ""})],
        [],
    )
    with pytest.raises(DslValidationError) as exc:
        validate(flow)
    assert "alias" in str(exc.value)


def test_validator_accepts_valid_window_config():
    flow = _flow(
        [Node(id="w", type="window", config={
            "function": "lag", "partition_by": ["product"],
            "order_by": [{"field": "date", "direction": "asc"}],
            "field": "sales", "alias": "prev_sales", "offset": 1, "default": None,
        })],
        [],
    )
    assert validate(flow)  # 不抛错


# ---------- 引擎完整流程 ----------

def test_window_through_engine_full_flow():
    """csv 数据 → 窗口函数（分区 TopN 编号）→ 输出。"""
    flow = _flow(
        [
            Node(id="c", type="csv_source", config={
                "csv_text": "product,sales\nA,10\nB,99\nA,30\nB,50\nA,20\n",
            }),
            Node(id="w", type="window", config={
                "function": "row_number", "partition_by": ["product"],
                "order_by": [{"field": "sales", "direction": "desc"}], "alias": "rn",
            }),
            Node(id="o", type="output", config={}),
        ],
        [
            Edge(id="e1", source="c", target="w"),
            Edge(id="e2", source="w", target="o"),
        ],
    )
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(flow)
    assert result.error is None, result.error
    rows = result.output["records"]
    assert rows[0] == {"product": "A", "sales": 10, "rn": 3}
    assert rows[1] == {"product": "B", "sales": 99, "rn": 1}


def test_window_through_engine_topn_with_limit():
    """分组 TopN 经典链路：row_number 分区编号 → filter rn <= 2。"""
    flow = _flow(
        [
            Node(id="c", type="csv_source", config={
                "csv_text": "product,sales\nA,10\nB,99\nA,30\nB,50\nA,20\n",
            }),
            Node(id="w", type="window", config={
                "function": "row_number", "partition_by": ["product"],
                "order_by": [{"field": "sales", "direction": "desc"}], "alias": "rn",
            }),
            Node(id="t", type="transform", config={
                "operation": "filter", "rules": [{"expr": "rn <= 2"}],
            }),
            Node(id="o", type="output", config={}),
        ],
        [
            Edge(id="e1", source="c", target="w"),
            Edge(id="e2", source="w", target="t"),
            Edge(id="e3", source="t", target="o"),
        ],
    )
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(flow)
    assert result.error is None, result.error
    rows = result.output["records"]
    assert len(rows) == 4  # A 取 2 + B 取 2
    assert all(r["rn"] <= 2 for r in rows)


def test_window_engine_unknown_field_error_captured():
    """运行期未知字段：错误被引擎捕获为可读 message（不 500）。"""
    flow = _flow(
        [
            Node(id="c", type="csv_source", config={"csv_text": "v\n1\n2\n"}),
            Node(id="w", type="window", config={
                "function": "row_number", "partition_by": ["ghost"], "alias": "rn",
            }),
            Node(id="o", type="output", config={}),
        ],
        [
            Edge(id="e1", source="c", target="w"),
            Edge(id="e2", source="w", target="o"),
        ],
    )
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(flow)
    assert result.error is not None
    assert "ghost" in result.error
    assert result.node_status["w"] == "error"


# ---------- API：保存非法配置 → 422 可读 ----------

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


def _window_dsl(config: dict) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据", "config": {"fields": ["product", "sales"], "rows": [{"product": "A", "sales": 10}]}},
            {"id": "n2", "type": "window", "label": "窗口函数", "config": config},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def test_api_save_valid_window_flow(client):
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "窗口流程", "description": "", "dsl": _window_dsl({
            "function": "row_number", "partition_by": ["product"],
            "order_by": [{"field": "sales", "direction": "desc"}], "alias": "rn",
        }),
    }, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    # 试运行：常量 → 窗口 → 输出
    r2 = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r2.status_code == 200, r2.text
    rec = r2.json()["output"]["records"][0]
    assert rec == {"product": "A", "sales": 10, "rn": 1}


def test_api_save_window_missing_alias_422(client):
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "坏窗口", "description": "", "dsl": _window_dsl({
            "function": "row_number", "partition_by": ["product"], "alias": "",
        }),
    }, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "alias" in r.json()["detail"]


def test_api_save_window_bad_function_422(client):
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "坏窗口2", "description": "", "dsl": _window_dsl({
            "function": "sum", "alias": "x",
        }),
    }, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "窗口函数节点" in r.json()["detail"]


def test_api_save_window_lag_offset_zero_422(client):
    token = _login(client)
    r = client.post("/api/flows", json={
        "name": "坏窗口3", "description": "", "dsl": _window_dsl({
            "function": "lag", "alias": "p", "offset": 0, "order_by": [{"field": "sales"}],
        }),
    }, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "offset" in r.json()["detail"]


def test_api_save_window_two_inputs_422(client):
    """窗口节点只支持 1 个输入端口：两条入边保存即被拒。"""
    token = _login(client)
    dsl = {
        "nodes": [
            {"id": "c1", "type": "constant", "config": {"fields": ["v"], "rows": [{"v": 1}]}},
            {"id": "c2", "type": "constant", "config": {"fields": ["v"], "rows": [{"v": 2}]}},
            {"id": "w", "type": "window", "config": {"function": "row_number", "alias": "rn", "order_by": [{"field": "v"}]}},
        ],
        "edges": [
            {"id": "e1", "source": "c1", "target": "w"},
            {"id": "e2", "source": "c2", "target": "w"},
        ],
    }
    r = client.post("/api/flows", json={"name": "双输入窗口", "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "输入端口" in r.json()["detail"]


# ---------- running_sum / running_avg / running_count ----------

def test_window_running_sum_basic():
    """基本累计求和：按 sales 升序排序，逐行累加（输出保持输入行序）。"""
    df = _df([
        {"id": 1, "sales": 10}, {"id": 2, "sales": 30},
        {"id": 3, "sales": 20}, {"id": 4, "sales": 50},
    ])
    out = execute_window(WindowConfig(
        function="running_sum", field="sales",
        order_by=[{"field": "sales", "direction": "asc"}], alias="cum_sum",
    ), df)
    # 输入行序不变
    assert [r["sales"] for r in out.records] == [10, 30, 20, 50]
    # 排序后: 10(idx0)→20(idx2)→30(idx1)→50(idx3); 累计: 10→30→60→110
    # 映射回输入行序: idx0=10, idx1=60, idx2=30, idx3=110
    assert [r["cum_sum"] for r in out.records] == [10.0, 60.0, 30.0, 110.0]


def test_window_running_sum_partition():
    """分区重置：每组独立累计。"""
    df = _df([
        {"product": "A", "sales": 10}, {"product": "B", "sales": 99},
        {"product": "A", "sales": 30}, {"product": "B", "sales": 50},
        {"product": "A", "sales": 20},
    ])
    out = execute_window(WindowConfig(
        function="running_sum", field="sales", partition_by=["product"],
        order_by=[{"field": "sales", "direction": "asc"}], alias="cum",
    ), df)
    # 行序 = 输入行序
    assert [r["sales"] for r in out.records] == [10, 99, 30, 50, 20]
    # A 排序: 10→20→30, 累计: 10→30→60; B 排序: 50→99, 累计: 50→149
    # 映射回输入行序: (A,10,10),(B,99,149),(A,30,60),(B,50,50),(A,20,30)
    assert [(r["product"], r["sales"], r["cum"]) for r in out.records] == [
        ("A", 10, 10.0), ("B", 99, 149.0), ("A", 30, 60.0), ("B", 50, 50.0), ("A", 20, 30.0),
    ]


def test_window_running_avg_basic():
    """基本累计平均：求和 / 计数。"""
    df = _df([
        {"id": 1, "v": 10}, {"id": 2, "v": 30},
        {"id": 3, "v": 20}, {"id": 4, "v": 50},
    ])
    out = execute_window(WindowConfig(
        function="running_avg", field="v",
        order_by=[{"field": "v", "direction": "asc"}], alias="avg",
    ), df)
    # 排序: 10→20→30→50; 累计平均: 10→15→20→27.5
    # 映射回输入行序: idx0=10, idx1=20, idx2=15, idx3=27.5
    assert [r["avg"] for r in out.records] == [10.0, 20.0, 15.0, 27.5]


def test_window_running_count_basic():
    """累计计数：等价于 row_number 但语义不同（按分区重置）。"""
    df = _df([
        {"product": "A", "v": 10}, {"product": "B", "v": 99},
        {"product": "A", "v": 30}, {"product": "B", "v": 50},
    ])
    out = execute_window(WindowConfig(
        function="running_count", field="v", partition_by=["product"],
        order_by=[{"field": "v", "direction": "asc"}], alias="cnt",
    ), df)
    # A 排序: 10→30, 计数: 1→2; B 排序: 50→99, 计数: 1→2
    # 映射回输入行序: (A,10,1),(B,99,2),(A,30,2),(B,50,1)
    assert [r["cnt"] for r in out.records] == [1, 2, 2, 1]


def test_window_running_sum_no_order_by_error():
    """缺少 order_by 报错。"""
    with pytest.raises(ValueError, match="order_by"):
        WindowConfig(function="running_sum", field="v", order_by=[], alias="x")


def test_window_running_sum_no_field_error():
    """缺少 field 报错。"""
    with pytest.raises(ValueError, match="field"):
        WindowConfig(function="running_sum", field="", order_by=[{"field": "v"}], alias="x")


def test_window_running_sum_with_null():
    """null 值跳过（不参与累计求和/平均），null 行输出当前累计值。"""
    df = _df([
        {"id": 1, "v": 10}, {"id": 2, "v": None},
        {"id": 3, "v": 20}, {"id": 4, "v": None},
    ])
    out = execute_window(WindowConfig(
        function="running_sum", field="v",
        order_by=[{"field": "v", "direction": "asc"}], alias="cum",
    ), df)
    # 排序: 10(idx0)→20(idx2)→None(idx1)→None(idx3) (None 恒排最后)
    # 累计: 10→30→30→30 (null 不参与累加但行仍输出当前累计值)
    assert [r["cum"] for r in out.records] == [10.0, 30.0, 30.0, 30.0]


def test_window_running_sum_empty_frame():
    """空帧行数为 0，field 需存在于 schema 中才能通过校验。"""
    from app.engine.dsl import ColumnSchema
    df = DataFrame(schema=[ColumnSchema(name="v", type="integer")], records=[])
    out = execute_window(WindowConfig(
        function="running_sum", field="v",
        order_by=[{"field": "v"}], alias="cum",
    ), df)
    assert len(out.records) == 0
    assert out.row_count == 0


def test_api_save_running_sum_flow(client):
    """API 保存 running_sum 流程：校验通过、试运行输出正确。"""
    token = _login(client)
    dsl = _window_dsl({
        "function": "running_sum", "field": "sales",
        "order_by": [{"field": "sales", "direction": "asc"}], "alias": "cum_sales",
    })
    r = client.post("/api/flows", json={"name": "累计销售", "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    # 试运行验证：常量 sales=10 → 累计求和 → cum_sales=10.0
    r2 = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r2.status_code == 200, r2.text
    rec = r2.json()["output"]["records"][0]
    assert rec["cum_sales"] == 10.0
    assert rec["sales"] == 10
