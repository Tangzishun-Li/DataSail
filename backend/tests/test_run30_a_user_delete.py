"""Run30-A 用户删除端点：DELETE /api/users/{user_id} 集成测试。

覆盖验收点：
- 删除普通用户成功 → 204，级联资源（流程/数据源/API Key/定时任务/分享/测试用例/文件资产）一并消失
- 防自删：删除自己 → 400「不能删除自己」
- 防删最后管理员：目标 is_admin 且库中管理员仅此一人 → 400「不能删除最后一个管理员」
- 删除不存在 → 404
- 禁用中用户也可删除
- 越权：非管理员 403 / 未登录 401
- 保留：flow_runs 运行历史行不删（flow_id 置空）、audit_logs 审计行不删（user_id 置空、username 留痕）
- 审计落库：delete user 一条，detail 带 username 与级联资源计数
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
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


def _create_user(client, token: str, username: str, is_admin: bool = False) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _make_flow_dsl() -> dict:
    """常量 → 输出（无外部库依赖，任意环境可执行）。"""
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _db_count(table: str, where: str = "1=1", params: dict | None = None) -> int:
    """直连测试库计数（fixture 已把 DATASAIL_DATABASE_URL 指向 tmp 库）。"""
    from sqlalchemy import text

    from app import db as db_module

    with db_module.SessionLocal() as s:
        return s.execute(
            text(f"SELECT COUNT(*) FROM {table} WHERE {where}"), params or {}
        ).scalar_one()


def _db_rows(table: str, cols: str, where: str = "1=1", params: dict | None = None) -> list:
    from sqlalchemy import text

    from app import db as db_module

    with db_module.SessionLocal() as s:
        return [
            tuple(r)
            for r in s.execute(
                text(f"SELECT {cols} FROM {table} WHERE {where}"), params or {}
            ).all()
        ]


# ---------- 删除成功 + 级联资源消失 + 审计留痕 ----------

def test_delete_user_cascades_owned_resources(client):
    token = _login(client)
    headers = _auth(token)
    alice = _create_user(client, token, "alice")

    # alice 登录，创建全套资源：流程（含分享/测试用例/定时任务/API Key）+ 数据源
    alice_token = _login(client, "alice", "pass123456")
    ah = _auth(alice_token)
    r = client.post("/api/flows", json={"name": "alice流程", "dsl": _make_flow_dsl()}, headers=ah)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=ah)  # 发布 → flow_versions
    client.post(f"/api/flows/{flow_id}/share", headers=ah)  # 分享 → flow_shares
    client.post(f"/api/flows/{flow_id}/testcases", json={"name": "回归1", "params": {}}, headers=ah)
    client.post(
        "/api/schedules",
        json={"name": "alice调度", "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *", "params": {}},
        headers=ah,
    )
    client.post("/api/apikeys", json={"name": "aliceKey", "flow_id": flow_id}, headers=ah)
    client.post(
        "/api/datasources",
        json={"name": "alice数据源", "db_type": "sqlite", "options": {"path": "/tmp/x.db"}},
        headers=ah,
    )
    assert _db_count("flows", "owner_id = :oid", {"oid": alice["id"]}) == 1
    assert _db_count("flow_versions", "flow_id = :fid", {"fid": flow_id}) >= 1
    assert _db_count("flow_shares", "flow_id = :fid", {"fid": flow_id}) == 1
    assert _db_count("flow_testcases", "owner_id = :oid", {"oid": alice["id"]}) == 1
    assert _db_count("flow_schedules", "owner_id = :oid", {"oid": alice["id"]}) == 1
    assert _db_count("api_keys", "owner_id = :oid", {"oid": alice["id"]}) == 1
    assert _db_count("datasources", "owner_id = :oid", {"oid": alice["id"]}) == 1

    # 管理员删除 alice → 204
    r = client.delete(f"/api/users/{alice['id']}", headers=headers)
    assert r.status_code == 204, r.text

    # 用户列表消失
    users = client.get("/api/users", headers=headers).json()
    assert all(u["username"] != "alice" for u in users)

    # 级联资源全部消失（直连库断言：无任何残留行）
    assert _db_count("flows", "owner_id = :oid", {"oid": alice["id"]}) == 0
    assert _db_count("flow_versions", "flow_id = :fid", {"fid": flow_id}) == 0
    assert _db_count("flow_shares", "flow_id = :fid", {"fid": flow_id}) == 0
    assert _db_count("flow_testcases", "owner_id = :oid", {"oid": alice["id"]}) == 0
    assert _db_count("flow_schedules", "owner_id = :oid", {"oid": alice["id"]}) == 0
    assert _db_count("api_keys", "owner_id = :oid", {"oid": alice["id"]}) == 0
    assert _db_count("datasources", "owner_id = :oid", {"oid": alice["id"]}) == 0

    # 审计：delete user 一条，detail 带 username + 级联计数
    r = client.get("/api/admin/audit-logs?action=delete&resource=user", headers=headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    deletes = [i for i in items if i["resource_id"] == alice["id"]]
    assert len(deletes) == 1
    detail = deletes[0]["detail"]
    assert detail["username"] == "alice"
    assert detail["cascade"]["flows"] == 1
    assert detail["cascade"]["datasources"] == 1
    assert detail["cascade"]["api_keys"] == 1
    assert detail["cascade"]["schedules"] == 1
    assert detail["cascade"]["shares"] == 1
    assert detail["cascade"]["testcases"] == 1


def test_delete_disabled_user_ok(client):
    token = _login(client)
    headers = _auth(token)
    bob = _create_user(client, token, "bob")
    client.post("/api/users/batch-disable", json={"ids": [bob["id"]]}, headers=headers)
    assert _db_count("users", "id = :uid", {"uid": bob["id"]}) == 1

    r = client.delete(f"/api/users/{bob['id']}", headers=headers)
    assert r.status_code == 204, r.text
    assert _db_count("users", "id = :uid", {"uid": bob["id"]}) == 0


# ---------- 防自删 / 防删最后管理员 / 404 ----------

def test_delete_self_refused(client):
    token = _login(client)
    admin_id = client.get("/api/users", headers=_auth(token)).json()[0]["id"]

    r = client.delete(f"/api/users/{admin_id}", headers=_auth(token))
    assert r.status_code == 400
    assert "自己" in r.json()["detail"]
    assert _db_count("users", "id = :uid", {"uid": admin_id}) == 1  # 自己仍在


def test_delete_last_admin_refused(client):
    """白盒：库中管理员仅此一人时删除管理员 → 400。

    注：require_admin 下调用者必是管理员，正常 API 路径「目标=唯一管理员且非自己」
    不可达（唯一管理员必是自己，先被自删闸门拦截）。本用例直接调用路由函数，
    验证防锁死闸门本身——防未来其它删除路径（如批量删除）绕过。
    """
    from sqlalchemy import text

    from app import db as db_module, models
    from app.routers.users import delete_user

    token = _login(client)
    headers = _auth(token)
    default_admin_id = client.get("/api/users", headers=headers).json()[0]["id"]
    other = _create_user(client, token, "other_admin", is_admin=True)

    # 直接改库：把默认管理员降为非管理员 → 库中仅 other_admin 一名管理员
    with db_module.SessionLocal() as s:
        s.execute(text("UPDATE users SET is_admin=0 WHERE id = :id"), {"id": default_admin_id})
        s.commit()

    with db_module.SessionLocal() as s:
        admin = s.get(models.User, default_admin_id)
        with pytest.raises(HTTPException) as exc:
            delete_user(user_id=other["id"], request=None, db=s, admin=admin)
        s.rollback()
    assert exc.value.status_code == 400
    assert "最后一个管理员" in exc.value.detail


def test_delete_not_found_404(client):
    token = _login(client)
    r = client.delete("/api/users/999999", headers=_auth(token))
    assert r.status_code == 404


# ---------- 保留：运行历史与审计日志 ----------

def test_delete_preserves_runs_and_audit_logs(client):
    from app import db as db_module

    token = _login(client)
    headers = _auth(token)
    alice = _create_user(client, token, "alice")

    alice_token = _login(client, "alice", "pass123456")
    ah = _auth(alice_token)
    r = client.post("/api/flows", json={"name": "alice流程", "dsl": _make_flow_dsl()}, headers=ah)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    # alice 试运行一次 → flow_runs 落一行（flow_id 指向该流程）
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=ah)
    assert r.status_code == 200, r.text
    assert _db_count("flow_runs", "flow_id = :fid", {"fid": flow_id}) == 1
    # alice 建流程时自身也落了一条 create flow 审计（user_id=alice）
    assert _db_count("audit_logs", "user_id = :uid AND action='create'", {"uid": alice["id"]}) == 1

    client.delete(f"/api/users/{alice['id']}", headers=headers)

    # 运行历史行保留，flow_id 置空（不悬空 FK）
    runs = _db_rows("flow_runs", "id, flow_id, source", "source='debug'")
    assert len(runs) == 1
    assert runs[0][1] is None
    # 审计日志行保留，user_id 置空、detail.username 仍可追溯
    audits = _db_rows(
        "audit_logs", "id, user_id, action",
        "action='create' AND resource_type='flow'",
    )
    assert len(audits) == 1  # alice 那条 create flow 审计还在
    assert audits[0][1] is None
    with db_module.SessionLocal() as s:
        from sqlalchemy import text

        raw = s.execute(
            text("SELECT detail FROM audit_logs WHERE action='create' AND resource_type='flow'")
        ).scalar_one()
    detail = json.loads(raw)
    assert detail["username"] == "alice"


# ---------- 越权 ----------

def test_delete_forbidden_for_non_admin(client):
    token = _login(client)
    bob = _create_user(client, token, "bob")
    _create_user(client, token, "alice")
    alice_token = _login(client, "alice", "pass123456")

    r = client.delete(f"/api/users/{bob['id']}", headers=_auth(alice_token))
    assert r.status_code == 403
    assert _db_count("users", "id = :uid", {"uid": bob["id"]}) == 1


def test_delete_requires_auth(client):
    r = client.delete("/api/users/1")
    assert r.status_code == 401
