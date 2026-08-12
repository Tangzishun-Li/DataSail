"""Run42-C：流程发布版本备注（publish note）——版本历史可读的发布说明。

覆盖验收逐条：
- 发布带 note → 版本列表可见（note 落 FlowVersion.note，随 /versions 返回）；
- 发布不带 note → note 为 null（不填说明不报错，旧行为不变）；
- 回滚不带 note → 自动生成「回滚至 vX」文案；
- 回滚带自定义 note → 用自定义文案；
- note 超长（>500）→ 发布/回滚均 422；
- 审计 detail 合并 note（publish 与 rollback 同路径）；
- 旧库迁移：无 note 列的存量库 _migrate_columns 补列（NULL），幂等可重复执行。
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
                    "sql": "SELECT name FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"mapping": {"count": {"type": "count", "node": "n1"}}}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup_flow(client, token, external_db, name="备注测试") -> int:
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/flows", json={"name": name, "dsl": _make_flow_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish(client, token, flow_id, note=None):
    body = {"note": note} if note is not None else None
    return client.post(f"/api/flows/{flow_id}/publish", json=body, headers=_auth(token))


def _rollback(client, token, flow_id, version, note=None):
    body = {"note": note} if note is not None else None
    return client.post(f"/api/flows/{flow_id}/rollback/{version}", json=body, headers=_auth(token))


def test_publish_with_note_visible_in_versions(client, external_db):
    """发布带 note → 版本列表可见；再发布一版带不同 note，两版各自保留。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)

    r = _publish(client, token, flow_id, note="新增城市筛选规则")
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v1"

    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["mapping"] = {"count": {"type": "count", "node": "n1"}, "total": {"type": "count", "node": "n1"}}
    client.put(f"/api/flows/{flow_id}", json={"name": "备注测试", "dsl": dsl2}, headers=_auth(token))
    r = _publish(client, token, flow_id, note="输出加 total 计数")
    assert r.json()["version"] == "v2"

    versions = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    assert [v["version"] for v in versions] == ["v1", "v2"]
    assert versions[0]["note"] == "新增城市筛选规则"
    assert versions[1]["note"] == "输出加 total 计数"


def test_publish_without_note_none(client, external_db):
    """发布不带 note（请求体缺省/显式 null）→ note 为 null，旧调用方式不受影响。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)

    # 完全不传请求体（老客户端形态）
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    # 显式传 null
    r = _publish(client, token, flow_id, note=None)
    assert r.status_code == 200, r.text

    versions = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    assert [v["version"] for v in versions] == ["v1", "v2"]
    assert all(v["note"] is None for v in versions), versions


def test_rollback_auto_note(client, external_db):
    """回滚不带 note → 新版本自动生成「回滚至 vX」文案（版本历史可读）。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)
    assert _publish(client, token, flow_id, note="v1 说明").json()["version"] == "v1"
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["mapping"] = {"count": {"type": "count", "node": "n1"}, "extra": 1}
    client.put(f"/api/flows/{flow_id}", json={"name": "备注测试", "dsl": dsl2}, headers=_auth(token))
    assert _publish(client, token, flow_id, note="v2 说明").json()["version"] == "v2"

    r = _rollback(client, token, flow_id, "v1")
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v3"

    versions = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    assert [v["version"] for v in versions] == ["v1", "v2", "v3"]
    assert versions[2]["note"] == "回滚至 v1"
    # 历史版本 note 原样保留
    assert versions[0]["note"] == "v1 说明"
    assert versions[1]["note"] == "v2 说明"


