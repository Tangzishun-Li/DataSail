"""Run59-A pivot（行转列）/ unpivot（列转行）操作测试。

覆盖（对照验收清单）：
- pivot 基础聚合 sum（部门×月份汇总金额）；
- pivot 多分组（group_by 多字段）；
- pivot 空值处理（pivot_field 为 None 不产列不计入；value_field 为 None 不计入聚合；
  sum/count 缺失组合补 0，avg/min/max 缺失组合为 None）；
- pivot 各 agg 口径（sum/avg/count/min/max）；
- pivot 空输入返回空；
- unpivot 基础展开（id_fields 透传 + key/value 两列）；
- unpivot 多列保留（id_fields 多字段）；
- unpivot 自定义 key_name/value_name；
- unpivot 空输入返回空；
- 非法配置 422：pivot 缺 pivot_field/value_field、unpivot 缺 value_fields；
- 保存路径 422：validator 早拦截（DslValidationError → 上层 422 带 detail）；
- HTTP 层：mock 流程 debug-run pivot/unpivot 生效；
- pivot↔unpivot 互逆（宽表→长表→宽表还原）。
"""
from __future__ import annotations

from typing import Literal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import DataFrame, TransformConfig
from app.engine.nodes import execute_transform
from app.engine.validator import DslValidationError, validate


# ---------- 工具 ----------

def _pivot(
    group_by: list[str],
    pivot_field: str,
    value_field: str,
    agg: Literal["sum", "avg", "count", "min", "max"] = "sum",
    records: list[dict] | None = None,
) -> DataFrame:
    if records is None:
        records = [
            {"dept": "A", "month": "Jan", "amount": 100},
            {"dept": "A", "month": "Jan", "amount": 50},
            {"dept": "A", "month": "Feb", "amount": 200},
            {"dept": "B", "month": "Jan", "amount": 300},
        ]
    df = DataFrame.from_records(records)
    return execute_transform(
        TransformConfig(operation="pivot", group_by=group_by, pivot_field=pivot_field, value_field=value_field, agg=agg),
        df,
    )


def _unpivot(
    id_fields: list[str],
    value_fields: list[str],
    key_name: str = "variable",
    value_name: str = "value",
    records: list[dict] | None = None,
) -> DataFrame:
    if records is None:
        records = [
            {"id": 1, "q1": 10, "q2": 20, "q3": 30},
            {"id": 2, "q1": 40, "q2": 50, "q3": None},
        ]
    df = DataFrame.from_records(records)
    return execute_transform(
        TransformConfig(operation="unpivot", id_fields=id_fields, value_fields=value_fields, key_name=key_name, value_name=value_name),
        df,
    )


# ---------- pivot 基础聚合 ----------

def test_pivot_basic_sum():
    """部门×月份汇总金额：长表 4 行 → 宽表 2 行，动态列 Jan/Feb。"""
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="sum")
    by_dept = {r["dept"]: r for r in out.records}
    assert len(out.records) == 2
    assert set(by_dept) == {"A", "B"}
    assert by_dept["A"]["Jan"] == 150   # 100 + 50
    assert by_dept["A"]["Feb"] == 200
    assert by_dept["B"]["Jan"] == 300
    assert by_dept["B"]["Feb"] == 0     # 缺失组合补 0（sum 口径）
    cols = [c.name for c in out.schema]
    assert cols == ["dept", "Jan", "Feb"]


