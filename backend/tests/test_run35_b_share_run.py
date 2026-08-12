"""Run35-B 分享链接参数化运行：POST /share/{token}/run 集成测试。

覆盖验收点：
- 有效 token + 参数 → 200，响应仅 {output 记录列表, count, duration_ms, warnings, error}，
  参数渲染进 SQL（city 过滤生效、数值按类型绑定）
- 无参数流程一键运行 OK（params 缺省为空对象）
- 无效/过期 token → 404；归档流程 → 404（复用 GET /{token} 校验语义）
- 访问码：未带/带错 → 401，带对 → 200（body.code 语义同 GET ?code=）
- 未发布流程 → 409（分享链接可用但无已发布版本可执行）
- 执行失败（SQL 报错）→ 400 + detail，flow_runs 落 error 行
- 无 DSL 泄漏：响应键集合严格等于 5 个，输出为纯记录列表，不含 nodes/edges/datasource
- 限流：每 token 每分钟 10 次，第 11 次 → 429
- 运行历史落库 source=share + 审计 action=share_run（resource=flow_share）
- GET /share/{token} 响应携带 params 声明列表（前端表单数据源）
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

RESPONSE_KEYS = {"output", "count", "duration_ms", "warnings", "error"}


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
        INSERT INTO customers VALUES (4, 'Dave', 150.0, 'Beijing');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _flow_dsl(with_start: bool = True, bad_sql: bool = False) -> dict:
    """sql_source（city/min_amount 占位符）+ output。with_start=False 时无 start 节点且 SQL 无占位符。"""
    nodes = []
    if with_start:
        nodes.append(
            {
                "id": "s1",
                "type": "start",
                "label": "开始",
                "config": {
                    "params": [
                        {
                            "name": "city",
                            "type": "string",
                            "required": True,
                            "default": None,
                            "description": "城市",
                        },
                        {
                            "name": "min_amount",
                            "type": "float",
                            "required": False,
                            "default": 0,
                            "description": "最低金额",
                        },
                    ]
                },
            }
        )
    if bad_sql:
        sql = "SELECT * FROM no_such_table WHERE city = '{{city}}'"
    elif with_start:
        sql = "SELECT name, amount, city FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}"
    else:
        sql = "SELECT name, amount, city FROM customers"
    nodes.extend(
        [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": sql,
                    "params": {"city": "input.city", "min_amount": "input.min_amount"} if with_start else {},
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]},
            },
        ]
    )
    edges = [
        {"id": "e1", "source": "s1", "target": "n1"},
        {"id": "e2", "source": "n1", "target": "n2"},
    ]
    if not with_start:
        edges = [{"id": "e1", "source": "n1", "target": "n2"}]
    return {"nodes": nodes, "edges": edges}


def _setup(client, external_db, dsl=None) -> tuple[str, int]:
    """登录 + 数据源 + 流程 + 发布。返回 (share_token, flow_id)。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post(
        "/api/flows",
        json={"name": "分享运行流程", "dsl": dsl if dsl is not None else _flow_dsl()},
        headers=headers,
    )
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(f"/api/flows/{flow_id}/share", headers=headers)
    return r.json()["token"], flow_id


def _run(client, token: str, body: dict | None = None):
    return client.post(f"/share/{token}/run", json=body if body is not None else {})


# ---------- 基本运行 ----------

