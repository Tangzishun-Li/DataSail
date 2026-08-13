"""Run54-E 分享链接批量撤销——POST /api/shares/batch-revoke。

覆盖验收点：
- 批量撤销成功：多选几条 → {revoked: N, skipped: []}，分享行物理删除、原公开链接 404、
  一览只剩未撤销的
- 部分越权/不存在 skipped：他人流程 forbidden、不存在流程 not_found 计入 skipped 不整体失败；
  本人流程正常撤销（200 + revoked 计数）
- 重复 id 去重：同一请求 [f1, f1, f2] 只处理一次 → revoked 2
- 无分享流程 skipped(no_share)；全部被跳过 → 404（审计仍留痕 count=0）
- 空 ids 422 / 超过 100 条 422 / ids 非数组 422；未登录 401
- 审计落库：action=share_revoke_batch 一行，detail 记 count/skipped/flow_ids，
  不落 token/token_prefix 等分享凭证
- 管理员可撤销他人流程的分享（can_access 全量口径，与单条 DELETE 一致）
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


def _admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _make_flow(client, token: str, name: str) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "Run54-E", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _share(client, token: str, flow_id: int) -> dict:
    r = client.post(f"/api/flows/{flow_id}/share", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _batch_revoke(client, token: str, ids: list) -> tuple[int, dict]:
    r = client.post("/api/shares/batch-revoke", json={"ids": ids}, headers=_auth(token))
    return r.status_code, (r.json() if r.content else {})


def _list_shares(client, token: str) -> list:
    r = client.get("/api/shares", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _share_rows(client, flow_id: int) -> int:
    """直读库中该流程的分享行数（撤销后应为 0）。"""
    from app import db as db_module
    from app.models import FlowShare

    with db_module.SessionLocal() as db:
        return db.query(FlowShare).filter(FlowShare.flow_id == flow_id).count()


def _audit_rows(client, action: str) -> list[dict]:
    from app import db as db_module
    from app.models import AuditLog

    with db_module.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.action == action)
            .order_by(AuditLog.id.asc())
            .all()
        )
        return [
            {"detail": r.detail, "resource_type": r.resource_type, "resource_id": r.resource_id}
            for r in rows
        ]


# ============ 批量撤销成功 ============


def test_batch_revoke_success(client):
    """3 条分享撤销 2 条：{revoked: 2, skipped: []}；行物理删除、原链接 404、一览剩 1 条。"""
    token = _admin_token(client)
    f1 = _make_flow(client, token, "批撤甲")
    f2 = _make_flow(client, token, "批撤乙")
    f3 = _make_flow(client, token, "批撤丙")
    s1 = _share(client, token, f1)
    s2 = _share(client, token, f2)
    s3 = _share(client, token, f3)
    assert len(_list_shares(client, token)) == 3

    st, body = _batch_revoke(client, token, [f1, f2])
    assert st == 200, body
    assert body == {"revoked": 2, "skipped": []}

    # 行物理删除：撤销的 2 条分享行没了，f3 仍在；公开链接分别 404 / 200
    assert _share_rows(client, f1) == 0
    assert _share_rows(client, f2) == 0
    assert _share_rows(client, f3) == 1
    assert client.get(f"/share/{s1['token']}").status_code == 404
    assert client.get(f"/share/{s2['token']}").status_code == 404
    assert client.get(f"/share/{s3['token']}").status_code == 200
    # 一览只剩未撤销的
    assert [it["flow_id"] for it in _list_shares(client, token)] == [f3]


def test_batch_revoke_partial_skipped(client):
    """部分越权/不存在：他人流程 forbidden + 不存在 not_found 计入 skipped，本人流程正常撤销。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    bob = _login(client, "bob", "pass123456")

    f_bob = _make_flow(client, bob, "bob的流程")
    _share(client, bob, f_bob)
    f_admin = _make_flow(client, admin, "admin的流程")
    _share(client, admin, f_admin)

    # bob 批量撤销 [自己的, 管理员的, 不存在的]
    st, body = _batch_revoke(client, bob, [f_bob, f_admin, 999999])
    assert st == 200, body
    assert body["revoked"] == 1
    reasons = {it["flow_id"]: it["reason"] for it in body["skipped"]}
    assert reasons == {f_admin: "forbidden", 999999: "not_found"}

    # 自己的被撤销、管理员的分享安然无恙
    assert _share_rows(client, f_bob) == 0
    assert _share_rows(client, f_admin) == 1
    assert len(_list_shares(client, bob)) == 0
    assert len(_list_shares(client, admin)) == 1