def test_pivot_multi_group_by():
    """多分组：group_by 两个字段，输出行 = 组合数。"""
    records = [
        {"dept": "A", "region": "east", "month": "Jan", "amount": 10},
        {"dept": "A", "region": "east", "month": "Feb", "amount": 20},
        {"dept": "A", "region": "west", "month": "Jan", "amount": 30},
        {"dept": "B", "region": "east", "month": "Feb", "amount": 40},
    ]
    out = _pivot(group_by=["dept", "region"], pivot_field="month", value_field="amount", records=records)
    rows = {(r["dept"], r["region"]): r for r in out.records}
    assert set(rows) == {("A", "east"), ("A", "west"), ("B", "east")}
    assert rows[("A", "east")]["Jan"] == 10
    assert rows[("A", "east")]["Feb"] == 20
    assert rows[("A", "west")]["Jan"] == 30
    assert rows[("A", "west")]["Feb"] == 0
    assert rows[("B", "east")]["Jan"] == 0
    assert rows[("B", "east")]["Feb"] == 40


def test_pivot_agg_variants():
    """各 agg 口径：sum/avg/count/min/max。"""
    records = [
        {"dept": "A", "month": "Jan", "amount": 10},
        {"dept": "A", "month": "Jan", "amount": 30},
        {"dept": "A", "month": "Feb", "amount": 7},
    ]
    # avg
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="avg", records=records)
    r = out.records[0]
    assert r["Jan"] == 20.0 and r["Feb"] == 7.0
    # count
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="count", records=records)
    assert out.records[0]["Jan"] == 2 and out.records[0]["Feb"] == 1
    # min / max
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="min", records=records)
    assert out.records[0]["Jan"] == 10 and out.records[0]["Feb"] == 7
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="max", records=records)
    assert out.records[0]["Jan"] == 30 and out.records[0]["Feb"] == 7


def test_pivot_null_handling():
    """空值处理：pivot_field None 不产列；value_field None 不计入；缺失组合按 agg 口径。"""
    records = [
        {"dept": "A", "month": "Jan", "amount": 100},
        {"dept": "A", "month": "Jan", "amount": None},   # value None：不计入
        {"dept": "A", "month": None, "amount": 500},     # pivot None：不产列
        {"dept": "B", "month": "Jan", "amount": None},   # 全 None → avg 为 None
    ]
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="sum", records=records)
    by_dept = {r["dept"]: r for r in out.records}
    assert by_dept["A"]["Jan"] == 100
    assert "None" not in [c.name for c in out.schema]
    # avg 口径：B/Jan 全 None → None
    out_avg = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="avg", records=records)
    assert out_avg.records[1]["Jan"] is None
    # count 口径：value None 不计入
    out_cnt = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", agg="count", records=records)
    assert out_cnt.records[0]["Jan"] == 1


def test_pivot_empty_input():
    out = _pivot(group_by=["dept"], pivot_field="month", value_field="amount", records=[])
    assert out.row_count == 0
    assert out.schema == []


def test_pivot_empty_group_by():
    """group_by 为空 = 全表单组（pivot 仍成立）。"""
    records = [
        {"month": "Jan", "amount": 100},
        {"month": "Jan", "amount": 50},
        {"month": "Feb", "amount": 200},
    ]
    out = _pivot(group_by=[], pivot_field="month", value_field="amount", records=records)
    assert len(out.records) == 1
    assert out.records[0]["Jan"] == 150 and out.records[0]["Feb"] == 200


# ---------- unpivot 基础展开 ----------

def test_unpivot_basic():
    """宽表 2 行 × 3 值列 → 长表 6 行；id 透传 + variable/value 两列。"""
    out = _unpivot(id_fields=["id"], value_fields=["q1", "q2", "q3"])
    assert len(out.records) == 6
    cols = [c.name for c in out.schema]
    assert cols == ["id", "variable", "value"]
    rows = {(r["id"], r["variable"]): r["value"] for r in out.records}
    assert rows == {
        (1, "q1"): 10, (1, "q2"): 20, (1, "q3"): 30,
        (2, "q1"): 40, (2, "q2"): 50, (2, "q3"): None,
    }


