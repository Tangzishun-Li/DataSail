"""Run60-B transform fill 空值填充操作测试。

覆盖（对照验收清单）：
- value 常量填充：数值常量 / 字符串常量 / None 跳过 / 非空值不受影响；
- ffill 前值填充：连续空沿用最近非空值，开头连续空保持 None，空值之间穿插非空；
- bfill 后值填充：连续空沿用之后最近非空值，结尾连续空保持 None；
- mean 均值填充：数值列均值（round 6），全空列保持 None，混合列只统计数值部分；
- median 中位数填充：奇数个取中间值、偶数个取中间两数均值，全空列保持 None；
- 多列混合：同一 fill 节点不同列不同策略互不影响；
- 未声明列原样保留 / 字段不存在跳过 / 空输入返回空帧；
- 行序不变（原地填充不排序）；
- DSL 校验：fill 无 fill_fields → ValidationError；空白 field → ValidationError；
  fill 与 flatten/其它 operation 并存合法；未知策略拒绝；
- 保存路径 422 早拦截 + HTTP 层 debug-run 全链路（constant 源含空值）。

与 coalesce/ifnull（表达式级单值）不同：fill 是整列级操作。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import DataFrame, FillSpec, TransformConfig
from app.engine.nodes import execute_transform
from app.engine.validator import DslValidationError, validate


def _fill(cfg: dict, records: list[dict]) -> DataFrame:
    return execute_transform(TransformConfig(operation="fill", **cfg), DataFrame.from_records(records))


# ---------- value 常量填充 ----------

def test_fill_value_numeric():
    out = _fill({"fill_fields": [{"field": "amount", "strategy": "value", "value": 0}]},
                [{"id": 1, "amount": None}, {"id": 2, "amount": 10}, {"id": 3, "amount": None}])
    assert out.records == [{"id": 1, "amount": 0}, {"id": 2, "amount": 10}, {"id": 3, "amount": 0}]
    # 非空值不受影响；行序保持
    assert [r["id"] for r in out.records] == [1, 2, 3]


def test_fill_value_string():
    out = _fill({"fill_fields": [{"field": "name", "strategy": "value", "value": "未知"}]},
                [{"name": None}, {"name": "张三"}])
    assert out.records == [{"name": "未知"}, {"name": "张三"}]


def test_fill_value_none_skips():
    """value=None 视为不填充（填充常量 None 无意义）。"""
    out = _fill({"fill_fields": [{"field": "a", "strategy": "value", "value": None}]},
                [{"a": None}, {"a": 1}])
    assert out.records == [{"a": None}, {"a": 1}]


def test_fill_value_multiple_columns():
    out = _fill({"fill_fields": [
        {"field": "a", "strategy": "value", "value": 0},
        {"field": "b", "strategy": "value", "value": "x"},
    ]}, [{"a": None, "b": None}, {"a": 5, "b": "y"}])
    assert out.records == [{"a": 0, "b": "x"}, {"a": 5, "b": "y"}]


# ---------- ffill 前值填充 ----------

def test_fill_ffill_basic():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "ffill"}]},
                [{"id": 1, "v": 1}, {"id": 2, "v": None}, {"id": 3, "v": None}, {"id": 4, "v": 4}])
    assert out.records == [{"id": 1, "v": 1}, {"id": 2, "v": 1}, {"id": 3, "v": 1}, {"id": 4, "v": 4}]


def test_fill_ffill_leading_none_kept():
    """开头连续空保持 None（无前值可沿）。"""
    out = _fill({"fill_fields": [{"field": "v", "strategy": "ffill"}]},
                [{"v": None}, {"v": None}, {"v": 3}, {"v": None}])
    assert out.records == [{"v": None}, {"v": None}, {"v": 3}, {"v": 3}]


def test_fill_ffill_mixed_gaps():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "ffill"}]},
                [{"v": 10}, {"v": None}, {"v": None}, {"v": 40}, {"v": None}, {"v": 60}])
    assert out.records == [{"v": 10}, {"v": 10}, {"v": 10}, {"v": 40}, {"v": 40}, {"v": 60}]


# ---------- bfill 后值填充 ----------

def test_fill_bfill_basic():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "bfill"}]},
                [{"id": 1, "v": None}, {"id": 2, "v": None}, {"id": 3, "v": 30}, {"id": 4, "v": 40}])
    assert out.records == [{"id": 1, "v": 30}, {"id": 2, "v": 30}, {"id": 3, "v": 30}, {"id": 4, "v": 40}]


def test_fill_bfill_trailing_none_kept():
    """结尾连续空保持 None（无后值可沿）。"""
    out = _fill({"fill_fields": [{"field": "v", "strategy": "bfill"}]},
                [{"v": 1}, {"v": None}, {"v": 3}, {"v": None}, {"v": None}])
    assert out.records == [{"v": 1}, {"v": 3}, {"v": 3}, {"v": None}, {"v": None}]


# ---------- mean 均值填充 ----------

def test_fill_mean_numeric():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "mean"}]},
                [{"v": 10}, {"v": None}, {"v": 20}, {"v": None}, {"v": 30}])
    # 均值 = (10+20+30)/3 = 20
    assert out.records == [{"v": 10}, {"v": 20}, {"v": 20}, {"v": 20}, {"v": 30}]


def test_fill_mean_round_6():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "mean"}]},
                [{"v": 1}, {"v": None}, {"v": 2}])
    # 均值 = 1.5
    assert out.records == [{"v": 1}, {"v": 1.5}, {"v": 2}]


def test_fill_mean_all_null_kept():
    """全空列无统计值，保持 None。"""
    out = _fill({"fill_fields": [{"field": "v", "strategy": "mean"}]},
                [{"v": None}, {"v": None}])
    assert out.records == [{"v": None}, {"v": None}]


def test_fill_mean_mixed_types_numeric_only():
    """混合列（数值 + 字符串）只统计数值部分。"""
    out = _fill({"fill_fields": [{"field": "v", "strategy": "mean"}]},
                [{"v": 10}, {"v": "abc"}, {"v": None}, {"v": 20}])
    # 只统计 10 和 20 → 均值 15
    assert out.records == [{"v": 10}, {"v": "abc"}, {"v": 15}, {"v": 20}]


def test_fill_mean_non_numeric_all_kept():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "mean"}]},
                [{"v": "a"}, {"v": None}, {"v": "b"}])
    assert out.records == [{"v": "a"}, {"v": None}, {"v": "b"}]


# ---------- median 中位数填充 ----------

def test_fill_median_odd():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "median"}]},
                [{"v": 30}, {"v": None}, {"v": 10}, {"v": None}, {"v": 20}])
    # 排序 [10,20,30] → 中位数 20
    assert out.records == [{"v": 30}, {"v": 20}, {"v": 10}, {"v": 20}, {"v": 20}]


def test_fill_median_even():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "median"}]},
                [{"v": 10}, {"v": None}, {"v": 40}, {"v": None}, {"v": 30}, {"v": 20}])
    # 排序 [10,20,30,40] → 中位数 (20+30)/2 = 25
    assert out.records == [{"v": 10}, {"v": 25}, {"v": 40}, {"v": 25}, {"v": 30}, {"v": 20}]


def test_fill_median_all_null_kept():
    out = _fill({"fill_fields": [{"field": "v", "strategy": "median"}]},
                [{"v": None}, {"v": None}])
    assert out.records == [{"v": None}, {"v": None}]


# ---------- 多列混合 / 未声明列 / 字段缺失 / 空输入 ----------

def test_fill_mixed_strategies_independent():
    """同一 fill 节点：a 用 ffill、b 用 value，互不影响。"""
    out = _fill({"fill_fields": [
        {"field": "a", "strategy": "ffill"},
        {"field": "b", "strategy": "value", "value": 0},
    ]}, [{"a": None, "b": None}, {"a": 1, "b": None}, {"a": None, "b": 5}])
    assert out.records == [{"a": None, "b": 0}, {"a": 1, "b": 0}, {"a": 1, "b": 5}]


def test_fill_undeclared_columns_passthrough():
    out = _fill({"fill_fields": [{"field": "a", "strategy": "value", "value": 0}]},
                [{"a": None, "b": None, "c": "keep"}])
    assert out.records == [{"a": 0, "b": None, "c": "keep"}]


def test_fill_missing_field_skipped():
    """fill_fields 里声明了不存在的列 → 跳过不报错。"""
    out = _fill({"fill_fields": [{"field": "ghost", "strategy": "value", "value": 0}]},
                [{"a": None}])
    assert out.records == [{"a": None}]


def test_fill_empty_input():
    empty = DataFrame.empty()
    out = execute_transform(
        TransformConfig(operation="fill", fill_fields=[{"field": "a", "strategy": "value", "value": 0}]),
        empty,
    )
    assert out.row_count == 0


def test_fill_no_fill_fields_returns_df():
    """fill_fields 为空时（绕过 DSL 校验的防御路径）原样返回。"""
    df = DataFrame.from_records([{"a": None}])
    # model_validate 同样会拒绝空 fill_fields——直接用原始对象路径构造
    # （防御路径在 execute_transform 层：空列表直接返回原帧）
    cfg = TransformConfig.model_construct(operation="fill", fill_fields=[])
    out = execute_transform(cfg, df)
    assert out.records == [{"a": None}]


# ---------- DSL 校验（pydantic） ----------

def test_fill_config_requires_at_least_one_field():
    with pytest.raises(ValidationError, match="至少提供一个字段"):
        TransformConfig(operation="fill")


def test_fill_config_rejects_blank_field():
    with pytest.raises(ValidationError, match="字段名"):
        TransformConfig(operation="fill", fill_fields=[{"field": "  ", "strategy": "value", "value": 0}])


def test_fill_config_rejects_unknown_strategy():
    with pytest.raises(ValidationError):
        TransformConfig.model_validate({
            "operation": "fill",
            "fill_fields": [{"field": "a", "strategy": "interpolate"}],
        })


def test_fill_config_accepts_all_strategies():
    for s in ("value", "ffill", "bfill", "mean", "median"):
        TransformConfig(operation="fill", fill_fields=[{"field": "a", "strategy": s, "value": 0 if s == "value" else None}])


def test_fill_config_accepts_multiple_fields():
    TransformConfig(operation="fill", fill_fields=[
        {"field": "a", "strategy": "ffill"},
        {"field": "b", "strategy": "median"},
    ])


# ---------- 保存路径 422（validator 早拦截） ----------

def _flow_with_fill(config: dict) -> Flow:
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


def test_validate_rejects_fill_without_fields():
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_fill({"operation": "fill"}))


def test_validate_accepts_good_fill():
    validate(_flow_with_fill({"operation": "fill", "fill_fields": [{"field": "a", "strategy": "ffill"}]}))
    validate(_flow_with_fill({"operation": "fill", "fill_fields": [{"field": "a", "strategy": "value", "value": 0}]}))


# ---------- 引擎全链路（constant 源含空值 → fill → output） ----------

def test_engine_full_chain_fill():
    flow = Flow(
        id=9,
        name="fill-chain",
        nodes=[
            Node(id="n1", type="constant", config={
                "fields": ["id", "amount", "name"],
                "rows": [
                    {"id": 1, "amount": None, "name": "张三"},
                    {"id": 2, "amount": 10, "name": None},
                    {"id": 3, "amount": None, "name": "王五"},
                    {"id": 4, "amount": 30, "name": None},
                ],
            }),
            Node(id="n2", type="transform", config={
                "operation": "fill",
                "fill_fields": [
                    {"field": "amount", "strategy": "ffill"},
                    {"field": "name", "strategy": "value", "value": "未知"},
                ],
            }),
            Node(id="n3", type="output", config={"fields": []}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
        ],
    )
    result = Engine(lambda ds_id: None).run(flow)
    assert result.error is None, result.error
    rows = result.outputs["n3"]["records"]
    assert rows == [
        {"id": 1, "amount": None, "name": "张三"},
        {"id": 2, "amount": 10, "name": "未知"},
        {"id": 3, "amount": 10, "name": "王五"},
        {"id": 4, "amount": 30, "name": "未知"},
    ]


# ---------- HTTP 层（422 带 detail + 全链路 debug-run） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run60b")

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


def test_http_create_flow_invalid_fill_422(client):
    """非法 fill 配置（无 fill_fields）保存流程 → 422 带 detail。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {"id": "n2", "type": "transform", "config": {"operation": "fill"}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "bad-fill", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "空值填充" in r.json()["detail"]


def test_http_debug_run_fill_mixed(client):
    """constant 源（含空值）+ fill 混合策略 + output：debug-run 输出填充后行。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "销售数据",
                "config": {
                    "fields": ["id", "amount", "region"],
                    "rows": [
                        {"id": 1, "amount": None, "region": "华东"},
                        {"id": 2, "amount": 100, "region": None},
                        {"id": 3, "amount": None, "region": "华北"},
                        {"id": 4, "amount": 300, "region": None},
                    ],
                },
            },
            {
                "id": "n2", "type": "transform", "label": "填充",
                "config": {
                    "operation": "fill",
                    "fill_fields": [
                        {"field": "amount", "strategy": "ffill"},
                        {"field": "region", "strategy": "value", "value": "未知"},
                    ],
                },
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
        json={"name": "fill-flow", "description": "", "dsl": dsl},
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
    assert out == [
        {"id": 1, "amount": None, "region": "华东"},
        {"id": 2, "amount": 100, "region": "未知"},
        {"id": 3, "amount": 100, "region": "华北"},
        {"id": 4, "amount": 300, "region": "未知"},
    ]
