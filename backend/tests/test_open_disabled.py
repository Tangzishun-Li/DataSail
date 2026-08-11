"""Run27-E 开放端口「下架/恢复」：flow 级 open_disabled 开关的触发拦截与生命周期。

覆盖验收标准：
1) 下架后触发被拒：POST/GET /api/open/{id}/{version} 返回 409 + 明确「已下架」信息，
   且不写运行历史（拦截发生在 start_run 之前）；
2) 恢复后可调：open-enable 后原 URL 直接 200，无需重新发布；
3) 审计记录：open_disable / open_enable 两个动作落 audit_logs（带流程名/版本）；
4) 调度不受影响：下架期间定时任务「立即运行」照常成功；
5) 幂等 + 归属：重复下架不报错；非归属用户操作 404（get_owned_or_404 语义）。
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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_dsl() -> dict:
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
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup_published_flow(client, token, external_db, key: bool = True) -> tuple[int, str, str]:
    """数据源 + 流程 + 发布 v1 + （可选）API Key。返回 (flow_id, version, key 明文)。"""
    r = client.post(
        "/api/datasources",
        json={"name": "示例库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/flows", json={"name": "城市客户查询", "description": "", "dsl": _make_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    version = r.json()["version"]
    key_plain = ""
    if key:
        r = client.post(
            "/api/apikeys",
            json={"name": "冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 600},
            headers=_auth(token),
        )
        assert r.status_code == 201, r.text
        key_plain = r.json()["key"]
    return flow_id, version, key_plain


def _key_headers(key_plain: str) -> dict:
    return {"Authorization": f"Bearer {key_plain}"}


def _open_url(flow_id: int, version: str) -> str:
    return f"/api/open/{flow_id}/{version}"


def _run_count(client, token, flow_id: int) -> int:
    """开放端口触发写入的 flow_runs 行数（简化：直接查库）。"""
    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        return db.query(FlowRun).filter(FlowRun.flow_id == flow_id).count()


def test_open_disable_blocks_trigger(client, external_db):
    """下架后 POST/GET 触发均 409 + 明确「已下架」；且不写运行历史。"""
    token = _login(client)
    flow_id, version, key_plain = _setup_published_flow(client, token, external_db)
    url = _open_url(flow_id, version)

    # 下架前可调（200）
    r = client.post(url, json={"city": "Beijing"}, headers=_key_headers(key_plain))
    assert r.status_code == 200, r.text
    assert r.json()["result"]["records"][0]["name"] == "Alice"

    # 下架
    r = client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["open_disabled"] is True
    # FlowOut 透出：详情/列表同样可见开关
    r = client.get(f"/api/flows/{flow_id}", headers=_auth(token))
    assert r.json()["open_disabled"] is True

    # 下架后 POST 触发 → 409 + 明确信息
    r = client.post(url, json={"city": "Beijing"}, headers=_key_headers(key_plain))
    assert r.status_code == 409, r.text
    assert "已下架" in r.json()["detail"], r.text
    # 下架后 GET 触发同样 409
    r = client.get(url, headers=_key_headers(key_plain))
    assert r.status_code == 409, r.text
    assert "已下架" in r.json()["detail"], r.text

    # 拦截发生在 start_run 之前 → 不写运行历史（此前仅 1 次成功调用）
    assert _run_count(client, token, flow_id) == 1


def test_open_enable_restores_without_republish(client, external_db):
    """恢复后原 URL 立即可调（200），无需重新发布。"""
    token = _login(client)
    flow_id, version, key_plain = _setup_published_flow(client, token, external_db)
    url = _open_url(flow_id, version)

    client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(token))
    assert client.post(url, json={"city": "Beijing"}, headers=_key_headers(key_plain)).status_code == 409

    r = client.post(f"/api/flows/{flow_id}/open-enable", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["open_disabled"] is False

    # 恢复后原版本 URL 直接 200
    r = client.post(url, json={"city": "Beijing"}, headers=_key_headers(key_plain))
    assert r.status_code == 200, r.text
    assert r.json()["result"]["count"] == 2  # Beijing: Alice + Carol

    # 登录态调用路径同样受开关约束（key 路径已覆盖，登录态补一发）
    client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(token))
    r = client.post(url, json={"city": "Beijing"}, headers=_auth(token))
    assert r.status_code == 409, r.text
    client.post(f"/api/flows/{flow_id}/open-enable", headers=_auth(token))
    r = client.get(url + "?city=Beijing", headers=_auth(token))
    assert r.status_code == 200, r.text


def test_open_disable_audit_and_idempotent(client, external_db):
    """open_disable / open_enable 审计落库（含流程名/版本）；重复下架幂等。"""
    token = _login(client)
    flow_id, version, _ = _setup_published_flow(client, token, external_db)

    client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(token))
    # 幂等：已下架再次下架 → 200 且开关保持 True
    r = client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["open_disabled"] is True
    client.post(f"/api/flows/{flow_id}/open-enable", headers=_auth(token))

    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "flow", AuditLog.resource_id == flow_id)
            .order_by(AuditLog.id)
            .all()
        )
    by_action = [r.action for r in rows]
    assert by_action.count("open_disable") == 2  # 两次下架各记一条
    assert by_action.count("open_enable") == 1
    dis = [r for r in rows if r.action == "open_disable"][0]
    assert dis.detail["name"] == "城市客户查询"
    assert dis.detail["version"] == version
    assert dis.detail["username"] == "admin"


def test_open_disable_schedule_unaffected(client, external_db):
    """下架期间定时任务照常执行（调度触发路径不经开放端口检查）。"""
    token = _login(client)
    flow_id, version, _ = _setup_published_flow(client, token, external_db, key=False)

    # 创建调度（每天 09:00）
    r = client.post(
        "/api/schedules",
        json={
            "name": "每日汇总",
            "flow_id": flow_id,
            "version": version,
            "cron": "0 9 * * *",
            "params": {"city": "Beijing"},
            "enabled": True,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    # 下架开放端口
    assert client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(token)).status_code == 200

    # 调度「立即运行」照常成功（不受下架影响）
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["row_count"] == 2

    # 历史运行有记录（该端点本身即 source=schedule 过滤视图）
    r = client.get(f"/api/schedules/{sid}/runs", headers=_auth(token))
    assert r.status_code == 200
    runs = r.json()
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"

    # 调度器到期 tick 路径同样不受影响
    from datetime import datetime, timedelta, timezone

    from app import db as db_module
    from app.models import FlowSchedule
    from app.scheduler import tick_due_schedules

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
        db.commit()
    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "ok"


def test_open_disable_ownership(client, external_db):
    """非归属用户（普通用户，非管理员）操作下架/恢复 → 404（资源不存在语义）。"""
    admin_token = _login(client, "admin", "admin123")
    flow_id, version, _ = _setup_published_flow(client, admin_token, external_db, key=False)

    # 建普通用户并登录
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    alice_token = _login(client, "alice", "pass123456")

    assert client.post(f"/api/flows/{flow_id}/open-disable", headers=_auth(alice_token)).status_code == 404
    assert client.post(f"/api/flows/{flow_id}/open-enable", headers=_auth(alice_token)).status_code == 404
    # 越权后开关未被改动
    r = client.get(f"/api/flows/{flow_id}", headers=_auth(admin_token))
    assert r.json()["open_disabled"] is False