def test_batch_revoke_duplicate_ids_deduped(client):
    """同一请求重复 id 只处理一次：{revoked: 2} 而非 3。"""
    token = _admin_token(client)
    f1 = _make_flow(client, token, "去重甲")
    f2 = _make_flow(client, token, "去重乙")
    _share(client, token, f1)
    _share(client, token, f2)

    st, body = _batch_revoke(client, token, [f1, f1, f2, f1])
    assert st == 200, body
    assert body == {"revoked": 2, "skipped": []}
    assert _share_rows(client, f1) == 0
    assert _share_rows(client, f2) == 0


def test_batch_revoke_no_share_skipped_and_all_skipped_404(client):
    """无分享流程 → skipped(no_share)；全部被跳过 → 404（不整体 200，审计仍留痕）。"""
    token = _admin_token(client)
    f_plain = _make_flow(client, token, "没分享的流程")
    f_gone = _make_flow(client, token, "已撤销的流程")
    _share(client, token, f_gone)
    assert _batch_revoke(client, token, [f_gone])[0] == 200  # 先撤销掉

    st, body = _batch_revoke(client, token, [f_plain, f_gone])
    assert st == 404
    # 全部跳过：404 只带 detail（同 batch-download 全跳过语义），明细不入响应体
    assert "没有可撤销的分享" in body.get("detail", "")
    # 全部跳过时公开链接未受影响（本就没有分享），审计留痕 count=0
    rows = _audit_rows(client, "share_revoke_batch")
    assert rows and rows[-1]["detail"]["count"] == 0


def test_batch_revoke_admin_can_revoke_others(client):
    """管理员可撤销他人流程的分享（can_access 全量口径，与单条 DELETE /api/shares/{flow_id} 一致）。"""
    admin = _admin_token(client)
    _create_user(client, admin, "bob")
    bob = _login(client, "bob", "pass123456")
    f_bob = _make_flow(client, bob, "bob的流程")
    _share(client, bob, f_bob)

    st, body = _batch_revoke(client, admin, [f_bob])
    assert st == 200, body
    assert body == {"revoked": 1, "skipped": []}
    assert _share_rows(client, f_bob) == 0


# ============ 参数与鉴权 ============


def test_batch_revoke_empty_ids_422(client):
    """空 ids → 422。"""
    token = _admin_token(client)
    assert _batch_revoke(client, token, [])[0] == 422


def test_batch_revoke_too_many_422(client):
    """超过 100 条 → 422。"""
    token = _admin_token(client)
    st, body = _batch_revoke(client, token, list(range(101)))
    assert st == 422, body


def test_batch_revoke_ids_not_array_422(client):
    """ids 非数组 / 元素非整数 → 422（Pydantic list[int] 校验）。"""
    token = _admin_token(client)
    assert client.post("/api/shares/batch-revoke", json={"ids": "1,2"}, headers=_auth(token)).status_code == 422
    assert client.post("/api/shares/batch-revoke", json={"ids": [1, "x"]}, headers=_auth(token)).status_code == 422
    assert client.post("/api/shares/batch-revoke", json={}, headers=_auth(token)).status_code == 422


def test_batch_revoke_unauthenticated_401(client):
    """未登录 → 401。"""
    r = client.post("/api/shares/batch-revoke", json={"ids": [1]})
    assert r.status_code == 401


# ============ 审计 ============


def test_batch_revoke_audit_records_count_flow_ids_no_token(client):
    """审计一行 share_revoke_batch：detail 记 count/skipped/flow_ids，不落 token/token_prefix 等凭证。"""
    token = _admin_token(client)
    f1 = _make_flow(client, token, "审计甲")
    f2 = _make_flow(client, token, "审计乙")
    _share(client, token, f1)
    _share(client, token, f2)

    st, _ = _batch_revoke(client, token, [f1, f2])
    assert st == 200

    rows = _audit_rows(client, "share_revoke_batch")
    assert len(rows) == 1
    d = rows[0]["detail"]
    assert d["count"] == 2
    assert d["skipped"] == 0
    assert d["flow_ids"] == [f1, f2]
    # 不落分享凭证：detail 键不含 token / prefix / hash
    joined = " ".join(d.keys()).lower()
    assert "token" not in joined
    assert "prefix" not in joined
    assert "hash" not in joined
    # 资源类型与 resource_id 约定（跨多条批量 → resource_id=None，与 runs filter 模式同先例）
    assert rows[0]["resource_type"] == "flow_share"
    assert rows[0]["resource_id"] is None
    # 单条撤销审计（share_revoke）不受影响
    assert _audit_rows(client, "share_revoke") == []
