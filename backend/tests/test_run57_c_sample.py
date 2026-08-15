"""Run57-C 随机抽样 sample 操作测试。

覆盖（对照验收清单）：
- 固定 seed 两次结果一致（可复现，回归/测试场景）；
- 不固定 seed 每次随机（20 选 5 撞车概率约 1/15504，断言两次不同）；
- n/pct 边界：n=0 空、n=全量=全量、n>全量上限保护不报错；pct=0/100/小数 ceil；
- 空输入返回空；抽样结果行数 ≤ 请求值、id 均来自源数据；
- 非法参数：缺 n/pct、负数、pct>100 → pydantic ValidationError；
- 保存路径 422：validator 早拦截（DslValidationError → 上层 422 带 detail）；
- HTTP 层：创建含非法 sample 配置的流程 → 422；mock 流程 debug-run → 抽样生效；
- 与 map/filter 链式可用。
"""
from __future__ import annotations

import random

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import ColumnSchema, DataFrame, FilterRule, MapField, TransformConfig
from app.engine.nodes import execute_transform
from app.engine.validator import DslValidationError, validate


def _df(n: int = 20) -> DataFrame:
    return DataFrame.from_records([{"id": i, "v": i * 10} for i in range(n)])


def _sample(n: int | None = None, pct: float | None = None, seed: int | None = None) -> DataFrame:
    cfg = TransformConfig(operation="sample", n=n, pct=pct, seed=seed)
    return execute_transform(cfg, _df())


# ---------- 可复现性 ----------

def test_sample_fixed_seed_reproducible():
    """固定 seed：两次运行结果完全一致（含顺序）。"""
    a = _sample(n=5, seed=42)
    b = _sample(n=5, seed=42)
    assert [r["id"] for r in a.records] == [r["id"] for r in b.records]
    assert len(a.records) == 5


def test_sample_different_seed_differs():
    """不同 seed：结果不同（同一数据集 n=5，撞车概率 ~1/15504）。"""
    a = _sample(n=5, seed=1)
    b = _sample(n=5, seed=2)
    assert [r["id"] for r in a.records] != [r["id"] for r in b.records]


def test_sample_no_seed_random_each_time():
    """不固定 seed：每次随机（两次不同）。"""
    a = _sample(n=5)
    b = _sample(n=5)
    assert [r["id"] for r in a.records] != [r["id"] for r in b.records]


# ---------- n / pct 边界与上限保护 ----------

def test_sample_n_boundaries():
    assert _sample(n=0, seed=1).row_count == 0            # n=0 → 空
    assert _sample(n=20, seed=1).row_count == 20          # n=全量 → 全量
    assert _sample(n=999, seed=1).row_count == 20         # n>全量 → 上限保护按全量
    assert _sample(n=20, seed=1).records == _df().records  # 全量抽样 = 原样（顺序不变）


def test_sample_pct_ceil():
    assert _sample(pct=100, seed=1).row_count == 20       # pct=100 → 全量
    assert _sample(pct=0, seed=1).row_count == 0          # pct=0 → 空
    assert _sample(pct=10, seed=1).row_count == 2         # 20 行 10% → ceil(2.0)=2
    assert _sample(pct=1, seed=1).row_count == 1          # 20 行 1% → ceil(0.2)=1
    # 5 行 50% → ceil(2.5)=3（向上取整）
    small = DataFrame.from_records([{"id": i} for i in range(5)])
    out = execute_transform(TransformConfig(operation="sample", pct=50, seed=7), small)
    assert out.row_count == 3


def test_sample_result_subset_and_row_count():
    src = _df(20)
    for kw in ({"n": 7, "seed": 3}, {"pct": 25, "seed": 3}, {"n": 100, "seed": 3}):
        out = execute_transform(TransformConfig(operation="sample", **kw), src)
        assert out.row_count <= 20
        ids = {r["id"] for r in out.records}
        assert ids <= {r["id"] for r in src.records}
        assert len(ids) == out.row_count  # 无重复行


def test_sample_empty_input():
    empty = DataFrame.empty()
    out = execute_transform(TransformConfig(operation="sample", n=3, seed=1), empty)
    assert out.row_count == 0
    # 有 schema 无记录同样空
    out2 = execute_transform(
        TransformConfig(operation="sample", n=3, seed=1),
        DataFrame(schema=[ColumnSchema(name="id", type="number")], records=[]),
    )
    assert out2.row_count == 0


# ---------- 非法参数（pydantic 校验） ----------

def test_sample_config_requires_n_or_pct():
    with pytest.raises(ValidationError, match="至少一个"):
        TransformConfig(operation="sample")


def test_sample_config_rejects_negative_n():
    with pytest.raises(ValidationError, match="非负整数"):
        TransformConfig(operation="sample", n=-1, seed=1)


def test_sample_config_rejects_pct_out_of_range():
    with pytest.raises(ValidationError, match="0-100"):
        TransformConfig(operation="sample", pct=101, seed=1)
    with pytest.raises(ValidationError, match="0-100"):
        TransformConfig(operation="sample", pct=-0.5, seed=1)


def test_sample_config_rejects_non_int_n():
    with pytest.raises(ValidationError):
        TransformConfig.model_validate({"operation": "sample", "n": "abc", "seed": 1})


def test_sample_config_ok_with_either():
    TransformConfig(operation="sample", n=3)
    TransformConfig(operation="sample", pct=50)
    TransformConfig(operation="sample", n=3, pct=50, seed=42)  # 都填合法（n 优先）
    TransformConfig(operation="sample", n=0)  # n=0 合法（取 0 行）


# ---------- 保存路径 422（validator 早拦截） ----------

