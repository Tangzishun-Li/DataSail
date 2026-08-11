"""B5 子流程节点：DSL 校验（防环/存在性）+ 引擎执行（输出帧透传/入参注入）。

背景：任务 t_c16a1034 名义 done 实际零实现（全仓 grep subflow 零命中）。
本测试覆盖验收清单的 5 类场景：
  1. 子流程正常执行（输出帧透传）
  2. 目标流程不存在 → 422（build_flow_model 校验 / 引擎运行期兜底）
  3. 自引用 → 422
  4. 两层环 → 422
  5. 深链正常（A→B→C）
外加：入参帧注入（父流程数据流入子流程开始节点）、运行期防环兜底、API 全链路。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine
from app.engine.dsl import Edge, Flow, Node, NodeType
from app.engine.engine import RunResult
from app.engine.validator import DslValidationError, check_subflow_cycles
from app.runner import build_flow_model


def _node(nid: str, ntype: NodeType, config: dict | None = None, label: str = "") -> Node:
    return Node(id=nid, type=ntype, config=config or {}, label=label or ntype)


def _edge(eid: str, source: str, target: str) -> Edge:
    return Edge(id=eid, source=source, target=target)


def _flow(flow_id: int, name: str, nodes: list[Node], edges: list[Edge]) -> Flow:
    return Flow(id=flow_id, name=name, nodes=nodes, edges=edges)


def _simple_flow(flow_id: int, name: str, subflow_target: int | None = None) -> Flow:
    """start → (subflow →) output 的最小流程。"""
    nodes = [_node("n1", "start", {"params": []})]
    edges = []
    if subflow_target is not None:
        nodes.append(_node("n2", "subflow", {"target_flow_id": subflow_target}, label="子流程"))
        nodes.append(_node("n3", "output", {"fields": []}))
        edges = [_edge("e1", "n1", "n2"), _edge("e2", "n2", "n3")]
    else:
        nodes.append(_node("n2", "output", {"fields": []}))
        edges = [_edge("e1", "n1", "n2")]
    return _flow(flow_id, name, nodes, edges)


def _constant_flow(flow_id: int, name: str, rows: list[dict], fields: list[str]) -> Flow:
    """start → constant → output（子流程本体）。"""
    return _flow(
        flow_id,
        name,
        [
            _node("s1", "start", {"params": []}),
            _node("s2", "constant", {"fields": fields, "rows": rows}),
            _node("s3", "output", {"fields": []}),
        ],
        [_edge("e1", "s1", "s2"), _edge("e2", "s2", "s3")],
    )


def _resolver(flows: dict[int, Flow]):
    return lambda fid: flows.get(fid)


# ---------- 引擎执行 ----------


def test_subflow_normal_execution_output_passthrough():
    """子流程正常执行：输出帧透传——父流程 subflow 节点的输出 = 子流程输出节点帧。"""
    child = _constant_flow(2, "子流程", [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}], ["a", "b"])
    parent = _simple_flow(1, "父流程", subflow_target=2)
    eng = Engine(lambda ds_id: None, flow_provider=_resolver({2: child}))

    result: RunResult = eng.run(parent)

    assert result.error is None, result.error
    assert result.output == {"records": [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}], "count": 2}
    # 输出帧透传：subflow 节点自身输出帧 = 子流程输出节点帧
    assert result.node_outputs["n2"].records == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
    assert result.node_status["n2"] == "ok"


def test_subflow_deep_chain_normal():
    """深链正常：A→B→C 三层引用，C 的输出一路透传到 A。"""
    c = _constant_flow(3, "C", [{"v": 42}], ["v"])
    b = _flow(
        2,
        "B",
        [
            _node("m1", "start", {"params": []}),
            _node("m2", "subflow", {"target_flow_id": 3}, label="子流程"),
            _node("m3", "output", {"fields": []}),
        ],
        [_edge("e1", "m1", "m2"), _edge("e2", "m2", "m3")],
    )
    a = _simple_flow(1, "A", subflow_target=2)
    eng = Engine(lambda ds_id: None, flow_provider=_resolver({2: b, 3: c}))

    result = eng.run(a)

    assert result.error is None, result.error
    assert result.output == {"records": [{"v": 42}], "count": 1}
    assert result.node_outputs["n2"].records == [{"v": 42}]


def test_subflow_input_frame_injection():
    """父流程数据入边注入：子流程开始节点输出被父流程输入帧覆盖，数据流入子流程。"""
    child = _flow(
        2,
        "子流程",
        [
            _node("s1", "start", {"params": []}),
            _node("s2", "output", {"fields": []}),
        ],
        [_edge("e1", "s1", "s2")],
    )
    parent = _flow(
        1,
        "父流程",
        [
            _node("n1", "constant", {"fields": ["a"], "rows": [{"a": 1}, {"a": 2}]}),
            _node("n2", "subflow", {"target_flow_id": 2}, label="子流程"),
            _node("n3", "output", {"fields": []}),
        ],
        [_edge("e1", "n1", "n2"), _edge("e2", "n2", "n3")],
    )
    eng = Engine(lambda ds_id: None, flow_provider=_resolver({2: child}))

    result = eng.run(parent)

    assert result.error is None, result.error
    assert result.output == {"records": [{"a": 1}, {"a": 2}], "count": 2}


def test_subflow_missing_target_runtime_error():
    """运行期兜底：目标流程不存在（flow_provider 返回 None）→ 节点报错。"""
    parent = _simple_flow(1, "父流程", subflow_target=999)
    eng = Engine(lambda ds_id: None, flow_provider=_resolver({}))

    result = eng.run(parent)

    assert result.error is not None
    assert "999" in result.error and "不存在" in result.error
    assert result.node_status["n2"] == "error"


def test_subflow_missing_provider_runtime_error():
    """未注入 flow_provider（老构造方式）→ 可读报错而非崩溃。"""
    parent = _simple_flow(1, "父流程", subflow_target=2)
    eng = Engine(lambda ds_id: None)  # 无 flow_provider

    result = eng.run(parent)

    assert result.error is not None and "flow_provider" in result.error


def test_subflow_cycle_runtime_guarded():
    """运行期防环兜底：A→B→A 即使绕过保存校验也不会无限递归。"""
    a = _simple_flow(1, "A", subflow_target=2)
    b = _flow(
        2,
        "B",
        [
            _node("m1", "start", {"params": []}),
            _node("m2", "subflow", {"target_flow_id": 1}, label="子流程"),
            _node("m3", "output", {"fields": []}),
        ],
        [_edge("e1", "m1", "m2"), _edge("e2", "m2", "m3")],
    )
    eng = Engine(lambda ds_id: None, flow_provider=_resolver({1: a, 2: b}))

    result = eng.run(a)

    assert result.error is not None and "循环" in result.error


# ---------- 保存校验（build_flow_model + resolver） ----------


def test_subflow_missing_target_flow_id_rejected():
    """config 缺少 target_flow_id → 形状校验 422（无 resolver 也拦截）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {"params": []}},
            {"id": "n2", "type": "subflow", "config": {}, "label": "子流程"},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    with pytest.raises(DslValidationError, match="target_flow_id"):
        build_flow_model(1, "A", dsl)


