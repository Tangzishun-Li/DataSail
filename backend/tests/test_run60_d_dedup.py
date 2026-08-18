"""Run60-D dedup 保留策略 first/last + 排序字段测试。

覆盖（对照验收清单）：
- first（默认）：保留每组首行、输出保持输入序（原行为不变，回归）；
- last 无 order_by：保留每组最后一次出现（输入序尾行）；
- last + order_by asc：先排序再保留每组最后一行（= 排序后取首行的反向）；
- last + order_by desc / 多字段：排序正确性（None 恒排最后、多键按序生效）；
- last 输出顺序 = 排序后组序；first 忽略 dedup_order_by；
- 空 dedup_on（整行去重）在 last 策略下同样成立；
- DSL 层：dedup_strategy 非法值 → ValidationError；default first 向后兼容；
- 保存路径 422：validator 早拦截（DslValidationError → 上层 422 带 detail）；
- HTTP 层：mock 流程 debug-run → last+order_by 保留尾行生效。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.engine import Edge, Engine, Flow, Node
from app.engine.dsl import DataFrame, TransformConfig
from app.engine.nodes import execute_transform
from app.engine.validator import DslValidationError, validate


def _df() -> DataFrame:
    """id 为去重键；score 排序依据；seq 唯一（区分首尾）。"""
    return DataFrame.from_records(
        [
            {"id": "a", "score": 3, "seq": 1},
            {"id": "b", "score": 9, "seq": 2},
            {"id": "a", "score": 7, "seq": 3},
            {"id": "c", "score": 5, "seq": 4},
            {"id": "a", "score": 1, "seq": 5},
            {"id": "b", "score": 4, "seq": 6},
        ]
    )


def _dedup(cfg: dict, df: DataFrame | None = None) -> DataFrame:
    return execute_transform(
        TransformConfig(operation="dedup", dedup_on=["id"], **cfg), df or _df()
    )


# ---------- first（默认/回归） ----------

def test_dedup_first_default_keeps_input_order():
    out = _dedup({})
    assert [r["seq"] for r in out.records] == [1, 2, 4]  # 各组首行


def test_dedup_first_ignores_order_by():
    """first 策略显式给 order_by 也不影响（忽略）。"""
    out = _dedup({"dedup_strategy": "first", "dedup_order_by": [{"field": "score", "order": "desc"}]})
    assert [r["seq"] for r in out.records] == [1, 2, 4]


# ---------- last 无 order_by ----------

def test_dedup_last_keeps_last_occurrence_in_input_order():
    out = _dedup({"dedup_strategy": "last"})
    # a 最后出现 seq=5；b 最后 seq=6；c seq=4 —— 按输入序反向扫描的组序
    assert [r["seq"] for r in out.records] == [5, 6, 4]


# ---------- last + order_by 排序正确性 ----------

def test_dedup_last_with_order_by_asc():
    """先按 score 升序排：a(1,5) a(3,1) b(4,6) c(5,4) a(7,3) b(9,2)；
    每组最后一行 = a 最高分 seq=3、b 最高分 seq=2、c seq=4 → 组序 [a,b,c]。
    （升序排序后取尾行 = 每组 score 最大的行）"""
    out = _dedup({"dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "asc"}]})
    assert [r["seq"] for r in out.records] == [3, 2, 4]


def test_dedup_last_with_order_by_desc():
    """score 降序：b(9,2) a(7,3) c(5,4) b(4,6) a(3,1) a(1,5)；
    每组最后一行 = score 最小的行（a→seq5、b→seq6、c→seq4），
    输出按排序后首见序 [b, a, c] → [6, 5, 4]。"""
    out = _dedup({"dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "desc"}]})
    assert [r["seq"] for r in out.records] == [6, 5, 4]


def test_dedup_last_multi_field_order_by():
    """多字段排序：先 score 升序，再 seq 升序打破并列。"""
    df = DataFrame.from_records(
        [
            {"id": "a", "score": 5, "seq": 1},
            {"id": "a", "score": 5, "seq": 2},
            {"id": "b", "score": 8, "seq": 3},
            {"id": "b", "score": 8, "seq": 4},
        ]
    )
    out = _dedup(
        {"dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "asc"}, {"field": "seq", "order": "asc"}]},
        df,
    )
    # a 组排序后 (5,1)(5,2) 尾行 seq=2；b 组 (8,3)(8,4) 尾行 seq=4
    assert [r["seq"] for r in out.records] == [2, 4]


def test_dedup_last_none_sorts_last():
    """None 恒排最后（与 sort 节点同口径）：空 score 行成为组内尾行。"""
    df = DataFrame.from_records(
        [
            {"id": "a", "score": 1, "seq": 1},
            {"id": "a", "score": None, "seq": 2},
            {"id": "b", "score": None, "seq": 3},
        ]
    )
    out = _dedup({"dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "asc"}]}, df)
    # a 组 None 排最后 → 保留 seq=2；b 组保留 seq=3
    assert [r["seq"] for r in out.records] == [2, 3]


def test_dedup_last_empty_dedup_on_whole_row():
    """dedup_on 留空 = 整行去重（last 同样成立，无重复即原样）。"""
    df = DataFrame.from_records(
        [{"a": 1, "b": "x"}, {"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
    )
    out = execute_transform(
        TransformConfig(operation="dedup", dedup_strategy="last"), df
    )
    assert out.row_count == 2
    assert out.records[0] == {"a": 1, "b": "x"}
    assert out.records[1] == {"a": 2, "b": "y"}


def test_dedup_last_empty_input():
    out = execute_transform(
        TransformConfig(operation="dedup", dedup_strategy="last", dedup_order_by=[{"field": "x"}]),
        DataFrame.empty(),
    )
    assert out.row_count == 0


# ---------- DSL 校验 ----------

def test_dedup_strategy_invalid_rejected():
    with pytest.raises(ValidationError, match="dedup_strategy"):
        TransformConfig.model_validate(
            {"operation": "dedup", "dedup_strategy": "middle"}
        )


def test_dedup_strategy_default_first_backward_compat():
    """旧配置（无策略字段）解析为 first，且与旧行为一致。"""
    cfg = TransformConfig.model_validate({"operation": "dedup", "dedup_on": ["id"]})
    assert cfg.dedup_strategy == "first"
    assert cfg.dedup_order_by == []
    out = execute_transform(cfg, _df())
    assert [r["seq"] for r in out.records] == [1, 2, 4]


def test_dedup_order_by_bad_shape_rejected():
    with pytest.raises(ValidationError):
        TransformConfig.model_validate(
            {"operation": "dedup", "dedup_order_by": [{"field": 123}]}
        )


# ---------- 保存路径 422（validator 早拦截） ----------

def _flow_with_dedup(config: dict) -> Flow:
    return Flow(
        id=1,
        name="f",
        nodes=[
            Node(id="n1", type="start", config={}),
            Node(id="n2", type="transform", config={"operation": "dedup", **config}),
            Node(id="n3", type="output", config={"fields": []}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
        ],
    )


def test_validate_rejects_bad_strategy():
    with pytest.raises(DslValidationError, match="配置无效"):
        validate(_flow_with_dedup({"dedup_strategy": "middle"}))


def test_validate_accepts_first_and_last():
    validate(_flow_with_dedup({"dedup_strategy": "first", "dedup_on": ["id"]}))
    validate(_flow_with_dedup(
        {"dedup_strategy": "last", "dedup_on": ["id"], "dedup_order_by": [{"field": "score", "order": "desc"}]}
    ))


# ---------- 与 sort 链等价性 ----------

def test_dedup_last_equals_reverse_sort_then_dedup_first():
    """last + order_by asc 的每组保留行 ≡ sort(desc) → dedup(first) 链：
    升序排序后取尾行 = 降序排序后取首行（每组最大值）。
    组序因排序方向不同而不同（asc 首见 a、desc 首见 b），按 id 对齐比较。"""
    direct = _dedup({"dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "asc"}]})
    chained = execute_transform(
        TransformConfig(operation="dedup", dedup_on=["id"]),
        execute_transform(
            TransformConfig(operation="sort", sort_by=[{"field": "score", "order": "desc"}]),
            _df(),
        ),
    )
    key = lambda r: r["id"]
    assert sorted(direct.records, key=key) == sorted(chained.records, key=key)


def test_dedup_last_order_asc_keeps_group_max():
    """语义验证：last + order_by(asc) = 每组 score 最大的行。"""
    out = _dedup({"dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "asc"}]})
    by_id = {}
    for rec in _df().records:
        by_id.setdefault(rec["id"], []).append(rec)
    for rec in out.records:
        assert rec["score"] == max(r["score"] for r in by_id[rec["id"]])


# ---------- HTTP 层（mock 流程 debug-run） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-run60d")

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


def _mock_flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "示例",
                "config": {
                    "datasource_id": None, "mock_rows": 12,
                    "mock_columns": [
                        {"name": "user_id", "type": "number"},
                        {"name": "score", "type": "number"},
                    ],
                    "sql": "SELECT user_id, score FROM t", "params": {},
                },
            },
            {
                "id": "n2", "type": "transform", "label": "去重",
                "config": {
                    "operation": "dedup", "dedup_on": ["user_id"],
                    "dedup_strategy": "last", "dedup_order_by": [{"field": "score", "order": "asc"}],
                },
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def test_http_debug_run_dedup_last_order_by(client):
    """mock 12 行（user_id 重复）→ dedup last + score asc：每个 user_id 保留
    score 最大的行，行数 = 去重后唯一 user_id 数。"""
    token = _admin(client)
    r = client.post(
        "/api/flows",
        json={"name": "dedup-last-flow", "description": "", "dsl": _mock_flow_dsl()},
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
    body = resp.json()
    out = body["outputs"]["n3"]["records"]
    src = body["node_outputs"]["n1"]["records"]
    assert len(out) == len({r["user_id"] for r in src})  # 每 user_id 恰一行
    # 每组保留的行的 score 是该组最大 score（升序排序后取尾行）
    best = {}
    for rec in src:
        key = rec["user_id"]
        if key not in best or rec["score"] > best[key]["score"]:
            best[key] = rec
    assert sorted(out, key=lambda r: r["user_id"]) == sorted(best.values(), key=lambda r: r["user_id"])


def test_http_create_flow_invalid_dedup_strategy_422(client):
    """非法 dedup_strategy 保存流程 → 422 带 detail。"""
    token = _admin(client)
    dsl = _mock_flow_dsl()
    dsl["nodes"][1]["config"]["dedup_strategy"] = "middle"
    r = client.post(
        "/api/flows",
        json={"name": "bad-dedup", "description": "", "dsl": dsl},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "配置无效" in r.json()["detail"]