def test_unpivot_multi_id_fields():
    """多列保留：id_fields 多个字段全部透传。"""
    records = [
        {"id": 1, "name": "甲", "q1": 10, "q2": 20},
        {"id": 2, "name": "乙", "q1": 30, "q2": 40},
    ]
    out = _unpivot(id_fields=["id", "name"], value_fields=["q1", "q2"], records=records)
    assert len(out.records) == 4
    rows = {(r["id"], r["name"], r["variable"]): r["value"] for r in out.records}
    assert rows[(1, "甲", "q1")] == 10
    assert rows[(2, "乙", "q2")] == 40
    cols = [c.name for c in out.schema]
    assert cols == ["id", "name", "variable", "value"]


def test_unpivot_custom_names():
    """自定义 key_name/value_name。"""
    out = _unpivot(
        id_fields=["id"], value_fields=["q1", "q2"],
        key_name="月份", value_name="销量", records=[{"id": 1, "q1": 5, "q2": 6}],
    )
    assert out.records == [
        {"id": 1, "月份": "q1", "销量": 5},
        {"id": 1, "月份": "q2", "销量": 6},
    ]


def test_unpivot_empty_input():
    out = _unpivot(id_fields=["id"], value_fields=["q1", "q2"], records=[])
    assert out.row_count == 0
    assert out.schema == []


# ---------- 互逆：宽表 → 长表 → 宽表 ----------

def test_pivot_unpivot_roundtrip():
    """unpivot 后再 pivot 还原（sum 口径）：值/形状一致。"""
    wide = DataFrame.from_records([
        {"id": 1, "q1": 10, "q2": 20},
        {"id": 2, "q1": 30, "q2": 40},
    ])
    long = execute_transform(
        TransformConfig(operation="unpivot", id_fields=["id"], value_fields=["q1", "q2"]),
        wide,
    )
    assert long.row_count == 4
    back = execute_transform(
        TransformConfig(operation="pivot", group_by=["id"], pivot_field="variable", value_field="value", agg="sum"),
        long,
    )
    by_id = {r["id"]: r for r in back.records}
    assert by_id[1]["q1"] == 10 and by_id[1]["q2"] == 20
    assert by_id[2]["q1"] == 30 and by_id[2]["q2"] == 40


# ---------- 非法配置（pydantic 校验） ----------

def test_pivot_requires_pivot_field():
    with pytest.raises(ValidationError, match="pivot_field"):
        TransformConfig(operation="pivot", group_by=["dept"], value_field="amount")


def test_pivot_requires_value_field():
    with pytest.raises(ValidationError, match="value_field"):
        TransformConfig(operation="pivot", group_by=["dept"], pivot_field="month")


def test_pivot_requires_both():
    with pytest.raises(ValidationError, match="pivot_field"):
        TransformConfig(operation="pivot", group_by=["dept"])


def test_unpivot_requires_value_fields():
    with pytest.raises(ValidationError, match="value_fields"):
        TransformConfig(operation="unpivot", id_fields=["id"])


def test_unpivot_rejects_empty_key_value_names():
    with pytest.raises(ValidationError, match="key_name"):
        TransformConfig(operation="unpivot", id_fields=["id"], value_fields=["q1"], key_name="")
    with pytest.raises(ValidationError, match="value_name"):
        TransformConfig(operation="unpivot", id_fields=["id"], value_fields=["q1"], value_name="")


def test_pivot_unpivot_ok_configs():
    TransformConfig(operation="pivot", group_by=["dept"], pivot_field="month", value_field="amount")
    TransformConfig(operation="pivot", group_by=["dept"], pivot_field="month", value_field="amount", agg="count")
    TransformConfig(operation="unpivot", id_fields=["id"], value_fields=["q1", "q2"])
    TransformConfig(operation="unpivot", value_fields=["q1"])  # id_fields 可空


# ---------- 保存路径 422（validator 早拦截） ----------

def _flow_with_transform(config: dict) -> Flow:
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


