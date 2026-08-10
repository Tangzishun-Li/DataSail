"""L2 运行取消测试：POST /api/runs/{id}/cancel + 引擎协作式检查点。

覆盖：
- 取消成功落 cancelled（HTTP 线程内 debug-run + 取消 → 终态 cancelled、无新节点执行、
  cancel_requested 落库、二次取消 409、debug 响应 200 带 status=cancelled）；
- 已终态运行取消 409；匿名 401；越权（他人流程）404；
- 残留 running 行（无活跃执行器）直接落终态；
- 引擎级：节点前检查点（取消后无新节点执行）、SQL 分批读取循环内检查点（中途取消）；
- SSE 事件：run.started / run.cancelled 按状态发布。
"""
from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.engine import Edge, Engine, Flow, Node

# ---------- 公共夹具 ----------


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


@pytest.fixture(autouse=True)
def _clean_state():
    """每个测试后清空取消登记表与 SSE 事件缓冲，防跨测试污染。"""
    from app import cancellation, events

    cancellation.reset()
    events.reset()
    yield
    cancellation.reset()
    events.reset()


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _constant_dsl() -> dict:
    """无需数据源的常量 DSL：start → constant → output，试运行必成功。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _slow_sql_dsl(datasource_id: int) -> dict:
    """慢流程：sql_source 拉大表（分批读取循环内检查点可命中）→ output。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {
                "id": "n2",
                "type": "sql_source",
                "label": "大表",
                "config": {
                    "datasource_id": datasource_id,
                    "sql": "SELECT x, pad FROM big ORDER BY pad",
                    "params": {},
                    "timeout": 0,
                    "max_rows": 0,
                },
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _make_flow(client, token: str, dsl: dict, name: str = "L2 流程") -> int:
    r = client.post("/api/flows", json={"name": name, "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_big_db(tmp_path, rows: int = 150_000) -> str:
    """生成大表外部库：x INTEGER + pad TEXT（ORDER BY 排序进一步拖慢读取，给取消留窗口）。"""
    big_db = tmp_path / "big.db"
    conn = sqlite3.connect(big_db)
    conn.execute("CREATE TABLE big (x INTEGER, pad TEXT)")
    batch = 5_000
    for start in range(0, rows, batch):
        conn.executemany(
            "INSERT INTO big VALUES (?, ?)",
            [(i, f"value_{i % 9973}") for i in range(start, min(start + batch, rows))],
        )
    conn.commit()
    conn.close()
    return str(big_db)


def _insert_sqlite_datasource(tmp_path, big_db: str) -> int:
    """直接落一条 sqlite 数据源（指向大表库），返回 datasource_id。"""
    from app.db import SessionLocal
    from app.models import DataSource

    with SessionLocal() as db:
        ds = DataSource(name="big", db_type="sqlite", options={"path": big_db}, owner_id=1)
        db.add(ds)
        db.commit()
        return ds.id


def _find_running_run(client, token: str, flow_id: int, timeout_s: float = 10) -> int:
    """轮询 /api/runs 直到出现该流程的 running 行（L2 先落 running 行再执行）。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = client.get("/api/runs", params={"flow_id": flow_id, "limit": 50}, headers=_auth(token))
        assert r.status_code == 200, r.text
        for item in r.json()["items"]:
            if item["status"] == "running":
                return item["id"]
        time.sleep(0.02)
    raise AssertionError(f"flow #{flow_id} 的 running 行未在 {timeout_s}s 内出现")


# ---------- HTTP 层 ----------


def test_cancel_running_run_lands_cancelled_no_new_nodes(client, tmp_path):
    """取消成功：running 行取消 → 终态 cancelled、下游节点未执行、标记落库、二次取消 409。"""
    token = _admin_token(client)
    ds_id = _insert_sqlite_datasource(tmp_path, _make_big_db(tmp_path))
    fid = _make_flow(client, token, _slow_sql_dsl(ds_id))

    holder: dict = {}

    def run_debug():
        try:
            r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token))
            holder["resp"] = (r.status_code, r.json())
        except Exception as exc:  # noqa: BLE001
            holder["err"] = str(exc)

    t = threading.Thread(target=run_debug, daemon=True)
    t.start()
    run_id = _find_running_run(client, token, fid)
    try:
        # 取消（引擎此刻正在 SQL 分批读取 / 节点检查点）
        r = client.post(f"/api/runs/{run_id}/cancel", headers=_auth(token))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["run_id"] == run_id
        assert body["status"] == "cancelling"
        assert body["immediate"] is False  # 有活跃执行器：协作式路径
    finally:
        t.join(timeout=30)
    assert not t.is_alive(), "debug-run 线程未在 30s 内结束"

    # debug-run 响应：200 且带 status=cancelled（取消不是执行失败，不弹编辑器错误）
    resp = holder.get("resp")
    assert resp is not None, holder.get("err")
    assert resp[0] == 200, resp
    assert resp[1].get("status") == "cancelled"

    # 终态：cancelled + 可读错误 + 无新节点执行（output 未出现在节点耗时里）
    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "cancelled"
    assert "运行已取消" in data["error"]
    nd = data["node_durations"] or {}
    assert "n1" in nd  # start 已执行
    assert "n3" not in nd  # output 未执行

    # cancel_requested 落库（双保险）
    conn = sqlite3.connect(tmp_path / "meta.db")
    flag = conn.execute("SELECT cancel_requested FROM flow_runs WHERE id = ?", (run_id,)).fetchone()[0]
    conn.close()
    assert flag == 1

    # 已终态再取消 → 409
    r = client.post(f"/api/runs/{run_id}/cancel", headers=_auth(token))
    assert r.status_code == 409, r.text


def test_cancel_terminal_run_returns_409(client, tmp_path):
    """已终态运行（正常完成的 ok 行）取消 → 409。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, _constant_dsl())
    r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    runs = client.get("/api/runs", params={"flow_id": fid, "limit": 50}, headers=_auth(token)).json()["items"]
    run_id = runs[0]["id"]
    assert runs[0]["status"] == "ok"

    r = client.post(f"/api/runs/{run_id}/cancel", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "已结束" in r.json()["detail"]


def test_cancel_other_users_run_returns_404(client, tmp_path):
    """越权：普通用户取消他人流程的运行 → 404（可见性口径，不泄露存在性）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, _constant_dsl())
    other = _create_user(client, token, "bob")
    other_token = _login(client, "bob", "pass123456")

    # 制造一条 running 行（无活跃执行器也能验证可见性）
    from app.db import SessionLocal
    from app.runner import start_run

    with SessionLocal() as db:
        run = start_run(db, flow_id=fid, version="draft", source="debug", params_keys=[], params=None)
        run_id = run.id

    r = client.post(f"/api/runs/{run_id}/cancel", headers=_auth(other_token))
    assert r.status_code == 404, r.text
    assert other["id"] != 1  # bob 是普通用户

    # 管理员不受影响（能取消）
    r = client.post(f"/api/runs/{run_id}/cancel", headers=_auth(token))
    assert r.status_code == 200, r.text


def test_cancel_requires_auth_401(client, tmp_path):
    """匿名取消 → 401。"""
    r = client.post("/api/runs/1/cancel")
    assert r.status_code == 401


def test_cancel_stale_running_row_flips_immediately(client, tmp_path):
    """残留 running 行（进程重启中断、无活跃执行器）取消 → 直接落终态 cancelled。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, _constant_dsl())

    from app.db import SessionLocal
    from app.runner import start_run

    with SessionLocal() as db:
        run = start_run(db, flow_id=fid, version="draft", source="debug", params_keys=[], params=None)
        run_id = run.id

    r = client.post(f"/api/runs/{run_id}/cancel", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "cancelled"
    assert body["immediate"] is True  # 无执行器：直接落终态

    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    assert r.json()["status"] == "cancelled"


# ---------- 引擎级检查点 ----------


def _two_constant_flow() -> Flow:
    return Flow(
        id=1,
        name="two-constant",
        nodes=[
            Node(id="n1", type="constant", config={"fields": ["x"], "rows": [{"x": 1}]}),
            Node(id="n2", type="constant", config={"fields": ["y"], "rows": [{"y": 2}]}),
            Node(id="n3", type="output", config={}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n2", target="n3"),
        ],
    )


def test_engine_cancel_checkpoint_between_nodes(engine):
    """节点前检查点：取消请求在第一个节点后到达 → 后续节点不再执行，结果标记 cancelled。"""
    calls = {"n": 0}

    def cancel_check() -> bool:
        calls["n"] += 1
        return calls["n"] >= 2  # 放行 n1，n2 执行前命中

    eng = Engine(engine.connection_provider, cancel_check=cancel_check)
    r = eng.run(_two_constant_flow())
    assert r.cancelled is True
    assert r.error == "运行已取消"
    assert r.node_status.get("n1") == "ok"
    assert "n2" not in r.node_status  # 取消后无新节点执行
    assert "n3" not in r.node_status
    assert r.output is None


def test_engine_cancel_during_sql_batch_fetch(tmp_path):
    """SQL 分批读取循环内检查点：大表读取中途取消 → RunCancelled 语义（非执行失败）。"""
    big_db = _make_big_db(tmp_path, rows=80_000)
    calls = {"n": 0}

    def provider(datasource_id: int):
        assert datasource_id == 1
        return create_engine(f"sqlite:///{big_db}")

    def cancel_check() -> bool:
        calls["n"] += 1
        # 第 1 次 = n1 节点前检查点（放行）；第 2 次 = 分批读取内第 0 行检查点（命中）
        return calls["n"] >= 2

    eng = Engine(provider, cancel_check=cancel_check)
    flow = Flow(
        id=1,
        name="big-sql",
        nodes=[
            Node(
                id="n1",
                type="sql_source",
                config={"datasource_id": 1, "sql": "SELECT x, pad FROM big ORDER BY pad", "timeout": 0, "max_rows": 0},
            ),
            Node(id="n2", type="output", config={}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )
    r = eng.run(flow)
    assert r.cancelled is True
    assert "运行已取消" in r.error
    assert r.node_status.get("n1") == "cancelled"  # 节点标记 cancelled 而非 error
    assert "n2" not in r.node_status
    assert calls["n"] >= 2


# ---------- SSE 事件 ----------


def test_cancelled_run_publishes_run_cancelled_event(client, tmp_path):
    """start_run / record_run 按状态发布 run.started 与 run.cancelled 事件。"""
    from app import events
    from app.db import SessionLocal
    from app.runner import record_run, start_run

    token = _admin_token(client)
    fid = _make_flow(client, token, _constant_dsl())
    events.reset()

    with SessionLocal() as db:
        run = start_run(db, flow_id=fid, version="draft", source="debug", params_keys=[], params=None)
        run_id = run.id
        record_run(
            db,
            run=run,
            flow_id=fid,
            version="draft",
            source="debug",
            status="cancelled",
            error="运行已取消",
            params_keys=[],
        )

    types = [e["type"] for e in events._buffer]
    assert "run.started" in types
    assert "run.cancelled" in types
    cancelled = [e for e in events._buffer if e["type"] == "run.cancelled"][-1]
    assert cancelled["data"]["run_id"] == run_id
    assert cancelled["data"]["status"] == "cancelled"