def test_subflow_missing_target_rejected():
    """目标流程不存在 → DslValidationError（上层转 422）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {"params": []}},
            {"id": "n2", "type": "subflow", "config": {"target_flow_id": 999}, "label": "子流程"},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    with pytest.raises(DslValidationError, match="不存在"):
        build_flow_model(1, "A", dsl, flow_resolver=lambda fid: None)


def test_subflow_self_reference_rejected():
    """自引用：流程 A 的 subflow 指向 A 自身 → 422。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {"params": []}},
            {"id": "n2", "type": "subflow", "config": {"target_flow_id": 1}, "label": "子流程"},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    a = build_flow_model(1, "A", dsl)  # 形状合法（无 resolver 只查形状）
    with pytest.raises(DslValidationError, match="循环"):
        build_flow_model(1, "A", dsl, flow_resolver=_resolver({1: a}))


def test_subflow_two_layer_cycle_rejected():
    """两层环：A→B→A → 保存时 422。"""
    b_dsl = {
        "nodes": [
            {"id": "m1", "type": "start", "config": {"params": []}},
            {"id": "m2", "type": "subflow", "config": {"target_flow_id": 1}, "label": "子流程"},
            {"id": "m3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "m1", "target": "m2"}, {"id": "e2", "source": "m2", "target": "m3"}],
    }
    a_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "config": {"params": []}},
            {"id": "n2", "type": "subflow", "config": {"target_flow_id": 2}, "label": "子流程"},
            {"id": "n3", "type": "output", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    b = build_flow_model(2, "B", b_dsl)
    a_old = build_flow_model(1, "A", a_dsl)
    flows = {1: a_old, 2: b}
    with pytest.raises(DslValidationError, match="循环"):
        build_flow_model(1, "A", a_dsl, flow_resolver=_resolver(flows))


def test_subflow_valid_reference_passes():
    """合法引用（深链无环）保存通过，且 check_subflow_cycles 幂等可复用。"""
    c = _constant_flow(3, "C", [{"v": 1}], ["v"])
    b = _flow(
        2,
        "B",
        [
            _node("m1", "start", {"params": []}),
            _node("m2", "subflow", {"target_flow_id": 3}, label="子流程"),
            _node("m3", "output", {"fields": []}),
        ],
        [_edge("e1", "m1", "m2"), _edge("e2", "m2", "m3")],
    )
    a = _simple_flow(1, "A", subflow_target=2)
    flows = {1: a, 2: b, 3: c}
    # 直接调用 check_subflow_cycles 不抛错
    check_subflow_cycles(a, _resolver(flows))
    check_subflow_cycles(b, _resolver(flows))


# ---------- API 全链路 ----------


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _subflow_dsl(target_flow_id: int | None) -> dict:
    config = {} if target_flow_id is None else {"target_flow_id": target_flow_id}
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "subflow", "label": "子流程", "config": config},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def test_api_subflow_validation_and_debug_run(client):
    """API 全链路：创建子流程 → 父流程引用（201）→ 缺失目标 422 → 自引用 422 → 试运行透传。"""
    token = _login(client)
    h = _auth(token)

    # 子流程 B：start → constant → output
    r = client.post(
        "/api/flows",
        json={
            "name": "子流程B",
            "dsl": {
                "nodes": [
                    {"id": "s1", "type": "start", "label": "开始", "config": {"params": []}},
                    {
                        "id": "s2",
                        "type": "constant",
                        "label": "常量",
                        "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]},
                    },
                    {"id": "s3", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [
                    {"id": "e1", "source": "s1", "target": "s2"},
                    {"id": "e2", "source": "s2", "target": "s3"},
                ],
            },
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    child_id = r.json()["id"]

    # 父流程 A 引用 B：合法 → 201
    r = client.post("/api/flows", json={"name": "父流程A", "dsl": _subflow_dsl(child_id)}, headers=h)
    assert r.status_code == 201, r.text
    parent_id = r.json()["id"]

    # 目标流程不存在 → 422
    r = client.put(f"/api/flows/{parent_id}", json={"name": "父流程A", "dsl": _subflow_dsl(99999)}, headers=h)
    assert r.status_code == 422, r.text
    assert "不存在" in r.json()["detail"]

    # 缺少 target_flow_id → 422
    r = client.put(f"/api/flows/{parent_id}", json={"name": "父流程A", "dsl": _subflow_dsl(None)}, headers=h)
    assert r.status_code == 422, r.text

    # 自引用（subflow → 自己）→ 422
    r = client.put(f"/api/flows/{parent_id}", json={"name": "父流程A", "dsl": _subflow_dsl(parent_id)}, headers=h)
    assert r.status_code == 422, r.text
    assert "循环" in r.json()["detail"]

    # 恢复合法引用后试运行：子流程输出透传到父流程输出节点
    r = client.put(f"/api/flows/{parent_id}", json={"name": "父流程A", "dsl": _subflow_dsl(child_id)}, headers=h)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{parent_id}/debug-run", json={"params": {}}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"] == {"records": [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}], "count": 2}
    # subflow 节点输出帧透传（node_outputs 可见）
    assert body["node_outputs"]["n2"]["records"] == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]


def _make_leaf_dsl() -> dict:
    """无子流程引用的最小流程（start → output）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def test_api_subflow_exclude(client):
    """subflow-exclude 黑名单 = 自身 + 反向可达集（能引用到当前流程的流程，含间接）。"""
    token = _login(client)
    h = _auth(token)

    def create(name: str) -> int:
        r = client.post("/api/flows", json={"name": name, "dsl": _make_leaf_dsl()}, headers=h)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def make_parent(target: int) -> dict:
        return {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "subflow", "label": "子流程", "config": {"target_flow_id": target}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        }

    # 引用链 B → A → C：B 引用 A，A 引用 C
    c_id = create("C")
    a_id = create("A")
    b_id = create("B")
    r = client.put(f"/api/flows/{a_id}", json={"name": "A", "dsl": make_parent(c_id)}, headers=h)
    assert r.status_code == 200, r.text
    r = client.put(f"/api/flows/{b_id}", json={"name": "B", "dsl": make_parent(a_id)}, headers=h)
    assert r.status_code == 200, r.text

    # C 的黑名单：自身 C + 能到达 C 的 A、B（间接）；独立流程不在内
    r = client.get(f"/api/flows/{c_id}/subflow-exclude", headers=h)
    assert r.status_code == 200, r.text
    excluded = r.json()["excluded"]
    assert c_id in excluded and a_id in excluded and b_id in excluded

    # B 的黑名单：自身 B（A/C 都引用不到 B）
    r = client.get(f"/api/flows/{b_id}/subflow-exclude", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["excluded"] == [b_id]

    # 不存在的流程 → 404
    r = client.get("/api/flows/99999/subflow-exclude", headers=h)
    assert r.status_code == 404
