"""API 集成测试：SQLite 模拟外部库 + httpx 测试客户端。

覆盖：登录 JWT → 建数据源 → 建流程 → 发布 → 创建 API Key → 调开放端口。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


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
        """
    )
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """用临时 SQLite 元数据库 + 临时外部库，构建测试客户端。"""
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


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {
                "id": "n2",
                "type": "transform",
                "label": "过滤",
                "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]},
            },
            {
                "id": "n3",
                "type": "output",
                "label": "输出",
                "config": {
                    "fields": [
                        {"field": "name", "as": "customerName"},
                        {"field": "amount", "as": "total"},
                    ]
                },
            },
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


# ---------- 鉴权 ----------

def test_login_wrong_password(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401


def test_protected_route_needs_token(client):
    r = client.get("/api/flows")
    assert r.status_code == 401


# ---------- 数据源 ----------

def test_create_and_list_datasource(client, external_db):
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={
            "name": "本地示例库",
            "db_type": "sqlite",
            "options": {"path": str(external_db)},
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["id"]
    assert "password" not in r.json()

    r = client.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()) == 1
    assert r.json()[0]["name"] == "本地示例库"

    # 测试连接
    r = client.post(f"/api/datasources/{ds_id}/test", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_datasource_password_encrypted_at_rest(client, external_db, tmp_path):
    """密码必须 Fernet 加密存储，不能明文。"""
    token = _login(client)
    client.post(
        "/api/datasources",
        json={
            "name": "带密码库",
            "db_type": "postgresql",
            "host": "10.0.0.1",
            "port": 5432,
            "database": "mydb",
            "username": "app",
            "password": "SuperSecret!",
        },
        headers=_auth(token),
    )
    from app.db import SessionLocal
    from app.models import DataSource

    with SessionLocal() as db:
        ds = db.query(DataSource).first()
        assert ds.password_encrypted != "SuperSecret!"
        assert "SuperSecret" not in ds.password_encrypted


def test_datasource_refs_lists_referencing_flows(client, external_db):
    """B3：删除数据源前能列出引用它的流程（refs 接口扫描 flows.dsl 的 datasource_id）。"""
    token = _login(client)
    headers = _auth(token)

    def _mk_ds(name: str) -> int:
        r = client.post(
            "/api/datasources",
            json={"name": name, "db_type": "sqlite", "options": {"path": str(external_db)}},
            headers=headers,
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    ds_id = _mk_ds("引用库")
    other_id = _mk_ds("无关库")

    # 流程 A 引用 ds_id；流程 B 引用另一个数据源；流程 C 不引用任何数据源
    dsl_a = _make_flow_dsl()
    dsl_a["nodes"][0]["config"]["datasource_id"] = ds_id
    dsl_b = _make_flow_dsl()
    dsl_b["nodes"][0]["config"]["datasource_id"] = other_id
    dsl_c = {"nodes": [], "edges": []}

    flow_ids = {}
    for name, dsl in [("引用流程A", dsl_a), ("无关流程B", dsl_b), ("空流程C", dsl_c)]:
        r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=headers)
        assert r.status_code == 201, r.text
        flow_ids[name] = r.json()["id"]

    # 只列出真正引用它的流程，且带流程 id + 名称
    r = client.get(f"/api/datasources/{ds_id}/refs", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 1
    assert data["flows"] == [{"id": flow_ids["引用流程A"], "name": "引用流程A"}], data

    # 另一个数据源的 refs 同样只列自己的引用者
    r = client.get(f"/api/datasources/{other_id}/refs", headers=headers)
    assert r.json()["flows"] == [{"id": flow_ids["无关流程B"], "name": "无关流程B"}]

    # 已归档流程仍计入（归档不代表永久弃用）
    r = client.patch(f"/api/flows/{flow_ids['引用流程A']}", json={"archived": True}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.get(f"/api/datasources/{ds_id}/refs", headers=headers)
    assert r.json()["total"] == 1

    # 不存在的 / 无权访问的数据源 → 404
    r = client.get("/api/datasources/99999/refs", headers=headers)
    assert r.status_code == 404



def test_datasource_patch_update_and_password_semantics(client):
    """PATCH：改主机/端口等字段；密码留空 = 保持不变，填新密码 = 重新加密；不回显密文。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/datasources",
        json={
            "name": "编辑前",
            "db_type": "postgresql",
            "host": "10.0.0.1",
            "port": 5432,
            "database": "mydb",
            "username": "app",
            "password": "OldPass!",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["id"]

    # 1) 密码留空 → 其余字段更新，密码保持原加密值
    r = client.patch(
        f"/api/datasources/{ds_id}",
        json={"name": "编辑后", "host": "10.0.0.2", "port": 5433, "password": ""},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "编辑后"
    assert body["host"] == "10.0.0.2"
    assert body["port"] == 5433
    assert "password" not in body

    from app.db import SessionLocal
    from app.models import DataSource

    with SessionLocal() as db:
        ds = db.get(DataSource, ds_id)
        assert ds.password_encrypted  # 仍是加密后的旧密码
        assert "OldPass" not in ds.password_encrypted

    # 2) 填新密码 → 重新加密存储
    r = client.patch(f"/api/datasources/{ds_id}", json={"password": "NewPass!"}, headers=headers)
    assert r.status_code == 200
    with SessionLocal() as db:
        ds = db.get(DataSource, ds_id)
        assert "NewPass" not in ds.password_encrypted

    # 3) 只传一个字段 → 其他字段不受影响
    r = client.patch(f"/api/datasources/{ds_id}", json={"username": "root"}, headers=headers)
    assert r.status_code == 200
    assert r.json()["username"] == "root"
    assert r.json()["host"] == "10.0.0.2"
    assert r.json()["name"] == "编辑后"

    # 4) 非法 db_type / 不存在的数据源 → 422 / 404
    assert client.patch(f"/api/datasources/{ds_id}", json={"db_type": "oracle"}, headers=headers).status_code == 422
    assert client.patch("/api/datasources/99999", json={"name": "x"}, headers=headers).status_code == 404


def test_datasource_referencing_flows(client, external_db):
    """GET /{id}/flows 返回 DSL 中 sql_source 节点引用该数据源的流程。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    ds_id = r.json()["id"]

    dsl_ref = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查询", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM customers"}},
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "引用流程", "dsl": dsl_ref}, headers=headers)
    assert r.status_code == 201, r.text

    dsl_other = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1"}},
        ],
        "edges": [],
    }
    client.post("/api/flows", json={"name": "无关流程", "dsl": dsl_other}, headers=headers)

    r = client.get(f"/api/datasources/{ds_id}/flows", headers=headers)
    assert r.status_code == 200
    assert [f["name"] for f in r.json()] == ["引用流程"]

    # 不存在的数据源 → 404
    assert client.get("/api/datasources/99999/flows", headers=headers).status_code == 404


