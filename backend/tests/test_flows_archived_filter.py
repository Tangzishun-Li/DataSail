"""M7 归档筛选修复回归：/api/flows?archived=true 只返回已归档流程。

背景：原实现 archived=true 时不过滤（返回全部），导致归档 tab 与全部 tab 同列表、
归档空态不可达。修复后按参数双向过滤（false=排除归档 / true=仅归档）。

覆盖：默认列表排除归档；?archived=true 仅返回归档流程；归档/取消归档后列表正确迁移。
"""
from __future__ import annotations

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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_archived_filter_both_directions(client):
    token = _login(client)
    headers = _auth(token)

    a = _create(client, token, "M7-普通A")
    b = _create(client, token, "M7-普通B")
    c = _create(client, token, "M7-归档C")

    # 初始：全部未归档 → 默认列表含全部 3 个
    r = client.get("/api/flows", headers=headers)
    assert r.status_code == 200
    names = {f["name"] for f in r.json()}
    assert names == {"M7-普通A", "M7-普通B", "M7-归档C"}, names

    # 归档 C → ?archived=true 仅返回 C（修复前会返回全部 3 个）
    r = client.patch(f"/api/flows/{c}", json={"archived": True}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.get("/api/flows?archived=true", headers=headers)
    assert r.status_code == 200
    got = {f["name"] for f in r.json()}
    assert got == {"M7-归档C"}, got

    # 默认列表同步减员
    r = client.get("/api/flows", headers=headers)
    assert {f["name"] for f in r.json()} == {"M7-普通A", "M7-普通B"}

    # 取消归档 → 归档列表为空、默认列表恢复
    r = client.patch(f"/api/flows/{c}", json={"archived": False}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.get("/api/flows?archived=true", headers=headers)
    assert r.json() == []
    r = client.get("/api/flows", headers=headers)
    assert {f["name"] for f in r.json()} == {"M7-普通A", "M7-普通B", "M7-归档C"}
