"""Run49-B API Key 删除前引用检查（绑定流程影响面）集成测试。

覆盖（对照验收清单）：
- refs 命中 flow_id 单流程模式：返回 {flows: [{id, name}], total: 1}；
- refs 命中 flow_ids 多流程白名单模式：并集去重、按流程 id 升序、名称正确；
- 无绑定（作用域为空 = 全部流程语义）→ total 0 / flows []；
- 越权 404：普通用户查他人 Key 的 refs 不泄露存在性（管理员全量）；
- 删除后 refs 为空：绑定流程软删除（回收站）后不再计入；
- 批量删除响应结构不变：无 include_flows 时仍为 {updated, deleted, skipped}，
  include_flows=true 时附加 flows 汇总（key_id → 绑定流程列表）。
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


def _login(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client, token: str, username: str, is_admin: bool = False) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, "pass123456")


def _make_flow(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_key(client, token: str, name: str, **scope) -> int:
    r = client.post("/api/apikeys", json={"name": name, **scope}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _refs(client, token: str, key_id: int):
    return client.get(f"/api/keys/{key_id}/refs", headers=_auth(token))


def test_refs_hits_flow_id_single_mode(client):
    """单流程作用域（flow_id）：refs 返回该流程 {id, name}，total=1。"""
    admin = _login(client, "admin", "admin123")
    fid = _make_flow(client, admin, "单流程绑定")
    kid = _make_key(client, admin, "K单流程", flow_id=fid)

    r = _refs(client, admin, kid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    assert body["flows"] == [{"id": fid, "name": "单流程绑定"}]


def test_refs_hits_flow_ids_whitelist_mode(client):
    """多流程白名单（flow_ids）：并集去重、按流程 id 升序、名称正确。"""
    admin = _login(client, "admin", "admin123")
    f1 = _make_flow(client, admin, "白名单A")
    f2 = _make_flow(client, admin, "白名单B")
    kid = _make_key(client, admin, "K白名单", flow_ids=[f2, f1, f2])  # 乱序 + 重复 id

    r = _refs(client, admin, kid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    assert body["flows"] == [
        {"id": f1, "name": "白名单A"},
        {"id": f2, "name": "白名单B"},
    ]


def test_refs_no_binding_returns_total_zero(client):
    """作用域为空（= 全部流程旧语义）：total 0 / flows []。"""
    admin = _login(client, "admin", "admin123")
    kid = _make_key(client, admin, "K无绑定")

    r = _refs(client, admin, kid)
    assert r.status_code == 200, r.text
    assert r.json() == {"total": 0, "flows": []}


def test_refs_unauthorized_404(client):
    """越权 404：普通用户查他人 Key 的 refs（管理员全量不受限）。"""
    admin = _login(client, "admin", "admin123")
    fid = _make_flow(client, admin, "他人流程")
    kid = _make_key(client, admin, "管理员Key", flow_id=fid)
    user = _make_user(client, admin, "user49b", is_admin=False)

    r = _refs(client, user, kid)
    assert r.status_code == 404, r.text

    # 管理员全量：他人 Key 的 refs 正常返回
    r = _refs(client, admin, kid)
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 1

    # 幽灵 Key 同样 404
    r = _refs(client, admin, 99999)
    assert r.status_code == 404, r.text


def test_refs_empty_after_flow_deleted(client):
    """绑定流程软删除（回收站）后 refs 为空：删除 Key 不再产生新的失效面。"""
    admin = _login(client, "admin", "admin123")
    fid = _make_flow(client, admin, "将被回收")
    kid = _make_key(client, admin, "K待回收", flow_id=fid)
    assert _refs(client, admin, kid).json()["total"] == 1

    r = client.delete(f"/api/flows/{fid}", headers=_auth(admin))
    assert r.status_code == 204, r.text

    body = _refs(client, admin, kid).json()
    assert body == {"total": 0, "flows": []}

    # 恢复流程后引用重新出现（绑定未随软删除丢失）
    r = client.post(f"/api/flows/{fid}/restore", headers=_auth(admin))
    assert r.status_code in (200, 201), r.text
    assert _refs(client, admin, kid).json()["total"] == 1


def test_batch_delete_response_structure_unchanged(client):
    """批量删除：无 include_flows 时响应结构不变；true 时附加 flows 汇总。"""
    admin = _login(client, "admin", "admin123")
    f1 = _make_flow(client, admin, "批删流程A")
    f2 = _make_flow(client, admin, "批删流程B")
    k1 = _make_key(client, admin, "批删K1", flow_id=f1)
    k2 = _make_key(client, admin, "批删K2", flow_ids=[f1, f2])
    k3 = _make_key(client, admin, "批删K3")  # 无绑定

    # 结构不变（默认）：恰好 {updated, deleted, skipped}
    r = client.post("/api/keys/batch-delete", json={"ids": [k1, k2, k3]}, headers=_auth(admin))
    assert r.status_code == 200, r.text
    assert set(r.json().keys()) == {"updated", "deleted", "skipped"}
    assert r.json() == {"updated": 0, "deleted": 3, "skipped": 0}

    # include_flows=true：附加 flows 汇总（key_id → 绑定流程）
    f3 = _make_flow(client, admin, "批删流程C")
    k4 = _make_key(client, admin, "批删K4", flow_id=f3)
    k5 = _make_key(client, admin, "批删K5", flow_ids=[f3])
    r = client.post(
        "/api/keys/batch-delete?include_flows=true",
        json={"ids": [k4, k5, 99999]},
        headers=_auth(admin),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] == 2 and body["skipped"] == 1
    assert {int(k): v for k, v in body["flows"].items()} == {
        k4: [{"id": f3, "name": "批删流程C"}],
        k5: [{"id": f3, "name": "批删流程C"}],
    }
