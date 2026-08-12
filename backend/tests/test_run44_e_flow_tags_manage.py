"""Run44-E 流程标签管理：全量聚合 / 全局重命名合并 / 全局删除 集成测试。

覆盖验收点：
- GET /api/flows/tags 聚合计数 + count 降序（同数按标签名升序）
- 管理员看全量，普通用户只看自己的；软删除流程不参与（归档仍参与）
- POST /tags/rename：替换 + new 已存在合并去重（同流程内 / 跨流程）；old 不存在 404；
  old == new / 空白 422；普通用户不可改他人标签（404）；管理员可改他人
- POST /tags/delete：全局移除；tag 不存在 404；普通用户不可删他人标签（404）
- 审计留痕：tag_rename / tag_delete 各一条（detail 含 old/new/updated、tag/removed）
- 未登录 401（三个端点）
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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}


def _create(client, token, name: str = "流程", tags: list[str] | None = None) -> int:
    body: dict = {"name": name, "dsl": BLANK_DSL}
    if tags is not None:
        body["tags"] = tags
    r = client.post("/api/flows", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_user(client, token: str, username: str) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, "pass123456")


def _tags(client, token: str) -> list[dict]:
    r = client.get("/api/flows/tags", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _rename(client, token: str, old: str, new: str):
    return client.post("/api/flows/tags/rename", json={"old": old, "new": new}, headers=_auth(token))


def _delete(client, token: str, tag: str):
    return client.post("/api/flows/tags/delete", json={"tag": tag}, headers=_auth(token))


def _flow(client, token: str, flow_id: int) -> dict:
    r = client.get(f"/api/flows/{flow_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _audit_items(client, token: str) -> list[dict]:
    r = client.get("/api/admin/audit-logs?page_size=100", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 全量聚合 ----------


def test_tags_aggregate_counts_and_order(client):
    """聚合计数 + 排序：count 降序，同数按标签名升序（稳定可预期）。"""
    token = _login(client)
    _create(client, token, "A", tags=["订单", "报表"])
    _create(client, token, "B", tags=["订单", "订单表"])
    _create(client, token, "C", tags=["订单"])

    assert _tags(client, token) == [
        {"tag": "订单", "count": 3},
        {"tag": "报表", "count": 1},
        {"tag": "订单表", "count": 1},
    ]


def test_tags_admin_sees_all_normal_user_own(client):
    """管理员看全量（含他人），普通用户只看自己的。"""
    token = _login(client)
    alice = _create_user(client, token, "alice")
    _create(client, token, "admin的", tags=["管理"])
    _create(client, alice, "alice的", tags=["私有"])

    assert _tags(client, token) == [{"tag": "私有", "count": 1}, {"tag": "管理", "count": 1}]
    assert _tags(client, alice) == [{"tag": "私有", "count": 1}]


def test_tags_soft_deleted_excluded_archived_included(client):
    """软删除流程不参与聚合；归档流程仍参与（标签管理是全量清理）。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["报表"])
    b = _create(client, token, "B", tags=["报表", "归档"])
    # 归档 B（tags 不变）
    r = client.patch(f"/api/flows/{b}", json={"archived": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    # 软删除 A
    r = client.delete(f"/api/flows/{a}", headers=_auth(token))
    assert r.status_code == 204

    assert _tags(client, token) == [{"tag": "归档", "count": 1}, {"tag": "报表", "count": 1}]


def test_tags_empty(client):
    """无任何标签 → 空数组。"""
    token = _login(client)
    _create(client, token, "A")
    assert _tags(client, token) == []


# ---------- 全局重命名 ----------


def test_rename_basic_and_cross_flow_merge(client):
    """重命名替换 + 跨流程合并：old 被 new 替换，聚合计数自然合并（updated 只计含 old 的流程）。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["订单"])
    b = _create(client, token, "B", tags=["订单表"])

    r = _rename(client, token, "订单", "订单表")
    assert r.status_code == 200, r.text
    # B 不含 old（订单）→ 未变更；updated 只计实际变化的流程
    assert r.json() == {"updated": 1}

    assert _flow(client, token, a)["tags"] == ["订单表"]
    assert _flow(client, token, b)["tags"] == ["订单表"]
    assert _tags(client, token) == [{"tag": "订单表", "count": 2}]
    # 列表标签筛选同步可见
    listed = client.get("/api/flows?tag=订单表", headers=_auth(token)).json()
    assert {f["id"] for f in listed} == {a, b}


def test_rename_merge_dedupe_same_flow(client):
    """同流程内 [old, new] → 仅保留 new 一次（合并去重）。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["订单", "订单表", "报表"])

    r = _rename(client, token, "订单", "订单表")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1}
    assert _flow(client, token, a)["tags"] == ["订单表", "报表"]


def test_rename_missing_404(client):
    """old 不存在 → 404（决策：不幂等假成功，让过期清单可见地失效）。"""
    token = _login(client)
    _create(client, token, "A", tags=["订单"])
    r = _rename(client, token, "不存在的", "订单")
    assert r.status_code == 404, r.text
    assert "不存在" in r.json()["detail"]


