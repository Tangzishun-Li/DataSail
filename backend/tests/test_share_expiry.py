"""Run 19-B 分享有效期可配置：POST /api/flows/{id}/share 的 expires_days 参数。

覆盖验收点：
- 不传 body → 缺省 7 天不变（向后兼容）
- expires_days=30 → 生效（expires_at ≈ now + 30 天）
- 非法值（白名单外 / 非 int）→ 422
- expires_days=null → 永久（expires_at=None）且公开视图正常；
  /api/shares 一览 remaining_days == -1（前端据此显示「长期有效」）
- expires_days=0 → 同样永久
- 审计 share_create 携带 expires_days 字段（与 {"name","renewed"} 并存）
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient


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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _make_flow(client, token: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": "有效期冒烟", "description": "Run19-B", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _parse(iso: str) -> datetime:
    """ISO 串 → aware datetime；SQLite 读回为 naive，按 UTC 补时区（与 share.is_expired 同约定）。"""
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _assert_around(expires_iso: str, days: int) -> None:
    """expires_at 应落在 now+days 的 ±1 小时窗口内（SQLite 精度 / 执行耗时容差）。"""
    expires = _parse(expires_iso)
    now = datetime.now(timezone.utc)
    assert timedelta(days=days - 1, hours=23) < expires - now < timedelta(days=days, hours=1), (
        f"expires_at={expires_iso} 不在 now+{days}d 附近"
    )


def test_default_expiry_still_7_days(client):
    """不传 body：缺省 7 天不变（向后兼容旧客户端）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = client.post(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.status_code == 200, r.text
    _assert_around(r.json()["expires_at"], 7)
    # 公开只读视图正常
    assert client.get(f"/share/{r.json()['token']}").status_code == 200


def test_empty_body_default_7_days(client):
    """空 JSON body {}：同样缺省 7 天（未携带 expires_days 字段）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = client.post(f"/api/flows/{fid}/share", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    _assert_around(r.json()["expires_at"], 7)


def test_expires_days_30_effective(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = client.post(f"/api/flows/{fid}/share", json={"expires_days": 30}, headers=_auth(token))
    assert r.status_code == 200, r.text
    _assert_around(r.json()["expires_at"], 30)


def test_invalid_expires_days_422(client):
    """白名单外数值 → 422；非 int 类型 → FastAPI 校验 422。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    for bad in (3, 8, -1, 999, 365.5):
        r = client.post(f"/api/flows/{fid}/share", json={"expires_days": bad}, headers=_auth(token))
        assert r.status_code == 422, f"expires_days={bad} 应 422，实际 {r.status_code}: {r.text}"
    r = client.post(f"/api/flows/{fid}/share", json={"expires_days": "abc"}, headers=_auth(token))
    assert r.status_code == 422, r.text
    # 422 不产生分享（流程仍无分享记录）
    assert client.get(f"/api/flows/{fid}/share", headers=_auth(token)).status_code == 404


def test_null_permanent_and_view_ok(client):
    """expires_days=null → 永不过期：expires_at=None，公开视图正常，一览 remaining_days=-1。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = client.post(f"/api/flows/{fid}/share", json={"expires_days": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["expires_at"] is None
    # 公开视图正常（is_expired 对 None 返回 False）
    assert client.get(f"/share/{r.json()['token']}").status_code == 200
    # 一览契约：remaining_days == -1（前端据此显示「长期有效」）
    items = client.get("/api/shares", headers=_auth(token)).json()
    mine = [i for i in items if i["flow_id"] == fid]
    assert len(mine) == 1
    assert mine[0]["expires_at"] is None
    assert mine[0]["remaining_days"] == -1


def test_zero_means_permanent(client):
    """expires_days=0 → 与 null 同义：永不过期。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = client.post(f"/api/flows/{fid}/share", json={"expires_days": 0}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["expires_at"] is None


def test_share_create_audit_records_expires_days(client):
    """审计 share_create 携带 expires_days（与 {"name","renewed"} 并存）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token)
    client.post(f"/api/flows/{fid}/share", json={"expires_days": 30}, headers=_auth(token))
    r = client.get(f"/api/admin/audit-logs?resource=flow_share&action=share_create", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert items and items[0]["detail"]["expires_days"] == 30
    assert items[0]["detail"]["name"] == "有效期冒烟"
    assert items[0]["detail"]["renewed"] is False
    # 长期有效（null）也如实记录
    client.post(f"/api/flows/{fid}/share", json={"expires_days": None}, headers=_auth(token))
    r = client.get(f"/api/admin/audit-logs?resource=flow_share&action=share_create", headers=_auth(token))
    items = r.json()["items"]
    assert items[0]["detail"]["expires_days"] is None
    assert items[0]["detail"]["renewed"] is True
