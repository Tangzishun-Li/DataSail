"""C4 版本对比与回滚：DSL diff 纯函数单测 + API 集成测试。"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.engine.diff import diff_dsl


def _node(nid: str, ntype: str = "transform", label: str = "", config: dict | None = None, **extra) -> dict:
    n = {"id": nid, "type": ntype, "label": label, "config": config or {}}
    n.update(extra)
    return n


def _edge(eid: str, source: str, target: str, **extra) -> dict:
    e = {"id": eid, "source": source, "target": target}
    e.update(extra)
    return e


def _dsl(nodes: list[dict], edges: list[dict] | None = None, **extra) -> dict:
    d = {"nodes": nodes, "edges": edges or []}
    d.update(extra)
    return d


# ==================== 纯函数单测 ====================


def test_identical_dsl_empty_diff():
    d = _dsl([_node("n1", "sql_source", "查", {"datasource_id": 1, "sql": "SELECT 1"})], [_edge("e1", "n1", "n2")])
    out = diff_dsl(d, d)
    assert out["summary"] == {
        "nodes_added": 0, "nodes_removed": 0, "nodes_modified": 0,
        "edges_added": 0, "edges_removed": 0, "edges_modified": 0,
    }
    assert out["nodes"]["added"] == [] and out["nodes"]["removed"] == []
    assert out["edges"]["added"] == [] and out["edges"]["removed"] == []


def test_node_added_and_removed():
    a = _dsl([_node("n1", "sql_source", "查客户"), _node("n2", "output", "输出")], [_edge("e1", "n1", "n2")])
    b = _dsl([_node("n1", "sql_source", "查客户"), _node("n3", "transform", "过滤", {"operation": "filter"}), _node("n2", "output", "输出")], [_edge("e1", "n1", "n2")])
    out = diff_dsl(a, b)
    assert out["summary"]["nodes_added"] == 1
    assert out["summary"]["nodes_removed"] == 0
    assert out["nodes"]["added"][0]["id"] == "n3"
    assert out["nodes"]["added"][0]["type"] == "transform"
    # 反向：to 少了 n3 → removed
    out2 = diff_dsl(b, a)
    assert out2["summary"]["nodes_added"] == 0
    assert out2["summary"]["nodes_removed"] == 1
    assert out2["nodes"]["removed"][0]["id"] == "n3"
    assert out2["nodes"]["removed"][0]["config"] == {"operation": "filter"}


def test_config_field_level_changes():
    a = _dsl(
        [_node("n1", "sql_source", "查", {"datasource_id": 1, "sql": "SELECT * FROM t", "params": {"x": "input.x"}})],
        [],
    )
    b = _dsl(
        [_node("n1", "sql_source", "查", {"datasource_id": 1, "sql": "SELECT * FROM t WHERE a > 1", "params": {"x": "input.x"}})],
        [],
    )
    out = diff_dsl(a, b)
    assert out["summary"]["nodes_modified"] == 1
    mod = out["nodes"]["modified"][0]
    assert mod["id"] == "n1"
    assert mod["changes"] == [{"field": "config.sql", "before": "SELECT * FROM t", "after": "SELECT * FROM t WHERE a > 1"}]


def test_nested_list_field_change():
    a = _dsl([_node("n1", "transform", "过滤", {"operation": "filter", "rules": [{"expr": "amount >= 500"}]})], [])
    b = _dsl([_node("n1", "transform", "过滤", {"operation": "filter", "rules": [{"expr": "amount >= 1000"}]})], [])
    out = diff_dsl(a, b)
    assert out["nodes"]["modified"][0]["changes"] == [
        {"field": "config.rules[0].expr", "before": "amount >= 500", "after": "amount >= 1000"}
    ]


def test_label_and_type_change():
    a = _dsl([_node("n1", "transform", "旧名", {"operation": "filter"})], [])
    b = _dsl([_node("n1", "transform", "新名", {"operation": "filter"})], [])
    out = diff_dsl(a, b)
    fields = {c["field"]: c for c in out["nodes"]["modified"][0]["changes"]}
    assert fields["label"]["before"] == "旧名" and fields["label"]["after"] == "新名"

    c = _dsl([_node("n1", "branch", "条件", {"condition": "x > 1"})], [])
    out2 = diff_dsl(a, c)
    assert out2["summary"]["nodes_modified"] == 1
    fields2 = {ch["field"]: ch for ch in out2["nodes"]["modified"][0]["changes"]}
    assert fields2["type"]["before"] == "transform" and fields2["type"]["after"] == "branch"


def test_field_added_and_removed_marker():
    """字段新增只有 after、删除只有 before（区别于值为 None）。"""
    a = _dsl([_node("n1", "transform", "", {"operation": "limit", "limit": 10})], [])
    b = _dsl([_node("n1", "transform", "", {"operation": "limit", "limit": 10, "offset": 5})], [])
    out = diff_dsl(a, b)
    changes = out["nodes"]["modified"][0]["changes"]
    assert {"field": "config.offset", "after": 5} in changes
    assert all("before" not in c or c["field"] != "config.offset" for c in changes)

    out2 = diff_dsl(b, a)
    changes2 = out2["nodes"]["modified"][0]["changes"]
    assert {"field": "config.offset", "before": 5} in changes2


def test_null_vs_missing_distinguished():
    a = _dsl([_node("n1", "start", "", {"params": [{"name": "x", "type": "string", "required": False, "default": None}]})], [])
    b = _dsl([_node("n1", "start", "", {"params": [{"name": "x", "type": "string", "required": False, "default": 1}]})], [])
    out = diff_dsl(a, b)
    assert out["nodes"]["modified"][0]["changes"] == [
        {"field": "config.params[0].default", "before": None, "after": 1}
    ]


def test_edge_added_removed_and_condition_change():
    a = _dsl([_node("n1"), _node("n2")], [_edge("e1", "n1", "n2")])
    b = _dsl([_node("n1"), _node("n2"), _node("n3")], [_edge("e1", "n1", "n2"), _edge("e2", "n2", "n3")])
    out = diff_dsl(a, b)
    assert out["summary"]["edges_added"] == 1
    assert out["edges"]["added"][0] == {"id": "e2", "source": "n2", "target": "n3"}

    # 边改道（target 变化）
    c = _dsl([_node("n1"), _node("n2")], [_edge("e1", "n1", "n3")])
    out2 = diff_dsl(a, c)
    assert out2["summary"]["edges_modified"] == 1
    assert out2["edges"]["modified"][0]["id"] == "e1"
    assert out2["edges"]["modified"][0]["before"]["target"] == "n2"
    assert out2["edges"]["modified"][0]["after"]["target"] == "n3"

    # branch 条件边变化（true/false 路由）
    branch_a = _dsl([_node("n1", "branch", "", {"condition": "x"}), _node("n2"), _node("n3")],
                    [_edge("e1", "n1", "n2", condition=True), _edge("e2", "n1", "n3", condition=False)])
    branch_b = _dsl([_node("n1", "branch", "", {"condition": "x"}), _node("n2"), _node("n3")],
                    [_edge("e1", "n1", "n3", condition=True), _edge("e2", "n1", "n2", condition=False)])
    out3 = diff_dsl(branch_a, branch_b)
    assert out3["summary"]["edges_modified"] == 2


def test_position_ignored():
    """画布坐标变化不算流程变更。"""
    a = _dsl([_node("n1", "sql_source", "查", {"datasource_id": 1, "sql": "SELECT 1"}, position={"x": 0, "y": 0})], [])
    b = _dsl([_node("n1", "sql_source", "查", {"datasource_id": 1, "sql": "SELECT 1"}, position={"x": 999, "y": 999})], [])
    assert diff_dsl(a, b)["summary"]["nodes_modified"] == 0


def test_field_notes_ignored():
    a = _dsl([_node("n1")], [], field_notes={"name": "姓名"})
    b = _dsl([_node("n1")], [], field_notes={"name": "改过的姓名"})
    assert diff_dsl(a, b)["summary"]["nodes_modified"] == 0


# ==================== API 集成测试 ====================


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


def _flow_dsl() -> dict:
    """v1：查询 → 过滤(>=500) → 输出。"""
    return {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户",
             "config": {"datasource_id": 1, "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'", "params": {"city": "input.city"}}},
            {"id": "n2", "type": "transform", "label": "过滤",
             "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _setup_flow(client, token) -> int:
    """建库 + 建流程 + 发布 v1 → 改 DSL 发布 v2。返回 flow_id。"""
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(client.app.state) if False else ""}},
        headers=headers,
    )
    return 0


def test_diff_api_between_versions(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "对比流", "dsl": _flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1

    # 改：过滤阈值、删一条边、加一个节点 → 发布 v2
    dsl2 = _flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    dsl2["nodes"].append({"id": "n4", "type": "transform", "label": "排序", "config": {"operation": "sort", "sort_by": [{"field": "amount", "order": "desc"}]}})
    dsl2["edges"] = dsl2["edges"][:1]  # 删掉 e2（过滤 → 输出）
    dsl2["edges"].append({"id": "e3", "source": "n2", "target": "n4"})
    client.put(f"/api/flows/{flow_id}", json={"name": "对比流", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v2

    # diff v1 → v2
    r = client.get(f"/api/flows/{flow_id}/versions/v2/diff?against=v1", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["from_version"] == "v1" and data["to_version"] == "v2"
    assert data["summary"]["nodes_added"] == 1
    assert data["summary"]["nodes_modified"] == 1
    assert data["summary"]["edges_added"] == 1
    assert data["summary"]["edges_removed"] == 1
    assert data["nodes"]["added"][0]["id"] == "n4"
    mod = data["nodes"]["modified"][0]
    assert mod["id"] == "n2"
    assert mod["changes"] == [{"field": "config.rules[0].expr", "before": "amount >= 500", "after": "amount >= 1000"}]
    assert data["edges"]["removed"][0]["id"] == "e2"
    assert data["edges"]["added"][0]["id"] == "e3"

    # 反向 diff v2 → v1：增删互换
    r = client.get(f"/api/flows/{flow_id}/versions/v1/diff?against=v2", headers=headers)
    data = r.json()
    assert data["summary"]["nodes_removed"] == 1
    assert data["summary"]["nodes_added"] == 0


def test_diff_api_against_current_draft(client, external_db):
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "草稿对比", "dsl": _flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1

    # 草稿与 v1 一致 → 空 diff
    r = client.get(f"/api/flows/{flow_id}/versions/v1/diff", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["nodes_added"] == 0
    assert r.json()["summary"]["nodes_modified"] == 0

    # 草稿加节点后：diff v1 → 草稿（version=current，against=v1）→ added 1
    dsl2 = _flow_dsl()
    dsl2["nodes"].append({"id": "n9", "type": "constant", "label": "常量", "config": {"rows": []}})
    client.put(f"/api/flows/{flow_id}", json={"name": "草稿对比", "dsl": dsl2}, headers=headers)
    r = client.get(f"/api/flows/{flow_id}/versions/current/diff?against=v1", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["from_version"] == "v1" and r.json()["to_version"] == "current"
    assert r.json()["summary"]["nodes_added"] == 1
    assert r.json()["nodes"]["added"][0]["id"] == "n9"


def test_diff_unknown_version_404(client):
    token = _login(client)
    headers = _auth(token)
    r = client.post("/api/flows", json={"name": "无版本", "dsl": _flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    r = client.get(f"/api/flows/{flow_id}/versions/v9/diff?against=current", headers=headers)
    assert r.status_code == 404
    assert "v9" in r.json()["detail"]


def test_rollback_publishes_new_version_and_keeps_history(client, external_db):
    """X2：回滚 = 历史版本 DSL 覆盖当前 DSL + 递增发布（「回滚并发布 vN+1」）。

    回滚到 v1 后 current_version 直接变 v3（不需要再手动 publish），
    历史版本 v1/v2 原样保留；之后手动发布 → v4。
    """
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "回滚流", "dsl": _flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1

    dsl2 = _flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "回滚流", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v2

    # 回滚到 v1：DSL 变回 v1 内容，且立即发布为新版本 v3（current_version 递增）
    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["version"] == "v3"
    assert data["from_version"] == "v1"
    assert data["current_version"] == "v3"
    assert data["dsl"]["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 500"}]

    # 版本历史保留 v1/v2，新增 v3（内容 = v1）
    versions = client.get(f"/api/flows/{flow_id}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == ["v1", "v2", "v3"]
    v3_dsl = client.get(f"/api/flows/{flow_id}/versions/v3/dsl", headers=headers).json()
    assert v3_dsl["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 500"}]

    # 回滚后继续手动发布 → v4
    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.json()["version"] == "v4"

    # 回滚到不存在的版本 → 404
    r = client.post(f"/api/flows/{flow_id}/rollback/v99", headers=headers)
    assert r.status_code == 404


def test_rollback_uses_exact_version_dsl(client, external_db):
    """X2：回滚出的新版本 DSL 与目标版本逐字节一致（不注入当前草稿的 field_notes）。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    dsl = _flow_dsl()
    r = client.post("/api/flows", json={"name": "备注流", "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1（无 field_notes）

    # 草稿加字段字典后发布 v2
    dsl2 = _flow_dsl()
    dsl2["field_notes"] = {"amount": "金额", "city": "城市"}
    client.put(f"/api/flows/{flow_id}", json={"name": "备注流", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)

    # 回滚到 v1（该版本无 field_notes）→ 新版本 DSL 与 v1 完全一致（不带当前草稿的备注）
    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=headers)
    assert r.status_code == 200, r.text
    v1_dsl = client.get(f"/api/flows/{flow_id}/versions/v1/dsl", headers=headers).json()
    assert r.json()["dsl"] == v1_dsl
    assert "field_notes" not in r.json()["dsl"]


def test_rollback_old_url_still_works(client, external_db):
    """验收：回滚 + 再发布后，旧版本 URL 行为不变。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "URL流", "dsl": _flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v1: >=500

    dsl2 = _flow_dsl()
    dsl2["nodes"][1]["config"]["rules"] = [{"expr": "amount >= 1000"}]
    client.put(f"/api/flows/{flow_id}", json={"name": "URL流", "dsl": dsl2}, headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v2: >=1000

    client.post(f"/api/flows/{flow_id}/rollback/v1", headers=headers)
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)  # v3 = v1 内容

    r = client.post(
        "/api/apikeys",
        json={"name": "k", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    r1 = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=h)
    r2 = client.post(f"/api/open/{flow_id}/v2", json={"city": "Beijing"}, headers=h)
    r3 = client.post(f"/api/open/{flow_id}/v3", json={"city": "Beijing"}, headers=h)
    assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200
    assert r1.json()["result"]["count"] == 2  # v1/v3: >=500 → Alice+Carol
    assert r2.json()["result"]["count"] == 1  # v2: >=1000 → Alice
    assert r3.json()["result"]["count"] == 2
    assert r1.json()["meta"]["version"] == "v1"
    assert r3.json()["meta"]["version"] == "v3"