def test_rename_same_or_blank_422(client):
    """old == new → 422；空白 old/new → 422。"""
    token = _login(client)
    _create(client, token, "A", tags=["订单"])
    assert _rename(client, token, "订单", "订单").status_code == 422
    assert _rename(client, token, " ", "订单").status_code == 422
    assert _rename(client, token, "订单", "  ").status_code == 422


def test_rename_scope_normal_user(client):
    """普通用户只能重命名自己的标签；他人标签（不在其作用域）→ 404 且他人不受影响。"""
    token = _login(client)
    alice = _create_user(client, token, "alice")
    bob = _create_user(client, token, "bob")
    alices = _create(client, alice, "alice的", tags=["共享"])
    bobs = _create(client, bob, "bob的", tags=["私有"])

    # bob 重命名 alice 的标签 → 404（其作用域内不存在）
    r = _rename(client, bob, "共享", "改名")
    assert r.status_code == 404, r.text
    assert _flow(client, alice, alices)["tags"] == ["共享"]
    # bob 重命名自己的 → 成功，alice 不受影响
    r = _rename(client, bob, "私有", "我的")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1}
    assert _flow(client, bob, bobs)["tags"] == ["我的"]
    assert _flow(client, alice, alices)["tags"] == ["共享"]


def test_rename_admin_affects_others(client):
    """管理员重命名覆盖所有用户（含普通用户流程）。"""
    token = _login(client)
    alice = _create_user(client, token, "alice")
    theirs = _create(client, alice, "alice的", tags=["共享"])

    r = _rename(client, token, "共享", "全局")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1}
    assert _flow(client, alice, theirs)["tags"] == ["全局"]


def test_rename_no_change_flows_not_counted(client):
    """不含 old 的流程不受影响（updated 只计实际变更的流程）。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["订单"])
    b = _create(client, token, "B", tags=["报表"])

    r = _rename(client, token, "订单", "订单表")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1}
    assert _flow(client, token, b)["tags"] == ["报表"]


def test_rename_audit_written(client):
    """审计留痕：单条 operation=tag_rename，detail 含 old/new/updated。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["订单"])

    _rename(client, token, "订单", "订单表")

    rows = [i for i in _audit_items(client, token) if i["action"] == "tag_rename"]
    assert len(rows) == 1
    d = rows[0]["detail"]
    assert d["old"] == "订单" and d["new"] == "订单表" and d["updated"] == 1
    assert rows[0]["resource_type"] == "flow"


# ---------- 全局删除 ----------


def test_delete_basic(client):
    """全局删除：移除所有流程中的该标签；无该标签的流程不受影响。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["订单", "报表"])
    b = _create(client, token, "B", tags=["报表"])
    c = _create(client, token, "C", tags=["日志"])

    r = _delete(client, token, "报表")
    assert r.status_code == 200, r.text
    assert r.json() == {"removed": 2}

    assert _flow(client, token, a)["tags"] == ["订单"]
    assert _flow(client, token, b)["tags"] == []
    assert _flow(client, token, c)["tags"] == ["日志"]
    assert _tags(client, token) == [{"tag": "日志", "count": 1}, {"tag": "订单", "count": 1}]


def test_delete_missing_404(client):
    """tag 不存在 → 404。"""
    token = _login(client)
    _create(client, token, "A", tags=["订单"])
    r = _delete(client, token, "不存在的")
    assert r.status_code == 404, r.text
    assert "不存在" in r.json()["detail"]


def test_delete_blank_422(client):
    """空白 tag → 422。"""
    token = _login(client)
    r = _delete(client, token, "   ")
    assert r.status_code == 422, r.text


def test_delete_scope_normal_user(client):
    """普通用户只能删自己的标签；他人标签 → 404 且他人不受影响。"""
    token = _login(client)
    alice = _create_user(client, token, "alice")
    bob = _create_user(client, token, "bob")
    alices = _create(client, alice, "alice的", tags=["共享"])
    bobs = _create(client, bob, "bob的", tags=["私有"])

    r = _delete(client, bob, "共享")
    assert r.status_code == 404, r.text
    assert _flow(client, alice, alices)["tags"] == ["共享"]

    r = _delete(client, bob, "私有")
    assert r.status_code == 200, r.text
    assert r.json() == {"removed": 1}
    assert _flow(client, bob, bobs)["tags"] == []


def test_delete_audit_written(client):
    """审计留痕：单条 operation=tag_delete，detail 含 tag/removed。"""
    token = _login(client)
    _create(client, token, "A", tags=["订单", "报表"])
    _create(client, token, "B", tags=["报表"])

    _delete(client, token, "报表")

    rows = [i for i in _audit_items(client, token) if i["action"] == "tag_delete"]
    assert len(rows) == 1
    d = rows[0]["detail"]
    assert d["tag"] == "报表" and d["removed"] == 2
    assert rows[0]["resource_type"] == "flow"


# ---------- 鉴权 ----------


def test_tags_unauthorized_401(client):
    """三个端点未登录 → 401。"""
    assert client.get("/api/flows/tags").status_code == 401
    assert client.post("/api/flows/tags/rename", json={"old": "a", "new": "b"}).status_code == 401
    assert client.post("/api/flows/tags/delete", json={"tag": "a"}).status_code == 401