def test_run_with_params_renders_into_sql(client, external_db):
    """有效 token + 参数 → 200；参数渲染进 SQL：city 过滤 + 数值绑定（不落入 SQL 注入）。"""
    share_token, _ = _setup(client, external_db)
    r = _run(client, share_token, {"params": {"city": "Beijing", "min_amount": 500}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == RESPONSE_KEYS
    assert body["error"] is None
    assert body["count"] == 2  # Alice 1200 / Carol 880（amount >= 500 且 Beijing）
    assert body["output"] == [
        {"customerName": "Alice", "total": 1200.0},
        {"customerName": "Carol", "total": 880.0},
    ]
    assert body["duration_ms"] >= 0
    assert body["warnings"] == []


def test_run_param_binding_escaping(client, external_db):
    """参数值走绑定占位符：字符串带单引号不会注入（返回 0 行而非语法错误）。"""
    share_token, _ = _setup(client, external_db)
    # 经典注入载荷：作为绑定值执行，WHERE city = ? → 无匹配行，且不报 SQL 语法错
    r = _run(client, share_token, {"params": {"city": "Beijing' OR 1=1 --", "min_amount": 0}})
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 0


def test_run_without_params_flow(client, external_db):
    """无参数流程（无 start 节点）→ 一键运行：params 缺省为空对象，返回全表。"""
    share_token, _ = _setup(client, external_db, dsl=_flow_dsl(with_start=False))
    r = _run(client, share_token)
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 4
    assert len(r.json()["output"]) == 4


def test_run_unpublished_flow_409(client, external_db):
    """分享存在但流程未发布（无 current_version）→ 409。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "未发布", "dsl": _flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/share", headers=headers)
    share_token = r.json()["token"]
    r = _run(client, share_token)
    assert r.status_code == 409, r.text
    assert "尚未发布" in r.json()["detail"]


# ---------- token 有效性 / 有效期 / 归档 ----------

def test_run_invalid_token_404(client, external_db):
    assert _run(client, "not-a-real-token").status_code == 404


def test_run_expired_token_404(client, external_db):
    share_token, flow_id = _setup(client, external_db)
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        row = db.query(FlowShare).filter(FlowShare.flow_id == flow_id).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert _run(client, share_token).status_code == 404


def test_run_archived_flow_404(client, external_db):
    share_token, flow_id = _setup(client, external_db)
    token = _login(client)
    r = client.patch(f"/api/flows/{flow_id}", json={"archived": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _run(client, share_token).status_code == 404


# ---------- 访问码 ----------

def _share_with_code(client, flow_id: int, code: str) -> str:
    token = _login(client)
    r = client.post(f"/api/flows/{flow_id}/share", json={"access_code": code}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_run_access_code_gate(client, external_db):
    """设了访问码：不带 code → 401；带错 → 401；带对 → 200。"""
    _, flow_id = _setup(client, external_db)
    share_token = _share_with_code(client, flow_id, "s3cret")
    assert _run(client, share_token).status_code == 401
    assert _run(client, share_token, {"code": "wrong"}).status_code == 401
    r = _run(client, share_token, {"code": "s3cret", "params": {"city": "Shanghai", "min_amount": 0}})
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 1
    assert r.json()["output"][0]["customerName"] == "Bob"


# ---------- 无 DSL 泄漏（只读分享语义） ----------

def test_response_leaks_no_dsl_or_datasource(client, external_db):
    """响应严格只有 5 个键；输出为纯记录列表；响应文本不含 DSL/数据源痕迹。"""
    share_token, _ = _setup(client, external_db)
    r = _run(client, share_token, {"params": {"city": "Beijing", "min_amount": 0}})
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == RESPONSE_KEYS
    assert isinstance(body["output"], list) and isinstance(body["count"], int)
    raw = r.text
    for needle in ("sql_source", "datasource", "datasource_id", '"nodes"', '"edges"', "customers"):
        assert needle not in raw, f"响应不应泄露 {needle}: {raw[:300]}"


# ---------- 执行失败 ----------

def test_run_execution_error_400(client, external_db):
    """执行失败（SQL 报错）→ 400 + detail；flow_runs 落 status=error 行。"""
    share_token, flow_id = _setup(client, external_db, dsl=_flow_dsl(bad_sql=True))
    r = _run(client, share_token, {"params": {"city": "Beijing"}})
    assert r.status_code == 400, r.text
    assert r.json()["detail"]

    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        rows = db.query(FlowRun).filter(FlowRun.flow_id == flow_id, FlowRun.source == "share").all()
        assert len(rows) == 1
        assert rows[0].status == "error"
        assert rows[0].error


# ---------- 限流 ----------

def test_run_rate_limit_429(client, external_db):
    """每 token 每分钟 10 次：前 10 次 200，第 11 次 429（conftest autouse 重置限流）。"""
    share_token, _ = _setup(client, external_db)
    for i in range(10):
        r = _run(client, share_token, {"params": {"city": "Beijing", "min_amount": 0}})
        assert r.status_code == 200, f"第 {i + 1} 次应放行: {r.text}"
    r = _run(client, share_token, {"params": {"city": "Beijing", "min_amount": 0}})
    assert r.status_code == 429, r.text


# ---------- 运行历史 + 审计 ----------

def test_run_recorded_and_audited(client, external_db):
    """成功运行：flow_runs 落 source=share 的 ok 行（含 row_count）；审计 action=share_run。"""
    share_token, flow_id = _setup(client, external_db)
    r = _run(client, share_token, {"params": {"city": "Beijing", "min_amount": 500}})
    assert r.status_code == 200

    from app import db as db_module
    from app.models import AuditLog, FlowRun

    with db_module.SessionLocal() as db:
        runs = db.query(FlowRun).filter(FlowRun.flow_id == flow_id, FlowRun.source == "share").all()
        assert len(runs) == 1
        assert runs[0].status == "ok"
        assert runs[0].row_count == 2
        assert runs[0].version == "v1"
        assert runs[0].params_keys == ["city", "min_amount"]
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "share_run")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert audit is not None
        assert audit.resource_type == "flow_share"
        assert audit.resource_id is not None
        assert audit.detail.get("flow_id") == flow_id
        assert audit.detail.get("status") == "success"
        assert audit.detail.get("version") == "v1"


# ---------- GET /share/{token} 携带 params ----------

def test_view_returns_start_params(client, external_db):
    """GET 分享视图响应携带 params 声明（无参流程为空列表）。"""
    share_token, _ = _setup(client, external_db)
    r = client.get(f"/share/{share_token}")
    assert r.status_code == 200
    params = r.json()["params"]
    assert [p["name"] for p in params] == ["city", "min_amount"]
    assert params[0]["type"] == "string" and params[0]["required"] is True
    assert params[1]["type"] == "float"

    share_token2, _ = _setup(client, external_db, dsl=_flow_dsl(with_start=False))
    r = client.get(f"/share/{share_token2}")
    assert r.status_code == 200
    assert r.json()["params"] == []


# ---------- 请求体校验 ----------

def test_run_bad_params_shape_422(client, external_db):
    share_token, _ = _setup(client, external_db)
    r = _run(client, share_token, {"params": "not-a-dict"})
    assert r.status_code == 422, r.text
    r = _run(client, share_token, {"code": 123})
    assert r.status_code == 422, r.text
