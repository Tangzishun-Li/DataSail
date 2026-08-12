"""Run33-E 测试：引擎逐节点进度回调（on_node_event）。

覆盖：
- 成功流程：每个节点依次发出 started → done(ok)，顺序与拓扑一致，done 带 duration_ms
- 禁用节点（Run32-C 语义）：done(skipped)
- 便签节点：done(ok)（不产生数据帧）
- 失败节点：done(error) 且异常照常外抛（进度上报不吞错误）
- 回调抛异常不影响执行主流程（_emit_node 吞掉）
- debug-run 响应带 run_id + 发布 run.node_started/run.node_done 事件（SSE 总线）
"""
from __future__ import annotations

from app.engine import Engine
from app.engine.dsl import Edge, Flow, Node


def _flow(**overrides) -> Flow:
    return Flow(
        id=1,
        name="run33e",
        nodes=[
            Node(id="n1", type="constant", label="常量", config={"fields": ["a"], "rows": [{"a": 1}, {"a": 2}]}),
            Node(id="n2", type="transform", label="过滤", config={"operation": "filter", "rules": [{"expr": "a > 0"}]}),
            Node(id="n3", type="output", label="输出", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2"), Edge(id="e2", source="n2", target="n3")],
        **overrides,
    )


def test_node_events_ok_flow_order() -> None:
    """成功流程：每个节点 started → done(ok) 成对、顺序与拓扑一致、done 带耗时。"""
    events: list[tuple[str, dict]] = []
    eng = Engine(lambda ds_id: None, on_node_event=lambda k, p: events.append((k, p)))
    result = eng.run(_flow())
    assert result.error is None
    kinds = [k for k, _ in events]
    assert kinds == ["started", "done", "started", "done", "started", "done"]
    # 节点顺序：n1 → n2 → n3
    assert [p["node_id"] for k, p in events if k == "started"] == ["n1", "n2", "n3"]
    for k, p in events:
        assert p["node_id"] in ("n1", "n2", "n3")
        if k == "done":
            assert p["status"] == "ok"
            assert isinstance(p["duration_ms"], int) and p["duration_ms"] >= 0


def test_node_events_disabled_skipped() -> None:
    """禁用节点（Run32-C）：done(skipped)，下游照常执行。"""
    events: list[tuple[str, dict]] = []
    flow = _flow()
    flow.nodes[1].disabled = True  # n2 禁用
    eng = Engine(lambda ds_id: None, on_node_event=lambda k, p: events.append((k, p)))
    result = eng.run(flow)
    assert result.error is None
    done = {p["node_id"]: p for k, p in events if k == "done"}
    assert done["n1"]["status"] == "ok"
    assert done["n2"]["status"] == "skipped"
    assert done["n3"]["status"] == "ok"


def test_node_events_error_status() -> None:
    """失败节点：done(error) 发出后异常照常外抛（进度上报不吞错误）。"""
    events: list[tuple[str, dict]] = []
    flow = _flow()
    flow.nodes[1].config = {"operation": "filter", "rules": [{"expr": "nosuchfield > 0"}]}  # 运行时必挂
    eng = Engine(lambda ds_id: None, on_node_event=lambda k, p: events.append((k, p)))
    result = eng.run(flow)
    assert result.error is not None
    assert result.node_status.get("n2") == "error"
    done = {p["node_id"]: p for k, p in events if k == "done"}
    assert done["n2"]["status"] == "error"
    # n3 未执行 → 无事件
    assert "n3" not in done


def test_node_events_note_ok() -> None:
    """便签节点：done(ok)，不产生数据帧。"""
    events: list[tuple[str, dict]] = []
    flow = Flow(
        id=1,
        name="note",
        nodes=[Node(id="n1", type="note", label="便签", config={"text": "x"})],
        edges=[],
    )
    eng = Engine(lambda ds_id: None, on_node_event=lambda k, p: events.append((k, p)))
    result = eng.run(flow)
    assert result.error is None
    assert result.node_status == {"n1": "ok"}
    assert [p["status"] for k, p in events if k == "done"] == ["ok"]


def test_node_events_callback_exception_swallowed() -> None:
    """回调抛异常不中断执行（进度上报故障不得影响业务主流程）。"""
    flow = _flow()

    def boom(_k: str, _p: dict) -> None:
        raise RuntimeError("sse down")

    result = Engine(lambda ds_id: None, on_node_event=boom).run(flow)
    assert result.error is None
    assert result.node_status == {"n1": "ok", "n2": "ok", "n3": "ok"}


# ---------- debug-run 端点级：响应带 run_id + SSE 总线发布节点事件 ----------

import pytest
from fastapi.testclient import TestClient

from app import db as db_module

_TOKEN: dict[str, str] = {}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_api.py / test_events.py 同款）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_events():
    """每个测试后清空事件总线（缓冲 + 订阅者），防跨测试污染。"""
    from app import events

    events.reset()
    yield
    events.reset()


@pytest.fixture()
def token(client) -> str:
    """管理员登录 token（惰性缓存，一个测试只登录一次）。"""
    if not _TOKEN:
        r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        _TOKEN["t"] = r.json()["access_token"]
    return _TOKEN["t"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _constant_flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def test_debug_run_publishes_node_events_and_run_id(client, token) -> None:
    """试运行：响应带 run_id；SSE 总线按序收到 run.started → run.node_* → run.completed。"""
    from app import events

    headers = _auth(token)
    r = client.post("/api/flows", json={"name": "run33e-e2e", "dsl": _constant_flow_dsl()}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "run_id" in body  # 响应必须携带 run_id
    run_id = body["run_id"]
    assert isinstance(run_id, int) and run_id > 0

    # 事件类型序列：started → node 事件 → completed（节点事件在 run.started 与终态之间）
    types = [e["type"] for e in events._buffer]
    assert types[0] == "run.started"
    assert types[-1] == "run.completed"
    node_types = [t for t in types if t in ("run.node_started", "run.node_done")]
    assert len(node_types) == 4  # 2 节点 × (started + done)
    assert node_types == ["run.node_started", "run.node_done", "run.node_started", "run.node_done"]

    # 事件归属 = 流程 owner（本人）；payload 带 run_id / flow_id / node_id / status
    for ev in events._buffer:
        if ev["type"] in ("run.node_started", "run.node_done"):
            assert ev["user_id"] is not None
            assert ev["data"]["run_id"] == run_id
            assert ev["data"]["flow_id"] == flow_id
            assert ev["data"]["node_id"] in ("n1", "n2")
    done = [e["data"] for e in events._buffer if e["type"] == "run.node_done"]
    assert {d["node_id"]: d["status"] for d in done} == {"n1": "ok", "n2": "ok"}
    assert all(d["duration_ms"] is not None for d in done)