# ---------- 流程 + 发布 ----------

def test_empty_dsl_allowed_at_create_but_not_publish(client):
    """新建流程允许空 DSL（画布从零开始），「至少一个节点」校验推迟到发布/试运行。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post("/api/flows", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # 发布空流程 → 422（「至少一个节点」校验后置强制）
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 422
    assert "至少需要一个节点" in r.json()["detail"]

    # 试运行空流程 → 422（明确提示，而不是静默通过）
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 422
    assert "至少需要一个节点" in r.json()["detail"]

    # 更新为空 DSL 同样允许（用户在画布删光节点后还能保存）
    r = client.put(f"/api/flows/{flow_id}", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=headers)
    assert r.status_code == 200, r.text


def test_flow_crud_publish_debug(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )

    # 创建流程
    r = client.post("/api/flows", json={"name": "北京大客户", "dsl": _make_flow_dsl()}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # debug run
    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"city": "Beijing"}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output"]["count"] == 2  # Alice 1200, Carol 880
    names = {rec["customerName"] for rec in data["output"]["records"]}
    assert names == {"Alice", "Carol"}
    assert "n1" in data["node_outputs"]  # 中间输出可见

    # 发布 v1
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v1"

    # 更新后发布 v2，v1 的 URL 不变
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    r = client.put(f"/api/flows/{flow_id}", json={"name": "北京大客户", "dsl": dsl2}, headers=headers)
    assert r.status_code == 200
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.json()["version"] == "v2"

    versions = client.get(f"/api/flows/{flow_id}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == ["v1", "v2"]


def test_empty_dsl_create_allowed_publish_debug_rejected(client):
    """P0-1：空 DSL 允许创建/保存（新建流程/清空画布），「至少一个节点」推迟到发布/试运行强制。"""
    token = _login(client)
    headers = _auth(token)

    # 创建空流程（前端新建时默认带「开始」节点，但后端也允许空 DSL 落库）
    r = client.post("/api/flows", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    # 发布被拒（422），提示「至少需要一个节点」
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 422, r.text
    assert "至少需要一个节点" in r.json()["detail"]

    # 试运行同样被拒
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 422, r.text
    assert "至少需要一个节点" in r.json()["detail"]

    # 保存空 DSL（清空画布后保存）允许
    r = client.put(f"/api/flows/{flow_id}", json={"name": "空流程", "dsl": {"nodes": [], "edges": []}}, headers=headers)
    assert r.status_code == 200, r.text


def test_version_dsl_retrieval_and_rollback(client, external_db):
    """C4：取任意历史版本 DSL（预览用）+ 回滚 = 复制旧 DSL 为新草稿（不覆盖历史版本）。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    flow_id = client.post("/api/flows", json={"name": "回滚测试", "dsl": _make_flow_dsl()}, headers=headers).json()["id"]

    # 发布 v1
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).json()["version"] == "v1"
    # 修改后发布 v2
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "回滚测试", "dsl": dsl2}, headers=headers)
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).json()["version"] == "v2"

    # 任意历史版本 DSL 可读，且与当前版本不同
    r = client.get(f"/api/flows/{flow_id}/versions/v1/dsl", headers=headers)
    assert r.status_code == 200
    v1_dsl = r.json()
    assert v1_dsl["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 500"}]
    v2_dsl = client.get(f"/api/flows/{flow_id}/versions/v2/dsl", headers=headers).json()
    assert v2_dsl["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 1000"}]
    # 不存在的版本 → 404
    assert client.get(f"/api/flows/{flow_id}/versions/v99/dsl", headers=headers).status_code == 404

    # 回滚：把 v1 DSL 写回当前草稿（PUT 保存），历史版本列表不受影响
    r = client.put(f"/api/flows/{flow_id}", json={"name": "回滚测试", "dsl": v1_dsl}, headers=headers)
    assert r.status_code == 200
    versions = client.get(f"/api/flows/{flow_id}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == ["v1", "v2"]  # 不覆盖旧版本

    # 回滚后再发布 → 生成新版本 v3，且 v1/v2 内容不变
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.json()["version"] == "v3"
    v1_after = client.get(f"/api/flows/{flow_id}/versions/v1/dsl", headers=headers).json()
    assert v1_after["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 500"}]


