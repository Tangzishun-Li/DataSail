"""Run34-D 流程批量打标签/移除标签：POST /api/flows/batch-tags 集成测试。

覆盖验收点：
- 三种 mode：add 合并去重 / remove 移除指定 / set 整体覆盖（空数组清空）
- 逐条归属校验：混入他人流程 → skipped=[forbidden]，仅更新自己的；
  不存在 / 已软删除 id → skipped=[not_found]；管理员可改他人流程
- 同请求重复 id 去重；无实际变化不计数不审计；空 ids 幂等 200
- 审计落库：每条更新写 operation=update + batch: true + mode + 变更后 tags
- 未登录 401；非法 mode / 非字符串标签 422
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


def _batch(client, token, ids, tags, mode="add"):
    return client.post("/api/flows/batch-tags", json={"ids": ids, "tags": tags, "mode": mode}, headers=_auth(token))


def _flow(client, token, flow_id: int) -> dict:
    r = client.get(f"/api/flows/{flow_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _audit_items(client, token: str) -> list[dict]:
    r = client.get("/api/admin/audit-logs?page_size=100", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 三种 mode ----------


def test_batch_add_merges_dedupe(client):
    """add：合并去重（保序）——已存在的标签不重复追加；返回 {updated, skipped}。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["报表"])
    b = _create(client, token, "B", tags=[])

    r = _batch(client, token, [a, b], ["报表", "订单", " 订单 ", ""])
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "skipped": []}

    assert _flow(client, token, a)["tags"] == ["报表", "订单"]
    assert _flow(client, token, b)["tags"] == ["报表", "订单"]

    # 列表与标签筛选同步可见
    listed = client.get("/api/flows?tag=订单", headers=_auth(token)).json()
    assert {f["id"] for f in listed} == {a, b}


def test_batch_remove(client):
    """remove：仅移除指定标签，其余保留；无该标签的流程跳过但计数为 0 变化不报错。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["报表", "订单", "日志"])
    b = _create(client, token, "B", tags=["报表"])

    r = _batch(client, token, [a, b], ["报表", "不存在的"], mode="remove")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "skipped": []}
    assert _flow(client, token, a)["tags"] == ["订单", "日志"]
    assert _flow(client, token, b)["tags"] == []


def test_batch_set_overwrites_and_clears(client):
    """set：整体覆盖；set 空数组 = 清空全部标签。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["报表", "订单"])
    b = _create(client, token, "B", tags=["日志"])

    r = _batch(client, token, [a], ["生产"], mode="set")
    assert r.status_code == 200, r.text
    assert _flow(client, token, a)["tags"] == ["生产"]

    r = _batch(client, token, [b], [], mode="set")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1, "skipped": []}
    assert _flow(client, token, b)["tags"] == []


# ---------- 归属校验 / 跳过语义 ----------


def test_batch_skip_forbidden_and_not_found(client):
    """混入他人流程 / 不存在 id：跳过不报错，skipped 带 reason，仅更新自有流程。"""
    token = _login(client)  # admin（仅用于建用户）
    alice_token = _create_user(client, token, "alice")
    bob_token = _create_user(client, token, "bob")
    alices = _create(client, alice_token, "alice的")
    bobs = _create(client, bob_token, "bob的")

    # bob 批量打标签：自己的流程更新，alice 的越权跳过，不存在的跳过
    r = _batch(client, bob_token, [bobs, alices, 99999], ["重要"], mode="add")
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 1
    assert sorted(r.json()["skipped"], key=lambda s: s["id"]) == [
        {"id": alices, "reason": "forbidden"},
        {"id": 99999, "reason": "not_found"},
    ]
    assert _flow(client, bob_token, bobs)["tags"] == ["重要"]
    # alice 的流程未被改动
    assert _flow(client, alice_token, alices)["tags"] == []


def test_batch_admin_can_tag_others(client):
    """管理员可批量给普通用户的流程打标签。"""
    token = _login(client)
    other_token = _create_user(client, token, "bob")
    theirs = _create(client, other_token, "bob的流程")

    r = _batch(client, token, [theirs], ["共享"], mode="add")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1, "skipped": []}
    assert _flow(client, other_token, theirs)["tags"] == ["共享"]


def test_batch_skip_soft_deleted(client):
    """回收站（软删除）流程跳过（not_found，与 get_owned_or_404 回收站外口径一致）。"""
    token = _login(client)
    f = _create(client, token, "待删")
    r = client.delete(f"/api/flows/{f}", headers=_auth(token))
    assert r.status_code == 204

    r = _batch(client, token, [f], ["重要"], mode="add")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "skipped": [{"id": f, "reason": "not_found"}]}


def test_batch_duplicate_ids_dedupe(client):
    """同一请求重复 id 只处理一次（updated 不重复计数，审计只写一条）。"""
    token = _login(client)
    a = _create(client, token, "A")

    r = _batch(client, token, [a, a, a], ["重要"], mode="add")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 1, "skipped": []}

    batch_audits = [
        i for i in _audit_items(client, token)
        if i["resource_type"] == "flow" and (i["detail"] or {}).get("batch") and "tags" in (i["detail"] or {})
    ]
    assert len(batch_audits) == 1


def test_batch_no_change_no_audit(client):
    """无实际变化（add 已存在 / remove 不含）→ updated=0 且不写审计。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["报表"])
    before = len(_audit_items(client, token))

    r = _batch(client, token, [a], ["报表"], mode="add")
    assert r.json() == {"updated": 0, "skipped": []}
    r = _batch(client, token, [a], ["没有这个标签"], mode="remove")
    assert r.json() == {"updated": 0, "skipped": []}

    assert len(_audit_items(client, token)) == before


def test_batch_empty_ids(client):
    """空 ids → 200 且 updated=0（幂等安全）。"""
    token = _login(client)
    r = _batch(client, token, [], ["重要"], mode="add")
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "skipped": []}


# ---------- 审计落库 ----------


def test_batch_audit_written(client):
    """每条更新落审计：operation=update / batch: true / mode / 变更后 tags。"""
    token = _login(client)
    a = _create(client, token, "A", tags=["报表"])

    _batch(client, token, [a], ["重要", "报表"], mode="add")

    items = _audit_items(client, token)
    mine = [i for i in items if i["resource_type"] == "flow" and i["resource_id"] == a]
    tag_updates = [i for i in mine if (i["detail"] or {}).get("changed") == ["tags"]]
    assert len(tag_updates) == 1
    d = tag_updates[0]["detail"]
    assert tag_updates[0]["action"] == "update"
    assert d["batch"] is True
    assert d["mode"] == "add"
    assert d["tags"] == ["报表", "重要"]
    assert d["name"] == "A"


# ---------- 参数校验 ----------


def test_batch_invalid_mode_422(client):
    token = _login(client)
    r = _batch(client, token, [1], ["重要"], mode="append")
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("bad_tags", ["报表", [1], ["a", None], [True]])
def test_batch_invalid_tags_422(client, bad_tags):
    token = _login(client)
    r = _batch(client, token, [1], bad_tags)
    assert r.status_code == 422, r.text


def test_batch_unauthorized_401(client):
    r = client.post("/api/flows/batch-tags", json={"ids": [1], "tags": ["重要"], "mode": "add"})
    assert r.status_code == 401
