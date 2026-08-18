"""Run59-C 展开嵌套 flatten 操作测试。

覆盖（对照验收清单）：
- 基础嵌套展平：{user: {name}} + separator="." → {"user.name": "张三"}；
- 多层嵌套：{a: {b: {c: 1}}} → {"a.b.c": 1}；
- 数组 expand：{tags: [1,2]} → 两行 {tags: 1}, {tags: 2}；无数组字段复制到每行；
- 数组 json：{tags: [1,2]} → {"tags": "[1, 2]"}（单行）；
- 数组 index：{tags: [1,2]} → {"tags[0]": 1, "tags[1]": 2}（单行）；
- 数组元素为 dict 的 expand：继续递归展开内部键；
- 多数组 expand 按最长对齐、短数组缺位补 None；空数组展开为一行（键值为 None）；
- 空输入返回空；无嵌套直通（标量原样）；separator 自定义；
- 非法 separator（空白）→ pydantic ValidationError；保存路径 422 早拦截；
- HTTP 层：非法 flatten 配置保存 → 422；constant 源 + flatten 的 mock 流程 debug-run 生效；
- 与 map/filter 链式可用。
"""
from __future__ import annotations

import json as _json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import DataFrame, TransformConfig
from app.engine.nodes import execute_transform
from app.engine.validator import DslValidationError, validate


def _flat(cfg: dict, records: list[dict]) -> DataFrame:
    return execute_transform(TransformConfig(operation="flatten", **cfg), DataFrame.from_records(records))


# ---------- 基础嵌套展平 ----------

def test_flatten_basic_nested_dict():
    out = _flat({}, [{"user": {"name": "张三"}, "age": 25}])
    assert out.records == [{"user.name": "张三", "age": 25}]
    assert [c.name for c in out.schema] == ["user.name", "age"]


def test_flatten_multi_level_nesting():
    out = _flat({}, [{"a": {"b": {"c": 1}}}])
    assert out.records == [{"a.b.c": 1}]


def test_flatten_separator_custom():
    out = _flat({"flatten_separator": "__"}, [{"user": {"name": "张三"}}])
    assert out.records == [{"user__name": "张三"}]


def test_flatten_no_nesting_passthrough():
    out = _flat({}, [{"id": 1, "v": "x"}])
    assert out.records == [{"id": 1, "v": "x"}]
    # schema 类型保留（int → integer）
    assert [c.type for c in out.schema] == ["integer", "string"]


def test_flatten_empty_input():
    empty = DataFrame.empty()
    out = execute_transform(TransformConfig(operation="flatten"), empty)
    assert out.row_count == 0


def test_flatten_none_and_scalar_values():
    """嵌套内 null / 标量保留原值。"""
    out = _flat({}, [{"user": {"name": None, "age": 25}}])
    assert out.records == [{"user.name": None, "user.age": 25}]


# ---------- 数组 expand ----------

def test_flatten_array_expand_rows():
    out = _flat({}, [{"id": 1, "tags": [10, 20]}])
    assert out.records == [{"id": 1, "tags": 10}, {"id": 1, "tags": 20}]
    assert out.row_count == 2


def test_flatten_array_expand_copies_scalar_cols():
    """无数组字段复制到每行；数组与标量字段共存。"""
    out = _flat({}, [{"id": 1, "name": "x", "tags": ["a", "b", "c"]}])
    assert out.records == [
        {"id": 1, "name": "x", "tags": "a"},
        {"id": 1, "name": "x", "tags": "b"},
        {"id": 1, "name": "x", "tags": "c"},
    ]


def test_flatten_array_expand_dict_elements():
    """数组元素为 dict → 继续递归展开内部键。"""
    out = _flat({}, [{"items": [{"sku": "A", "qty": 1}, {"sku": "B", "qty": 2}]}])
    assert out.records == [
        {"items.sku": "A", "items.qty": 1},
        {"items.sku": "B", "items.qty": 2},
    ]


def test_flatten_array_expand_multiple_arrays_aligned():
    """多数组同时存在：按最长数组展开，短数组缺位补 None。"""
    out = _flat({}, [{"a": [1, 2, 3], "b": ["x"]}])
    assert out.records == [
        {"a": 1, "b": "x"},
        {"a": 2, "b": None},
        {"a": 3, "b": None},
    ]


def test_flatten_array_expand_empty_array():
    """空数组 expand → 单行（键值为 None），保证每行一致性。"""
    out = _flat({}, [{"id": 1, "tags": []}])
    assert out.records == [{"id": 1, "tags": None}]


# ---------- 数组 json ----------

def test_flatten_array_json_string():
    out = _flat({"flatten_arrays": "json"}, [{"id": 1, "tags": [1, 2]}])
    assert out.records == [{"id": 1, "tags": "[1, 2]"}]
    assert out.row_count == 1


def test_flatten_array_json_unicode_preserved():
    out = _flat({"flatten_arrays": "json"}, [{"tags": ["张三", "李四"]}])
    assert out.records == [{"tags": '["张三", "李四"]'}]


def test_flatten_array_json_with_nested_dict():
    out = _flat({"flatten_arrays": "json"}, [{"user": {"name": "张三"}, "tags": [1, 2]}])
    assert out.records == [{"user.name": "张三", "tags": "[1, 2]"}]


# ---------- 数组 index ----------

def test_flatten_array_index_columns():
    out = _flat({"flatten_arrays": "index"}, [{"id": 1, "tags": [1, 2]}])
    assert out.records == [{"id": 1, "tags[0]": 1, "tags[1]": 2}]
    assert out.row_count == 1