# ---------- X2：一键回滚（回滚并发布 vN+1） ----------


def test_rollback_publishes_new_version(client, external_db):
    """X2：回滚 = 历史版本 DSL 覆盖当前 DSL + 按 _next_version 递增发布。

    回滚到 v1 后 current_version 变 v3（语义「回滚并发布 vN+1」），
    v3 的 DSL 与 v1 完全一致，历史版本 v1/v2 原样保留。
    """
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    flow_id = client.post("/api/flows", json={"name": "回滚发布", "dsl": _make_flow_dsl()}, headers=headers).json()["id"]

    # 发布 v1 → 改 DSL → 发布 v2
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).json()["version"] == "v1"
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "回滚发布", "dsl": dsl2}, headers=headers)
    assert client.post(f"/api/flows/{flow_id}/publish", headers=headers).json()["version"] == "v2"
    v1_dsl = client.get(f"/api/flows/{flow_id}/versions/v1/dsl", headers=headers).json()

    # 回滚到 v1 → 新版本 v3，current_version 指向 v3
    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == "v3"
    assert body["from_version"] == "v1"
    assert body["current_version"] == "v3"
    assert body["dsl"] == v1_dsl

    # 流程当前 DSL = v1；版本历史 v1/v2/v3，v3 的 DSL = v1
    flow = client.get(f"/api/flows/{flow_id}", headers=headers).json()
    assert flow["current_version"] == "v3"
    assert client.get(f"/api/flows/{flow_id}/dsl", headers=headers).json() == v1_dsl
    versions = client.get(f"/api/flows/{flow_id}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == ["v1", "v2", "v3"]
    assert client.get(f"/api/flows/{flow_id}/versions/v3/dsl", headers=headers).json() == v1_dsl

    # 再回滚到 v2 → v4（连续回滚持续递增）
    r = client.post(f"/api/flows/{flow_id}/rollback/v2", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["current_version"] == "v4"


def test_rollback_missing_version_404(client, external_db):
    """回滚不存在的版本 → 404 中文错误。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = client.post("/api/flows", json={"name": "回滚404", "dsl": _make_flow_dsl()}, headers=headers).json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(f"/api/flows/{flow_id}/rollback/v99", headers=headers)
    assert r.status_code == 404
    assert "版本 v99 不存在" in r.json()["detail"]


def test_rollback_not_owned_404(client, external_db):
    """非归属用户回滚他人流程 → 404（统一不泄露存在性）。"""
    admin_headers = _auth(_login(client))
    # 管理员建两个普通用户：alice 建流程，bob 越权回滚
    for name in ("alice", "bob"):
        r = client.post("/api/users", json={"username": name, "password": "pass123456", "is_admin": False}, headers=admin_headers)
        assert r.status_code == 201, r.text
    alice_token = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"}).json()["access_token"]
    bob_token = client.post("/api/auth/login", json={"username": "bob", "password": "pass123456"}).json()["access_token"]
    alice_headers = _auth(alice_token)
    flow_id = client.post("/api/flows", json={"name": "alice流程", "dsl": _make_flow_dsl()}, headers=alice_headers).json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=alice_headers)

    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=_auth(bob_token))
    assert r.status_code == 404
    assert "资源不存在" in r.json()["detail"]

    # alice 自己可以回滚（对照：归属正常路径 200）
    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=alice_headers)
    assert r.status_code == 200, r.text


def test_rollback_deleted_flow_404(client, external_db):
    """已软删除（回收站）流程回滚 → 404。"""
    token = _login(client)
    headers = _auth(token)
    flow_id = client.post("/api/flows", json={"name": "回滚删除", "dsl": _make_flow_dsl()}, headers=headers).json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert client.delete(f"/api/flows/{flow_id}", headers=headers).status_code == 204
    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=headers)
    assert r.status_code == 404
    assert "资源不存在" in r.json()["detail"]


def test_rollback_writes_audit(client, external_db):
    """回滚写审计：action=rollback，detail 含新版本号 version + 目标版本 from_version。"""
    from app.db import SessionLocal
    from app.models import AuditLog

    token = _login(client)
    headers = _auth(token)
    flow_id = client.post("/api/flows", json={"name": "回滚审计", "dsl": _make_flow_dsl()}, headers=headers).json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "回滚审计", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v2
    client.post(f"/api/flows/{flow_id}/rollback/v1", headers=headers)

    with SessionLocal() as db:
        rows = db.query(AuditLog).filter(
            AuditLog.resource_type == "flow", AuditLog.resource_id == flow_id
        ).all()
    actions = [r.action for r in rows]
    assert "rollback" in actions, actions
    rb = [r for r in rows if r.action == "rollback"][-1]
    assert rb.detail["version"] == "v3"
    assert rb.detail["from_version"] == "v1"
    # 与手动 publish 同一条审计路径：detail 同时含流程名
    assert rb.detail["name"] == "回滚审计"


def test_invalid_dsl_rejected(client, external_db):
    token = _login(client)
    bad_dsl = {
        "nodes": [
            {"id": "a", "type": "transform", "config": {"operation": "compute", "expressions": []}},
            {"id": "b", "type": "transform", "config": {"operation": "compute", "expressions": []}},
        ],
        "edges": [
            {"id": "e1", "source": "a", "target": "b"},
            {"id": "e2", "source": "b", "target": "a"},  # 环
        ],
    }
    r = client.post("/api/flows", json={"name": "坏流程", "dsl": bad_dsl}, headers=_auth(token))
    assert r.status_code == 422


def test_flow_create_empty_dsl_ok(client, external_db):
    """P0-1 修复：新建流程允许空画布起步（「至少一个节点」校验推迟到发布/试运行）。"""
    token = _login(client)
    r = client.post("/api/flows", json={"name": "空画布", "dsl": {"nodes": [], "edges": []}}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    # 空流程可以保存（PUT 校验也放行空画布）
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "空画布", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 200
    # 但试运行仍会被拦截（校验后置，不是删除）：统一走 422 强制
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 422
    assert "至少需要一个节点" in r.json()["detail"]


def test_template_skeleton_null_datasource_readable_hint(client, external_db):
    """P1-4：模板骨架（sql_source 数据源为空）可保存；试运行给出可读提示而非 Pydantic 报错。"""
    token = _login(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post("/api/flows", json={"name": "模板骨架", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    # 保存放行（空数据源是合法中间态）
    r = client.put(f"/api/flows/{flow_id}", json={"name": "模板骨架", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 200, r.text
    # 试运行 → K2 起 200 + error 可读提示（不再 400；不是 Pydantic 的 datasource_id 类型错误）
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert "数据源未配置" in r.json()["error"]
    assert "ValidationError" not in r.json()["error"]


def test_flow_create_duplicate_ids_rejected(client, external_db):
    """空画布放行不能放松结构校验：节点 id 重复仍然拒绝。"""
    token = _login(client)
    dup_dsl = {
        "nodes": [
            {"id": "a", "type": "constant", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "a", "type": "constant", "config": {"fields": ["x"], "rows": [{"x": 2}]}},
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "重复id", "dsl": dup_dsl}, headers=_auth(token))
    assert r.status_code == 422


def test_write_sql_rejected_at_save(client, external_db):
    """写 SQL 必须在保存/发布时就被拦截，而不是等运行才失败。"""
    token = _login(client)
    bad_dsl = {
        "nodes": [
            {
                "id": "x",
                "type": "sql_source",
                "label": "x",
                "config": {"datasource_id": 1, "sql": "DELETE FROM users", "params": {}},
            }
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "恶意", "dsl": bad_dsl}, headers=_auth(token))
    assert r.status_code == 422
    assert "只允许 SELECT" in r.json()["detail"]


# ---------- 开放端口 ----------

def test_open_api_full_flow(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "北京大客户", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)

    # 创建 API Key（绑定该流程，限流 60/min）
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    raw_key = r.json()["key"]
    assert raw_key.startswith("ds_")

    # 调开放端口
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing"},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["count"] == 2
    assert result["records"][0]["customerName"] == "Alice"


def test_api_key_edit_patch(client, external_db):
    """A2: PATCH /api/apikeys/{id} 编辑 名称/限流/过期（Key 值不变），并兼容 ?enabled= 启停。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/apikeys",
        json={"name": "原始", "rate_limit_per_minute": 10},
        headers=headers,
    )
    assert r.status_code == 201
    kid = r.json()["id"]
    key_prefix = r.json()["key_prefix"]

    # 1) 编辑：改名称 + 限流 + 过期时间；Key 前缀（明文值不可见，前缀代表同一把 Key）不变
    r = client.patch(
        f"/api/apikeys/{kid}",
        json={"name": "改名", "rate_limit_per_minute": 500, "expires_at": "2030-01-01T00:00:00"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "改名"
    assert body["rate_limit_per_minute"] == 500
    assert body["expires_at"].startswith("2030-01-01")
    assert body["key_prefix"] == key_prefix

    # 2) 只传一个字段，其余不动；expires_at 显式 null → 清除过期（永久）
    r = client.patch(f"/api/apikeys/{kid}", json={"expires_at": None}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expires_at"] is None
    assert body["name"] == "改名"  # 未提交字段保持不变
    assert body["rate_limit_per_minute"] == 500

    # 3) 兼容旧用法：空 body + ?enabled= 启停
    r = client.patch(f"/api/apikeys/{kid}?enabled=false", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    r = client.patch(f"/api/apikeys/{kid}?enabled=true", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True

    # 4) 不存在的 key / 他人 key（经 get_owned_or_404）→ 404
    r = client.patch("/api/apikeys/99999", json={"name": "x"}, headers=headers)
    assert r.status_code == 404

    # 5) 编辑后仍可正常调用开放端口（Key 值未失效）
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    flow_id = client.post(
        "/api/flows", json={"name": "流程", "dsl": _make_flow_dsl()}, headers=headers
    ).json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post("/api/apikeys", json={"name": "绑定", "flow_id": flow_id}, headers=headers)
    bind_id, raw_key = r.json()["id"], r.json()["key"]
    client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing"},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    r = client.patch(f"/api/apikeys/{bind_id}", json={"rate_limit_per_minute": 999}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing"},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text


def test_open_api_wrong_key(client, external_db):
    r = client.post(
        "/api/open/1/v1",
        json={},
        headers={"Authorization": "Bearer ds_invalid"},
    )
    assert r.status_code == 401


def test_open_api_scope_enforced(client, external_db):
    """Key 绑定 flow A，不能调 flow B。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    for name in ("流程A", "流程B"):
        r = client.post("/api/flows", json={"name": name, "dsl": _make_flow_dsl()}, headers=headers)
        client.post(f"/api/flows/{r.json()['id']}/publish", headers=headers)

    r = client.post(
        "/api/apikeys",
        json={"name": "仅A", "flow_id": 1, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    # 调 A：OK
    r = client.post("/api/open/1/v1", json={"city": "Beijing"}, headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 200
    # 调 B：403
    r = client.post("/api/open/2/v1", json={"city": "Beijing"}, headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 403


def test_open_api_rate_limit(client, external_db):
    """限流：60/min 的 key，第 61 次请求应 429。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "限流", "flow_id": flow_id, "rate_limit_per_minute": 3},
        headers=headers,
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    for i in range(3):
        r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
        assert r.status_code == 200, f"第 {i+1} 次应成功"
    r = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
    assert r.status_code == 429


def test_open_api_expired_key(client, external_db):
    """过期 Key 拒绝。"""
    from datetime import datetime, timedelta, timezone

    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={
            "name": "过期",
            "flow_id": flow_id,
            "rate_limit_per_minute": 60,
            "expires_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        },
        headers=headers,
    )
    raw_key = r.json()["key"]
    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 403


def test_open_api_version_isolation(client, external_db):
    """v1 与 v2 行为隔离：新版本不影响旧版本 URL。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1: amount>=500

    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "F", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v2: amount>=1000

    r = client.post(
        "/api/apikeys",
        json={"name": "k", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    r1 = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
    r2 = client.post(f"/api/open/{flow_id}/v2", json={"city": "Beijing"}, headers=h)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["result"]["count"] == 2  # v1: 1200 + 880
    assert r2.json()["result"]["count"] == 1  # v2: 只有 1200
    assert r1.json()["meta"]["version"] == "v1"
    assert r2.json()["meta"]["version"] == "v2"


# ---------- A4: 登录页首启提示（无预填凭据，仅零用户时提示默认账号） ----------

def test_first_run_after_admin(client):
    """默认管理员已创建（init_db 后）→ 非首次运行，登录页不展示默认账号提示。"""
    r = client.get("/api/auth/first-run")
    assert r.status_code == 200
    assert r.json() == {"first_run": False}


def test_first_run_empty_db(tmp_path, monkeypatch):
    """系统尚无任何用户 → 首次运行（登录页据此提示默认账号）。"""
    meta_db = tmp_path / "meta_empty.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")

    from app import db as db_module
    from app import models  # noqa: F401  # 注册 ORM 表

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.Base.metadata.create_all(bind=db_module.engine)

    from app.main import app

    c = TestClient(app)
    r = c.get("/api/auth/first-run")
    assert r.status_code == 200
    assert r.json() == {"first_run": True}
