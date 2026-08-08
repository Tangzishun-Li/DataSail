"""二期「多用户权限」集成测试。

覆盖：用户管理（建用户/重置密码/禁用/角色）、资源归属隔离（数据源/流程/
API Key/定时任务/运行历史/统计）、存量库迁移回填。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    """小型 SQLite 外部库，模拟用户要连的业务库。"""
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a'), (2, 'b');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _create_user(client, token: str, username: str, password: str = "pass123456", is_admin: bool = False) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": is_admin},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _make_flow_dsl(datasource_id: int = 1) -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查",
                "config": {"datasource_id": datasource_id, "sql": "SELECT 1 AS x", "params": {}},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_ds(client, token: str, name: str = "库", path: str = "/tmp/x.db") -> int:
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": path}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_flow(client, token: str, name: str = "流程", datasource_id: int = 1) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": _make_flow_dsl(datasource_id)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------- 登录态 / 当前用户 ----------

def test_me_returns_login_state(client):
    token = _admin_token(client)
    r = client.get("/api/auth/me", headers=_auth(token))
    assert r.status_code == 200
    data = r.json()
    assert data["username"] == "admin"
    assert data["is_admin"] is True
    assert data["is_active"] is True
    assert "password_hash" not in data


def test_me_requires_token(client):
    assert client.get("/api/auth/me").status_code == 401


# ---------- 用户管理 ----------

def test_create_user_and_login(client):
    token = _admin_token(client)
    created = _create_user(client, token, "alice")
    assert created["is_admin"] is False
    assert created["is_active"] is True

    # 普通用户可以登录
    t2 = _login(client, "alice", "pass123456")
    r = client.get("/api/auth/me", headers=_auth(t2))
    assert r.json()["username"] == "alice"
    assert r.json()["is_admin"] is False


def test_users_list_admin_only(client):
    token = _admin_token(client)
    _create_user(client, token, "alice")

    # 普通用户访问用户列表 → 403
    t2 = _login(client, "alice", "pass123456")
    r = client.get("/api/users", headers=_auth(t2))
    assert r.status_code == 403

    # 管理员可见全部
    r = client.get("/api/users", headers=_auth(token))
    assert r.status_code == 200
    names = {u["username"] for u in r.json()}
    assert names == {"admin", "alice"}


def test_create_user_requires_admin(client):
    token = _admin_token(client)
    _create_user(client, token, "alice")
    t2 = _login(client, "alice", "pass123456")
    r = client.post(
        "/api/users",
        json={"username": "bob", "password": "pass123456"},
        headers=_auth(t2),
    )
    assert r.status_code == 403


def test_create_user_duplicate_username(client):
    token = _admin_token(client)
    _create_user(client, token, "alice")
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "pass123456"},
        headers=_auth(token),
    )
    assert r.status_code == 409


def test_admin_reset_password(client):
    token = _admin_token(client)
    alice = _create_user(client, token, "alice")
    _login(client, "alice", "pass123456")  # 旧密码可用

    r = client.patch(f"/api/users/{alice['id']}", json={"password": "newpass789"}, headers=_auth(token))
    assert r.status_code == 200
    # 旧密码失效，新密码可登录
    assert client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"}).status_code == 401
    _login(client, "alice", "newpass789")


def test_admin_disable_user_blocks_login_and_token(client):
    token = _admin_token(client)
    alice = _create_user(client, token, "alice")
    t2 = _login(client, "alice", "pass123456")

    r = client.patch(f"/api/users/{alice['id']}", json={"is_active": False}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["is_active"] is False

    # 登录被拒
    r = client.post("/api/auth/login", json={"username": "alice", "password": "pass123456"})
    assert r.status_code == 403
    # 已签发的 token 也立即失效
    r = client.get("/api/auth/me", headers=_auth(t2))
    assert r.status_code == 401

    # 重新启用后可登录
    client.patch(f"/api/users/{alice['id']}", json={"is_active": True}, headers=_auth(token))
    _login(client, "alice", "pass123456")


def test_admin_promote_user(client):
    token = _admin_token(client)
    alice = _create_user(client, token, "alice")
    r = client.patch(f"/api/users/{alice['id']}", json={"is_admin": True}, headers=_auth(token))
    assert r.json()["is_admin"] is True
    # 升级后可见全部资源（管理员全量）
    t2 = _login(client, "alice", "pass123456")
    assert client.get("/api/users", headers=_auth(t2)).status_code == 200


def test_admin_cannot_disable_or_demote_self(client):
    token = _admin_token(client)
    me = client.get("/api/auth/me", headers=_auth(token)).json()
    r = client.patch(f"/api/users/{me['id']}", json={"is_active": False}, headers=_auth(token))
    assert r.status_code == 400
    r = client.patch(f"/api/users/{me['id']}", json={"is_admin": False}, headers=_auth(token))
    assert r.status_code == 400


def test_patch_user_not_found(client):
    token = _admin_token(client)
    assert client.patch("/api/users/999", json={"is_active": False}, headers=_auth(token)).status_code == 404


# ---------- 资源归属隔离 ----------

def test_datasource_isolation(client):
    admin_t = _admin_token(client)
    admin_ds = _make_ds(client, admin_t, "管理员的库")

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    alice_ds = _make_ds(client, t2, "alice的库")
    # 普通用户只见自己的
    items = client.get("/api/datasources", headers=_auth(t2)).json()
    assert [d["name"] for d in items] == ["alice的库"]
    assert items[0]["owner_id"] == alice["id"]

    # 管理员见全部
    items = client.get("/api/datasources", headers=_auth(admin_t)).json()
    assert len(items) == 2

    # 普通用户访问/删除/修改管理员的库 → 404
    assert client.post(f"/api/datasources/{admin_ds}/test", headers=_auth(t2)).status_code == 404
    assert client.delete(f"/api/datasources/{admin_ds}", headers=_auth(t2)).status_code == 404
    assert client.patch(f"/api/datasources/{admin_ds}", json={"name": "改名"}, headers=_auth(t2)).status_code == 404
    assert client.get(f"/api/datasources/{admin_ds}/flows", headers=_auth(t2)).status_code == 404
    # 管理员的库还在
    assert len(client.get("/api/datasources", headers=_auth(admin_t)).json()) == 2
    # 自己的库可以删除
    assert client.delete(f"/api/datasources/{alice_ds}", headers=_auth(t2)).status_code == 204


def test_flow_isolation(client):
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程")

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    alice_flow = _make_flow(client, t2, "alice的流程")

    # 列表隔离
    items = client.get("/api/flows", headers=_auth(t2)).json()
    assert [f["name"] for f in items] == ["alice的流程"]
    assert items[0]["owner_id"] == alice["id"]
    assert len(client.get("/api/flows", headers=_auth(admin_t)).json()) == 2

    # 普通用户对管理员的流程：读/改/删/发布/复制/调试 → 404
    h2 = _auth(t2)
    assert client.get(f"/api/flows/{admin_flow}", headers=h2).status_code == 404
    assert client.get(f"/api/flows/{admin_flow}/dsl", headers=h2).status_code == 404
    assert client.put(f"/api/flows/{admin_flow}", json={"name": "x", "dsl": _make_flow_dsl()}, headers=h2).status_code == 404
    assert client.patch(f"/api/flows/{admin_flow}", json={"archived": True}, headers=h2).status_code == 404
    assert client.delete(f"/api/flows/{admin_flow}", headers=h2).status_code == 404
    assert client.post(f"/api/flows/{admin_flow}/duplicate", headers=h2).status_code == 404
    assert client.post(f"/api/flows/{admin_flow}/publish", headers=h2).status_code == 404
    assert client.post(f"/api/flows/{admin_flow}/debug-run", json={"params": {}}, headers=h2).status_code == 404

    # 自己的流程正常
    assert client.post(f"/api/flows/{alice_flow}/publish", headers=h2).status_code == 200


def test_apikey_isolation(client):
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程")
    client.post(f"/api/flows/{admin_flow}/publish", headers=_auth(admin_t))

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    h2 = _auth(t2)

    # 普通用户不能给管理员的流程建 Key → 404
    r = client.post(
        "/api/apikeys",
        json={"name": "k", "flow_id": admin_flow, "rate_limit_per_minute": 60},
        headers=h2,
    )
    assert r.status_code == 404

    # 管理员的 Key 对普通用户不可见/不可操作
    r = client.post(
        "/api/apikeys",
        json={"name": "管理员的key", "flow_id": admin_flow, "rate_limit_per_minute": 60},
        headers=_auth(admin_t),
    )
    admin_key_id = r.json()["id"]
    assert client.patch(f"/api/apikeys/{admin_key_id}?enabled=false", headers=h2).status_code == 404
    assert client.delete(f"/api/apikeys/{admin_key_id}", headers=h2).status_code == 404
    assert client.get("/api/apikeys", headers=h2).json() == []

    # 自己的流程建 Key → 正常，owner 是自己
    alice_flow = _make_flow(client, t2, "alice的流程")
    client.post(f"/api/flows/{alice_flow}/publish", headers=h2)
    r = client.post(
        "/api/apikeys",
        json={"name": "alice的key", "flow_id": alice_flow, "rate_limit_per_minute": 60},
        headers=h2,
    )
    assert r.status_code == 201
    keys = client.get("/api/apikeys", headers=h2).json()
    assert len(keys) == 1 and keys[0]["owner_id"] == alice["id"]


def test_schedule_isolation(client):
    admin_t = _admin_token(client)
    admin_flow = _make_flow(client, admin_t, "管理员的流程")
    client.post(f"/api/flows/{admin_flow}/publish", headers=_auth(admin_t))

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    h2 = _auth(t2)

    # 普通用户不能给管理员的流程配定时任务 → 404
    r = client.post(
        "/api/schedules",
        json={"name": "s", "flow_id": admin_flow, "version": "v1", "cron": "0 9 * * *"},
        headers=h2,
    )
    assert r.status_code == 404

    # 管理员的定时任务对普通用户不可见/不可操作
    r = client.post(
        "/api/schedules",
        json={"name": "管理员的定时", "flow_id": admin_flow, "version": "v1", "cron": "0 9 * * *"},
        headers=_auth(admin_t),
    )
    admin_sid = r.json()["id"]
    assert client.patch(f"/api/schedules/{admin_sid}", json={"enabled": False}, headers=h2).status_code == 404
    assert client.delete(f"/api/schedules/{admin_sid}", headers=h2).status_code == 404
    assert client.post(f"/api/schedules/{admin_sid}/run", headers=h2).status_code == 404
    assert client.get(f"/api/schedules/{admin_sid}/runs", headers=h2).status_code == 404
    assert client.get("/api/schedules", headers=h2).json()["items"] == []

    # 自己的流程配定时任务 → 正常
    alice_flow = _make_flow(client, t2, "alice的流程")
    client.post(f"/api/flows/{alice_flow}/publish", headers=h2)
    r = client.post(
        "/api/schedules",
        json={"name": "alice的定时", "flow_id": alice_flow, "version": "v1", "cron": "0 9 * * *"},
        headers=h2,
    )
    assert r.status_code == 201
    items = client.get("/api/schedules", headers=h2).json()["items"]
    assert len(items) == 1 and items[0]["owner_id"] == alice["id"]


def test_runs_and_stats_isolation(client, external_db):
    admin_t = _admin_token(client)
    admin_ds = _make_ds(client, admin_t, "库", path=str(external_db))
    admin_flow = _make_flow(client, admin_t, "管理员的流程", datasource_id=admin_ds)

    alice = _create_user(client, admin_t, "alice")
    t2 = _login(client, "alice", "pass123456")
    alice_ds = _make_ds(client, t2, "alice的库", path=str(external_db))
    alice_flow = _make_flow(client, t2, "alice的流程", datasource_id=alice_ds)

    # 管理员跑一次 debug（产生运行历史）
    r = client.post(f"/api/flows/{admin_flow}/debug-run", json={"params": {}}, headers=_auth(admin_t))
    assert r.status_code == 200

    # 普通用户跑一次（自己的流程）
    r = client.post(f"/api/flows/{alice_flow}/debug-run", json={"params": {}}, headers=_auth(t2))
    assert r.status_code == 200

    # 运行历史隔离
    mine = client.get("/api/runs", headers=_auth(t2)).json()
    assert len(mine["items"]) == 1
    assert mine["items"][0]["flow_id"] == alice_flow
    all_runs = client.get("/api/runs", headers=_auth(admin_t)).json()
    assert len(all_runs["items"]) == 2

    # 统计隔离：普通用户只统计自己的流程
    s2 = client.get("/api/stats/overview?days=7", headers=_auth(t2)).json()
    assert s2["summary"]["runs"] == 1
    assert [t["flow_id"] for t in s2["top_flows"]] == [alice_flow]
    s1 = client.get("/api/stats/overview?days=7", headers=_auth(admin_t)).json()
    assert s1["summary"]["runs"] == 2


# ---------- 存量库迁移 ----------

def test_migration_adds_columns_and_backfills_owner(tmp_path, monkeypatch):
    """模拟 Run 9 的存量库：无 owner_id / is_active 列 → init_db 补列 + 回填管理员。"""
    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username VARCHAR(64),
            password_hash VARCHAR(256),
            is_admin BOOLEAN,
            created_at DATETIME
        );
        CREATE TABLE datasources (
            id INTEGER PRIMARY KEY,
            name VARCHAR(128),
            db_type VARCHAR(16),
            host VARCHAR(128),
            port INTEGER,
            database VARCHAR(128),
            username VARCHAR(128),
            password_encrypted TEXT,
            options JSON,
            created_at DATETIME
        );
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module
    from app.models import DataSource, User

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()  # 应补列 + 建默认管理员

    # 存量资源 owner_id 为 NULL → 再次 init_db 后回填管理员
    with db_module.SessionLocal() as db:
        legacy = DataSource(name="存量库", db_type="sqlite", options={}, owner_id=None)
        db.add(legacy)
        db.commit()

    db_module.init_db()
    with db_module.SessionLocal() as db:
        admin = db.query(User).filter(User.is_admin.is_(True)).first()
        assert admin is not None
        ds = db.query(DataSource).filter(DataSource.name == "存量库").first()
        assert ds is not None
        assert ds.owner_id == admin.id