def test_flatten_array_index_nested():
    """index 模式嵌套 dict + 数组：列名层级与下标并存。"""
    out = _flat({"flatten_arrays": "index"}, [{"user": {"scores": [90, 95]}}])
    assert out.records == [{"user.scores[0]": 90, "user.scores[1]": 95}]


# ---------- 非法 separator（pydantic 校验） ----------

def test_flatten_config_rejects_blank_separator():
    with pytest.raises(ValidationError, match="非空"):
        TransformConfig(operation="flatten", flatten_separator="  ")


def test_flatten_config_accepts_defaults():
    TransformConfig(operation="flatten")
    TransformConfig(operation="flatten", flatten_separator=".", flatten_arrays="expand")
    TransformConfig(operation="flatten", flatten_separator="__", flatten_arrays="index")
    TransformConfig(operation="flatten", flatten_separator="__", flatten_arrays="json")


def test_flatten_rejects_unknown_array_mode():
    with pytest.raises(ValidationError):
        TransformConfig.model_validate({"operation": "flatten", "flatten_arrays": "explode"})


# ---------- 保存路径 422（validator 早拦截） ----------

def _flow_with_flatten(config: dict) -> Flow:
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


def test_validate_rejects_blank_separator():
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_flatten({"operation": "flatten", "flatten_separator": " "}))


def test_validate_accepts_good_flatten():
    validate(_flow_with_flatten({"operation": "flatten"}))
    validate(_flow_with_flatten({"operation": "flatten", "flatten_separator": "__", "flatten_arrays": "index"}))


# ---------- HTTP 层（422 带 detail + 全链路 debug-run） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run59c")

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


def test_http_create_flow_invalid_flatten_422(client):
    """非法 flatten 配置（separator 空白）保存流程 → 422 带 detail。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {}},
            {"id": "n2", "type": "transform", "config": {"operation": "flatten", "flatten_separator": " "}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "bad-flatten", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "展开嵌套" in r.json()["detail"]


def test_http_debug_run_flatten_expand(client):
    """constant 源（嵌套 JSON）+ flatten expand + output：debug-run 输出展平行。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "嵌套数据",
                "config": {
                    "fields": ["user", "tags"],
                    "rows": [{"user": {"name": "张三", "age": 25}, "tags": [1, 2]}],
                },
            },
            {"id": "n2", "type": "transform", "label": "展平", "config": {"operation": "flatten"}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "flatten-flow", "description": "", "dsl": dsl},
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
    # constant 节点直接持有嵌套 dict/list（无 JSON 字符串化），flatten expand 展开为两行
    assert len(out) == 2
    assert out[0] == {"user.name": "张三", "user.age": 25, "tags": 1}
    assert out[1] == {"user.name": "张三", "user.age": 25, "tags": 2}


def test_http_debug_run_flatten_index(client):
    """constant 源 + flatten index：单行 + 下标列名。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant",
                "config": {"fields": ["tags"], "rows": [{"tags": [1, 2]}]},
            },
            {"id": "n2", "type": "transform", "config": {"operation": "flatten", "flatten_arrays": "index"}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "flatten-index-flow", "description": "", "dsl": dsl},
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
    assert out == [{"tags[0]": 1, "tags[1]": 2}]


def test_http_debug_run_flatten_json(client):
    """constant 源 + flatten json：数组保留为 JSON 字符串。"""
    token = _admin(client)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant",
                "config": {"fields": ["tags"], "rows": [{"tags": [1, 2]}]},
            },
            {"id": "n2", "type": "transform", "config": {"operation": "flatten", "flatten_arrays": "json"}},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post(
        "/api/flows",
        json={"name": "flatten-json-flow", "description": "", "dsl": dsl},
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
    assert out == [{"tags": "[1, 2]"}]


# ---------- 与 map/filter 链式 ----------

def test_flatten_chain_with_filter_and_map():
    df = DataFrame.from_records(
        [{"id": i, "user": {"name": f"u{i}", "age": 20 + i}, "tags": [i, i + 1]} for i in range(3)]
    )
    # flatten expand → 每行 2 行 = 6 行
    flattened = execute_transform(TransformConfig(operation="flatten"), df)
    assert flattened.row_count == 6
    assert all("user.name" in r and "user.age" in r and "tags" in r for r in flattened.records)
    # filter tags > 0 → 只留 tags∈{1,2,3} 的 5 行（0 被滤掉）
    # 注意：展平后带点号的列名（user.age）在 filter/compute 表达式里无法直接用
    # 裸标识符引用（safe_eval 禁止 Attribute 访问，{{模板}} 也只匹配裸标识符），
    # 这是既有引擎限制；链式测试用无点号列名 tags 验证 filter 链路。
    filtered = execute_transform(
        TransformConfig(operation="filter", rules=[{"expr": "tags > 0"}]), flattened
    )
    assert filtered.row_count == 5
    # map 改名
    mapped = execute_transform(
        TransformConfig(operation="map", fields=[{"field": "user.name", "as": "uname"}]), filtered
    )
    assert all("uname" in r and "user.name" not in r for r in mapped.records)

    # 全链路引擎执行（constant → flatten → output）
    flow = Flow(
        id=9,
        name="chain",
        nodes=[
            Node(id="n1", type="constant", config={
                "fields": ["user"],
                "rows": [{"user": {"name": "张三", "age": 25}}],
            }),
            Node(id="n2", type="transform", config={"operation": "flatten"}),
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
    assert rows == [{"user.name": "张三", "user.age": 25}]
