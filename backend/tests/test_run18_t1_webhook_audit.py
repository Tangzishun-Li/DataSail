"""T1 Webhook 生成/撤销零审计盲点（Run 18.5 安全审计完整性）。

背景：webhook token 即密钥（公开端 POST /api/webhook/{token} 不鉴权），
但 create_webhook/revoke_webhook 原本 write_audit = 0 次——apikeys/shares/
users 均有审计，webhook 是唯一凭据类资源盲点；且 create 替换旧 token 属
隐式撤销（旧 URL 立即失效），更应有留痕。

覆盖：
- 生成落 create 审计：resource=webhook、detail 含 flow_id/flow_name/replaced=false、IP、用户
- 替换旧 token（再次生成）→ replaced=true，旧 URL 立即失效
- 撤销落 revoke 审计：detail 含 flow_name + IP
- 无 webhook 撤销保持 204 幂等且不落审计（状态未变不产生噪音）
- 安全约定：token 明文不落审计 detail
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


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


def _auth(token: str, ip: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    if ip:
        headers["X-Forwarded-For"] = ip
    return headers


def _make_flow(client, token: str, name: str = "审计回归流程") -> int:
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a"], "rows": [{"a": 1}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_webhook(client, token: str, flow_id: int, ip: str | None = None) -> dict:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token, ip))
    assert r.status_code == 200, r.text
    return r.json()


def _webhook_audits(client) -> list:
    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "webhook")
            .order_by(AuditLog.id)
            .all()
        )
    return rows


# ============ 生成：create 审计（replaced=false） ============

def test_webhook_create_audits_with_replaced_false(client):
    token = _login(client)
    flow_id = _make_flow(client, token)

    resp = _create_webhook(client, token, flow_id, ip="9.9.9.9")
    assert "token" in resp and "url" in resp

    rows = _webhook_audits(client)
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "create"
    assert row.resource_type == "webhook"
    assert row.resource_id == flow_id
    assert row.detail["flow_id"] == flow_id
    assert row.detail["flow_name"] == "审计回归流程"
    assert row.detail["replaced"] is False
    assert row.ip == "9.9.9.9"
    assert row.user_id is not None  # 操作者留痕
    # 安全约定：token 明文（及任何密钥材料）绝不落审计
    assert "token" not in row.detail
    assert resp["token"] not in str(row.detail)


# ============ 替换：再次生成 → replaced=true，旧 URL 立即失效 ============

def test_webhook_rotate_audits_replaced_true_and_invalidates_old_url(client):
    token = _login(client)
    flow_id = _make_flow(client, token)

    first = _create_webhook(client, token, flow_id, ip="1.1.1.1")
    second = _create_webhook(client, token, flow_id, ip="2.2.2.2")
    assert first["token"] != second["token"]

    rows = _webhook_audits(client)
    assert len(rows) == 2
    assert [r.detail["replaced"] for r in rows] == [False, True]
    assert rows[1].ip == "2.2.2.2"
    assert rows[1].detail["flow_id"] == flow_id

    # 替换 = 隐式撤销：旧 token 公开触发 404，新 token 正常
    old_url = f"/api/webhook/{first['token']}"
    new_url = f"/api/webhook/{second['token']}"
    r = client.post(old_url, json={})
    assert r.status_code == 404
    r = client.post(new_url, json={})
    assert r.status_code == 200, r.text


# ============ 撤销：revoke 审计 + 无 webhook 幂等不落审计 ============

def test_webhook_revoke_audits_and_idempotent_noop_stays_silent(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    _create_webhook(client, token, flow_id, ip="3.3.3.3")

    r = client.delete(f"/api/flows/{flow_id}/webhook", headers=_auth(token, ip="4.4.4.4"))
    assert r.status_code == 204

    rows = _webhook_audits(client)
    assert len(rows) == 2  # create + revoke
    revoke = rows[-1]
    assert revoke.action == "revoke"
    assert revoke.resource_id == flow_id
    assert revoke.detail["flow_name"] == "审计回归流程"
    assert revoke.detail["username"] == "admin"
    assert revoke.ip == "4.4.4.4"

    # 无 webhook 再撤销：204 幂等，状态未变 → 不落审计噪音
    r = client.delete(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 204
    assert len(_webhook_audits(client)) == 2

    # 撤销后公开触发 404（密钥失效）
    r = client.post("/api/webhook/whatever-token", json={})
    assert r.status_code == 404


# ============ 归属隔离：审计与生成端点共用同一权限口径 ============

def test_webhook_audit_not_written_for_foreign_flow(client):
    """非归属用户生成/撤销 webhook 一律 404，且不产生审计（防探路）。"""
    token = _login(client)
    flow_id = _make_flow(client, token)

    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    t2 = _login(client, "alice", "pass123456")

    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(t2))
    assert r.status_code == 404
    r = client.delete(f"/api/flows/{flow_id}/webhook", headers=_auth(t2))
    assert r.status_code == 404

    assert _webhook_audits(client) == []
