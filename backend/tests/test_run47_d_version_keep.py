"""Run47-D：流程版本数上限与自动清理（版本表无界膨胀治理）。

覆盖验收逐条：
- 发布第 N+1 个版本时最旧版本被删（默认 keep=50：发 52 版只剩最近 50 行）；
- keep_count 配置生效（管理端 PUT flow-version-keep=10 → 发 12 版只剩 10 行；
  低于 10 的写入 422 不落库；非管理员 403；写审计）；
- 回滚发布（X2「回滚并发布 vN+1」）同样走 _publish_version 裁剪（无单独处理）；
- 不误删最新版本（current_version 永远在保留集内）；
- 存量库超限流程在下次发布时自动收敛（懒性收敛，无迁移脚本）——直接向
  flow_versions 塞 60 行后发 v61，只剩最新 50 行。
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


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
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


def _setup_flow(client, token, external_db, name="版本上限测试") -> int:
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/flows", json={"name": name, "dsl": _make_flow_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish(client, token, flow_id, n=1) -> str:
    """连续发布 n 次，返回最后一次的版本号。"""
    version: str | None = None
    for _ in range(n):
        r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
        assert r.status_code == 200, r.text
        version = r.json()["version"]
    assert version is not None
    return version


def _version_nums(client, token, flow_id) -> list[int]:
    """版本列表 → 数字序（版本号字符串字典序会错排 v10 < v2，统一按 int 排）。"""
    vs = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    return sorted(int(v["version"][1:]) for v in vs)


def test_publish_n_plus_1_trims_oldest(client, external_db):
    """默认 keep=50：发第 51 版起最旧版本被删；52 版后只剩 v3..v52（不误删最新）。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)

    version = _publish(client, token, flow_id, n=52)
    assert version == "v52"

    nums = _version_nums(client, token, flow_id)
    assert len(nums) == 50, nums
    assert nums == list(range(3, 53)), nums  # v1/v2 被裁掉，v52（最新）保留
    # 不误删最新版本：current_version 指向 v52，且仍在版本表
    flow = client.get(f"/api/flows/{flow_id}", headers=_auth(token)).json()
    assert flow["current_version"] == "v52"


def test_keep_count_config_effective(client, external_db):
    """keep_count 配置生效：调成 10 后发 12 版，只剩最新 10 行。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)

    r = client.put("/api/settings/flow-version-keep", json={"flow_version_keep_count": 10}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["flow_version_keep_count"] == 10

    version = _publish(client, token, flow_id, n=12)
    assert version == "v12"
    nums = _version_nums(client, token, flow_id)
    assert len(nums) == 10, nums
    assert nums == list(range(3, 13)), nums


def test_rollback_publish_also_trims(client, external_db):
    """回滚发布（X2「回滚并发布 vN+1」）共用裁剪：v11 落地时最旧 v1 被删。"""
    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)
    assert client.put(
        "/api/settings/flow-version-keep", json={"flow_version_keep_count": 10}, headers=_auth(token)
    ).status_code == 200

    assert _publish(client, token, flow_id, n=10) == "v10"
    assert _version_nums(client, token, flow_id) == list(range(1, 11))

    # 回滚到 v1 → 生成 v11；裁剪后保留 v2..v11（v1 是回滚源，回滚后随本次发布被裁）
    r = client.post(f"/api/flows/{flow_id}/rollback/v1", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "v11"
    assert r.json()["current_version"] == "v11"

    nums = _version_nums(client, token, flow_id)
    assert len(nums) == 10, nums
    assert nums == list(range(2, 12)), nums
    # 回滚出的新版本仍在（最新版本不被误删）
    vs = client.get(f"/api/flows/{flow_id}/versions", headers=_auth(token)).json()
    assert any(v["version"] == "v11" and v["note"] == "回滚至 v1" for v in vs)


def test_existing_over_limit_converges(client, external_db):
    """存量库超限：60 行老版本 + current_version=v60，发布 v61 时懒性收敛到 50 行。"""
    from app.db import SessionLocal
    from app.models import Flow, FlowVersion

    token = _login(client)
    flow_id = _setup_flow(client, token, external_db)

    # 直接塞 60 个历史版本行（模拟老库无上限时代积累的超限数据）
    with SessionLocal() as db:
        flow = db.get(Flow, flow_id)
        for n in range(1, 61):
            db.add(FlowVersion(flow_id=flow_id, version=f"v{n}", dsl=flow.dsl or {}))
        flow.current_version = "v60"
        db.commit()

    # 发布 v61：本次发布即收敛到最新 50 行（v12..v61）
    version = _publish(client, token, flow_id)
    assert version == "v61"
    nums = _version_nums(client, token, flow_id)
    assert len(nums) == 50, nums
    assert nums == list(range(12, 62)), nums


def test_setting_endpoint_validation_and_audit(client, external_db):
    """配置端点：默认 50；PUT 10 生效并写审计；低于 10 → 422 不落库；非管理员 403。"""
    token = _login(client)
    _setup_flow(client, token, external_db)

    # 默认值
    r = client.get("/api/settings/flow-version-keep", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"flow_version_keep_count": 50}

    # 低于下限：422 不落库
    for bad in (9, 0, -1):
        r = client.put("/api/settings/flow-version-keep", json={"flow_version_keep_count": bad}, headers=_auth(token))
        assert r.status_code == 422, r.text
    r = client.get("/api/settings/flow-version-keep", headers=_auth(token))
    assert r.json() == {"flow_version_keep_count": 50}  # 非法值未落库

    # 合法写入 + 审计
    r = client.put("/api/settings/flow-version-keep", json={"flow_version_keep_count": 20}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"flow_version_keep_count": 20}

    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "setting", AuditLog.action == "update")
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert row is not None
    assert row.detail["key"] == "flow_version_keep_count"
    assert row.detail["value"] == 20
    assert row.detail["requested"] == 20

    # 非管理员：403
    r = client.post("/api/users", json={"username": "alice", "password": "alice123", "is_admin": False}, headers=_auth(token))
    assert r.status_code in (200, 201), r.text
    alice = _login(client, "alice", "alice123")
    assert client.get("/api/settings/flow-version-keep", headers=_auth(alice)).status_code == 403
    assert client.put(
        "/api/settings/flow-version-keep", json={"flow_version_keep_count": 10}, headers=_auth(alice)
    ).status_code == 403


def test_multi_flow_isolation(client, external_db):
    """裁剪只影响目标流程：另一流程的版本行不受牵连。"""
    token = _login(client)
    flow_a = _setup_flow(client, token, external_db, name="流程A")
    flow_b = _setup_flow(client, token, external_db, name="流程B")
    assert client.put(
        "/api/settings/flow-version-keep", json={"flow_version_keep_count": 10}, headers=_auth(token)
    ).status_code == 200

    assert _publish(client, token, flow_a, n=12) == "v12"  # A 触发裁剪
    assert _publish(client, token, flow_b, n=3) == "v3"  # B 未超限

    assert len(_version_nums(client, token, flow_a)) == 10
    assert _version_nums(client, token, flow_b) == [1, 2, 3]