def test_validate_rejects_pivot_missing_fields():
    with pytest.raises(DslValidationError, match="pivot"):
        validate(_flow_with_transform({"operation": "pivot", "group_by": ["dept"]}))
    with pytest.raises(DslValidationError, match="pivot"):
        validate(_flow_with_transform({"operation": "pivot", "group_by": ["dept"], "pivot_field": "month"}))


def test_validate_rejects_unpivot_missing_value_fields():
    with pytest.raises(DslValidationError, match="unpivot"):
        validate(_flow_with_transform({"operation": "unpivot", "id_fields": ["id"]}))


def test_validate_accepts_good_pivot_unpivot():
    validate(_flow_with_transform({"operation": "pivot", "group_by": ["dept"], "pivot_field": "month", "value_field": "amount"}))
    validate(_flow_with_transform({"operation": "unpivot", "id_fields": ["id"], "value_fields": ["q1", "q2"]}))


# ---------- HTTP 层（422 带 detail + mock 流程 debug-run） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run59a")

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


def test_http_create_flow_invalid_pivot_422(client):
    """非法 pivot 配置保存流程 → 422 带 detail（DSL 校验失败 + 中文原因）。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {"id": "n2", "type": "transform", "config": {"operation": "pivot", "group_by": ["dept"]}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "bad-pivot", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "pivot" in r.json()["detail"]


def test_http_create_flow_invalid_unpivot_422(client):
    """非法 unpivot 配置保存流程 → 422 带 detail。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {"id": "n2", "type": "transform", "config": {"operation": "unpivot", "id_fields": ["id"]}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "bad-unpivot", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "unpivot" in r.json()["detail"]


def test_http_debug_run_pivot_flow(client):
    """mock 数据源 + pivot + output：debug-run 输出宽表行列正确。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "示例",
                "config": {
                    "datasource_id": None, "mock_rows": 4,
                    "mock_columns": [
                        {"name": "dept", "type": "string"},
                        {"name": "month", "type": "string"},
                        {"name": "amount", "type": "number"},
                    ],
                    "sql": "SELECT dept, month, amount FROM sales", "params": {},
                },
            },
            {
                "id": "n2", "type": "transform", "label": "透视",
                "config": {"operation": "pivot", "group_by": ["dept"], "pivot_field": "month", "value_field": "amount", "agg": "sum"},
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
        json={"name": "pivot-flow", "description": "", "dsl": dsl},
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
    # mock 确定性（种子 = "flow_id:node_id"）：4 行，dept = dept_0..dept_3，month = month_0..month_3
    # pivot 后：4 个分组 × 4 个动态列 → 每行 1 个非零单元格（对角线）
    assert len(out) == 4
    assert {r["dept"] for r in out} == {f"dept_{i}" for i in range(4)}
    dyn_cols = [k for k in out[0].keys() if k != "dept"]
    assert set(dyn_cols) == {f"month_{i}" for i in range(4)}
    # 每行恰一个非零值（该分组当月金额），其余补 0
    for r in out:
        nonzero = [c for c in dyn_cols if r[c] != 0]
        assert len(nonzero) == 1


def test_http_debug_run_unpivot_flow(client):
    """mock 数据源 + unpivot + output：debug-run 输出长表行列正确。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "示例",
                "config": {
                    "datasource_id": None, "mock_rows": 2,
                    "mock_columns": [
                        {"name": "id", "type": "number"},
                        {"name": "q1", "type": "number"},
                        {"name": "q2", "type": "number"},
                    ],
                    "sql": "SELECT id, q1, q2 FROM q", "params": {},
                },
            },
            {
                "id": "n2", "type": "transform", "label": "逆透视",
                "config": {"operation": "unpivot", "id_fields": ["id"], "value_fields": ["q1", "q2"]},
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
        json={"name": "unpivot-flow", "description": "", "dsl": dsl},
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
    # 2 行 mock × 2 值列 → 4 行长表
    assert len(out) == 4
    assert all("id" in r and "variable" in r and "value" in r for r in out)
    assert {r["variable"] for r in out} == {"q1", "q2"}