def test_rollback_with_custom_note(client, external_db):
    """回滚带自定义 note → 用自定义文案（不覆盖自动文案）。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)
    assert _publish(client, token, flow_id).json()["version"] == "v1"
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["mapping"] = {"count": {"type": "count", "node": "n1"}, "extra": 1}
    client.put(f"/api/flows/{flow_id}", json={"name": "备注测试", "dsl": dsl2}, headers=_auth(token))
    assert _publish(client, token, flow_id).json()["version"] == "v2"

    r = _rollback(client, token, flow_id, "v1", note="客户要求退回旧逻辑")
    assert r.status_code == 200, r.text
    versions = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    assert versions[2]["note"] == "客户要求退回旧逻辑"


def test_note_too_long_422(client, external_db):
    """note 超 500 字符 → 发布/回滚均 422，且不产生版本。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)
    long_note = "长" * 501

    r = _publish(client, token, flow_id, note=long_note)
    assert r.status_code == 422, r.text
    # 恰好 500 字放行
    r = _publish(client, token, flow_id, note="长" * 500)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v1"

    r = _rollback(client, token, flow_id, "v1", note=long_note)
    assert r.status_code == 422, r.text
    # 422 未产生新版本
    versions = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    assert [v["version"] for v in versions] == ["v1"]


def test_audit_contains_note(client, external_db):
    """审计 detail 合并 note：publish 带 note 与 rollback 自动 note 均可见。"""
    from app.db import SessionLocal
    from app.models import AuditLog

    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)
    assert _publish(client, token, flow_id, note="首版发布").json()["version"] == "v1"
    dsl2 = _make_flow_dsl()
    dsl2["nodes"][1]["config"]["mapping"] = {"count": {"type": "count", "node": "n1"}, "extra": 1}
    client.put(f"/api/flows/{flow_id}", json={"name": "备注测试", "dsl": dsl2}, headers=_auth(token))
    assert _publish(client, token, flow_id, note="加 extra").json()["version"] == "v2"
    assert _rollback(client, token, flow_id, "v1").json()["version"] == "v3"

    with SessionLocal() as db:
        rows = db.query(AuditLog).filter(
            AuditLog.resource_type == "flow", AuditLog.resource_id == flow_id
        ).all()
    pub = [r for r in rows if r.action == "publish"]
    assert len(pub) == 2
    assert pub[0].detail["note"] == "首版发布"
    assert pub[1].detail["note"] == "加 extra"
    rb = [r for r in rows if r.action == "rollback"][-1]
    assert rb.detail["note"] == "回滚至 v1"
    assert rb.detail["from_version"] == "v1"
    assert rb.detail["version"] == "v3"


def test_migration_adds_note_column(tmp_path, monkeypatch):
    """旧 schema 库（无 note 列）→ _migrate_columns 补列，存量行 NULL；幂等。"""
    from app import db as db_module

    meta_db = tmp_path / "old.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE flows (
            id INTEGER PRIMARY KEY,
            name VARCHAR(128) NOT NULL,
            description TEXT,
            dsl JSON,
            owner_id INTEGER,
            created_at DATETIME,
            updated_at DATETIME,
            current_version VARCHAR(16),
            tags JSON,
            starred BOOLEAN NOT NULL DEFAULT 0,
            deleted_at DATETIME,
            open_disabled BOOLEAN NOT NULL DEFAULT 0
        );
        CREATE TABLE flow_versions (
            id INTEGER PRIMARY KEY,
            flow_id INTEGER NOT NULL,
            version VARCHAR(16) NOT NULL,
            dsl JSON,
            created_at DATETIME
        );
        INSERT INTO flow_versions (flow_id, version, dsl, created_at)
            VALUES (1, 'v1', '{}', '2026-08-01 10:00:00');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    db_module.configure(f"sqlite:///{meta_db}")
    db_module._migrate_columns()
    db_module._migrate_columns()  # 幂等：第二次执行不报错

    conn = sqlite3.connect(meta_db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(flow_versions)")}
    assert "note" in cols, cols
    row = conn.execute("SELECT note FROM flow_versions WHERE id = 1").fetchone()
    assert row[0] is None  # 存量行 NULL = 无说明，前端显示「—」
    conn.close()