def _flow_with_sample(config: dict) -> Flow:
    return Flow(
        id=1,
        name="f",
        nodes=[
            Node(id="n1", type="start", config={}),
            Node(id="n2", type="transform", config=config),
            Node(id="n3", type="output", config={"fields": []}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
        ],
    )


def test_validate_rejects_missing_n_pct():
    with pytest.raises(DslValidationError, match="随机抽样"):
        validate(_flow_with_sample({"operation": "sample", "seed": 1}))


def test_validate_rejects_negative_n_and_pct_over_100():
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_sample({"operation": "sample", "n": -2}))
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_sample({"operation": "sample", "pct": 120}))


def test_validate_accepts_good_sample():
    validate(_flow_with_sample({"operation": "sample", "n": 5, "seed": 42}))
    validate(_flow_with_sample({"operation": "sample", "pct": 30}))


# ---------- HTTP 层（422 带 detail + mock 流程 debug-run） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run57c")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _admin(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    if r.json().get("must_change_password"):
        client.post(
            "/api/me/password",
            json={"old_password": "admin123", "new_password": "admin123"},
            headers={"Authorization": f"Bearer {token}"},
        )
        r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        token = r.json()["access_token"]
    return token


def test_http_create_flow_invalid_sample_422(client):
    """非法 sample 配置保存流程 → 422 带 detail（DSL 校验失败 + 中文原因）。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {"id": "n2", "type": "transform", "config": {"operation": "sample"}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "bad-sample", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "随机抽样" in r.json()["detail"]


def test_http_debug_run_sample_flow(client):
    """mock 数据源 + sample(n=5, seed=42) + output：debug-run 输出恰 5 行且来自源数据；
    同 seed 复跑结果一致（HTTP 层全链路可复现）。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "示例",
                "config": {
                    "datasource_id": None, "mock_rows": 20,
                    "mock_columns": [{"name": "id", "type": "number"}, {"name": "city", "type": "string"}],
                    "sql": "SELECT id, city FROM t", "params": {},
                },
            },
            {
                "id": "n2", "type": "transform", "label": "抽样",
                "config": {"operation": "sample", "n": 5, "seed": 42},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "sample-flow", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    def _debug() -> dict:
        resp = client.post(
            f"/api/flows/{flow_id}/debug-run",
            json={"params": {}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    first = _debug()
    out1 = first["outputs"]["n3"]["records"]
    assert len(out1) == 5  # n=5 精确行数
    # 源节点数据在 node_outputs（outputs 只含末端输出节点）
    src_ids = {r["id"] for r in first["node_outputs"]["n1"]["records"]}
    assert {r["id"] for r in out1} <= src_ids

    second = _debug()
    out2 = second["outputs"]["n3"]["records"]
    assert [r["id"] for r in out2] == [r["id"] for r in out1]  # 固定 seed 复现


def test_http_debug_run_sample_pct(client):
    """pct=10 的 20 行 mock → 恰 2 行（ceil），且行数 ≤ 请求值。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source",
                "config": {
                    "datasource_id": None, "mock_rows": 20,
                    "mock_columns": [{"name": "id", "type": "number"}],
                    "sql": "SELECT id FROM t", "params": {},
                },
            },
            {"id": "n2", "type": "transform", "config": {"operation": "sample", "pct": 10, "seed": 9}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "sample-pct-flow", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    resp = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()["outputs"]["n3"]["records"]
    assert len(out) == 2


# ---------- 与 map/filter 链式 ----------

def test_sample_chain_with_filter_and_map():
    df = DataFrame.from_records(
        [{"id": i, "amount": 100 + i * 10} for i in range(10)]
    )
    # filter 金额 > 150 → 4 行（160/170/180/190）→ sample n=3 seed=5 → 3 行全在过滤集内
    filtered = execute_transform(
        TransformConfig(operation="filter", rules=[{"expr": "amount > 150"}]), df
    )
    assert filtered.row_count == 4
    sampled = execute_transform(
        TransformConfig(operation="sample", n=3, seed=5), filtered
    )
    assert sampled.row_count == 3
    assert all(r["amount"] > 150 for r in sampled.records)
    # sample 后接 map：字段改名仍成立
    mapped = execute_transform(
        TransformConfig(operation="map", fields=[{"field": "id", "as": "row_id"}]), sampled
    )
    assert all("row_id" in r and "id" not in r for r in mapped.records)
    # 全链路引擎执行（mock → filter → sample → output）
    flow = Flow(
        id=7,
        name="chain",
        nodes=[
            Node(id="n1", type="sql_source", config={
                "datasource_id": None, "mock_rows": 20,
                "mock_columns": [{"name": "amount", "type": "number"}],
                "sql": "SELECT amount FROM t", "params": {},
            }),
            Node(id="n2", type="transform", config={"operation": "filter", "rules": [{"expr": "amount > 2000"}]}),
            Node(id="n3", type="transform", config={"operation": "sample", "n": 2, "seed": 11}),
            Node(id="n4", type="output", config={"fields": []}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
            Edge(id="e3", source="n3", target="n4"),
        ],
    )
    # mock 数据确定性（种子 = "flow_id:node_id"）：复算 amount 列，得出 filter 后精确行数
    mock_rng = random.Random("7:n1")
    gt = [mock_rng.randint(1, 9999) for _ in range(20)]
    gt = [a for a in gt if a > 2000]
    result = Engine(lambda ds_id: None).run(flow)  # mock 模式不连库
    assert result.error is None, result.error
    rows = result.outputs["n4"]["records"]  # output 节点输出为 dict（records/count）
    assert len(rows) == min(2, len(gt))  # n=2，但不超过过滤后行数（上限保护）
    assert all(r["amount"] > 2000 for r in rows)
