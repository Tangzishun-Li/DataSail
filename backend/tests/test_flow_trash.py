"""H6 流程软删除 + 回收站：删除进回收站可恢复，彻底删除不可恢复。

覆盖：软删除（列表消失/回收站可见）、trash 列表倒序、恢复（节点/连线/配置原样）、
彻底删除（不可恢复）、越权 404、归档与删除语义互不干扰、
被软删除流程的引用（运行/分享/定时任务/开放端口）按 404 处理、恢复后引用原样可用。

"""
from __future__ import annotations

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a');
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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _make_flow(client, token: str, name: str = "流程", dsl: dict | None = None) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": dsl or _make_flow_dsl()},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 软删除：列表消失 / 回收站可见 ----------

def test_soft_delete_moves_to_trash_and_hides(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "软删除测试")

    # 删除 → 204；正常列表消失
    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 204
    assert client.get("/api/flows", headers=headers).json() == []
    # 详情 / DSL 均按 404（引用语义）
    assert client.get(f"/api/flows/{fid}", headers=headers).status_code == 404
    assert client.get(f"/api/flows/{fid}/dsl", headers=headers).status_code == 404
    # 回收站可见，deleted_at 非空
    trash = client.get("/api/flows?trash=1", headers=headers).json()
    assert len(trash) == 1
    assert trash[0]["id"] == fid
    assert trash[0]["deleted_at"] is not None
    # 未删除的流程不在回收站
    fid2 = _make_flow(client, token, "正常流程")
    trash = client.get("/api/flows?trash=1", headers=headers).json()
    assert [f["id"] for f in trash] == [fid]
    assert client.get(f"/api/flows/{fid2}", headers=headers).status_code == 200

    # 重复删除 → 404（已删除的流程不再可删）
    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 404


def test_trash_list_ordered_by_deleted_at_desc(client, external_db):
    token = _login(client)
    headers = _auth(token)
    a = _make_flow(client, token, "先删")
    time.sleep(0.02)
    b = _make_flow(client, token, "后删")

    assert client.delete(f"/api/flows/{a}", headers=headers).status_code == 204
    time.sleep(0.02)
    assert client.delete(f"/api/flows/{b}", headers=headers).status_code == 204

    trash = client.get("/api/flows?trash=1", headers=headers).json()
    assert [f["id"] for f in trash] == [b, a]  # 后删在前


# ---------- 恢复：原样可用 ----------

def test_restore_returns_flow_intact(client, external_db):
    token = _login(client)
    headers = _auth(token)
    dsl = _make_flow_dsl()
    fid = _make_flow(client, token, "恢复测试", dsl)
    client.post(f"/api/flows/{fid}/publish", headers=headers)  # 发布 v1，验证版本保留

    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 204

    # 恢复 → 200；deleted_at 清空；节点/连线/配置原样
    r = client.post(f"/api/flows/{fid}/restore", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted_at"] is None
    assert body["current_version"] == "v1"
    assert client.get(f"/api/flows/{fid}/dsl", headers=headers).json() == dsl
    assert fid in [f["id"] for f in client.get("/api/flows", headers=headers).json()]

    # 恢复后原样可运行（试运行 200）
    r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text


def test_restore_keeps_old_share_and_versions(client, external_db):
    """恢复后旧分享链接原样有效、发布版本保留（数据未被级联清理）。"""
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "分享恢复")
    client.post(f"/api/flows/{fid}/publish", headers=headers)
    share = client.post(f"/api/flows/{fid}/share", headers=headers).json()

    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 204
    # 删除期间：分享视图 404、版本历史接口 404
    assert client.get(f"/share/{share['token']}").status_code == 404
    assert client.get(f"/api/flows/{fid}/versions", headers=headers).status_code == 404

    client.post(f"/api/flows/{fid}/restore", headers=headers)
    # 恢复后：旧分享链接原样可用、版本 v1 仍在
    assert client.get(f"/share/{share['token']}").status_code == 200
    versions = client.get(f"/api/flows/{fid}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == ["v1"]


# ---------- 彻底删除：不可恢复 ----------

def test_permanent_delete_irreversible(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "彻底删除测试")

    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 204
    assert client.delete(f"/api/flows/{fid}/permanent", headers=headers).status_code == 204

    # 回收站清空；恢复/详情均 404；正常列表不可见
    assert client.get("/api/flows?trash=1", headers=headers).json() == []
    assert client.post(f"/api/flows/{fid}/restore", headers=headers).status_code == 404
    assert client.get(f"/api/flows/{fid}", headers=headers).status_code == 404
    assert all(f["id"] != fid for f in client.get("/api/flows", headers=headers).json())


def test_restore_permanent_guards(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "守卫测试")

    # 未删除的流程：恢复 / 彻底删除 → 400（明确语义，防止误操作）
    r = client.post(f"/api/flows/{fid}/restore", headers=headers)
    assert r.status_code == 400
    assert "未删除" in r.json()["detail"]
    r = client.delete(f"/api/flows/{fid}/permanent", headers=headers)
    assert r.status_code == 400
    assert "回收站" in r.json()["detail"]

    # 不存在的 id → 404
    assert client.post("/api/flows/99999/restore", headers=headers).status_code == 404
    assert client.delete("/api/flows/99999/permanent", headers=headers).status_code == 404

    # 未登录 → 401
    assert client.post(f"/api/flows/{fid}/restore").status_code == 401
    assert client.delete(f"/api/flows/{fid}/permanent").status_code == 401


# ---------- 越权 ----------

def test_trash_ownership_isolation(client, external_db):
    admin_t = _login(client)
    alice = _create_user(client, admin_t, "alice")
    bob = _create_user(client, admin_t, "bob")
    t2 = _login(client, "alice", "pass123456")
    t3 = _login(client, "bob", "pass123456")

    alice_flow = _make_flow(client, t2, "alice的流程")
    assert client.delete(f"/api/flows/{alice_flow}", headers=_auth(t2)).status_code == 204

    # bob：回收站看不到 alice 的流程；恢复/彻底删除 → 404
    assert client.get("/api/flows?trash=1", headers=_auth(t3)).json() == []
    assert client.post(f"/api/flows/{alice_flow}/restore", headers=_auth(t3)).status_code == 404
    assert client.delete(f"/api/flows/{alice_flow}/permanent", headers=_auth(t3)).status_code == 404
    # 普通用户也不能删除他人流程（软删除同样 404）
    assert client.delete(f"/api/flows/{alice_flow}", headers=_auth(t3)).status_code == 404

    # 管理员：回收站全量可见，可代恢复
    trash = client.get("/api/flows?trash=1", headers=_auth(admin_t)).json()
    assert [f["id"] for f in trash] == [alice_flow]
    assert client.post(f"/api/flows/{alice_flow}/restore", headers=_auth(admin_t)).status_code == 200
    assert client.get(f"/api/flows/{alice_flow}", headers=_auth(t2)).status_code == 200


# ---------- 归档与删除语义互不干扰 ----------

def test_archive_and_delete_independent(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "归档删除")

    # 归档 → 删除：回收站可见且 archived 保留
    assert client.patch(f"/api/flows/{fid}", json={"archived": True}, headers=headers).status_code == 200
    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 204
    trash = client.get("/api/flows?trash=1", headers=headers).json()
    assert trash[0]["id"] == fid and trash[0]["archived"] is True
    # 归档列表不含已删除流程
    assert client.get("/api/flows?archived=true", headers=headers).json() == []

    # 恢复 → 仍是归档态；归档列表可见；取消归档正常
    client.post(f"/api/flows/{fid}/restore", headers=headers)
    assert client.get(f"/api/flows/{fid}", headers=headers).json()["archived"] is True
    archived = client.get("/api/flows?archived=true", headers=headers).json()
    assert [f["id"] for f in archived] == [fid]
    assert client.patch(f"/api/flows/{fid}", json={"archived": False}, headers=headers).status_code == 200


# ---------- 被软删除流程的引用语义：按 404 ----------

def test_deleted_flow_references_404(client, external_db):
    token = _login(client)
    headers = _auth(token)
    fid = _make_flow(client, token, "引用语义")
    client.post(f"/api/flows/{fid}/publish", headers=headers)
    share = client.post(f"/api/flows/{fid}/share", headers=headers).json()
    client.post(f"/api/flows/{fid}/webhook", headers=headers)

    assert client.delete(f"/api/flows/{fid}", headers=headers).status_code == 204

    # 运行 / 分享 / 定时任务 / 开放端口 / 管理操作 → 一律 404
    assert client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=headers).status_code == 404
    assert client.post(f"/api/flows/{fid}/publish", headers=headers).status_code == 404
    assert client.post(f"/api/flows/{fid}/duplicate", headers=headers).status_code == 404
    assert client.get(f"/api/flows/{fid}/export", headers=headers).status_code == 404
    assert client.patch(f"/api/flows/{fid}", json={"name": "改名"}, headers=headers).status_code == 404
    assert client.patch(f"/api/flows/{fid}/star", json={"starred": True}, headers=headers).status_code == 404
    # 分享：视图 / 生成 / 撤销
    assert client.get(f"/share/{share['token']}").status_code == 404
    assert client.post(f"/api/flows/{fid}/share", headers=headers).status_code == 404
    assert client.delete(f"/api/flows/{fid}/share", headers=headers).status_code == 404
    # webhook：管理端点 / 公开触发
    assert client.post(f"/api/flows/{fid}/webhook", headers=headers).status_code == 404
    assert client.get(f"/api/flows/{fid}/webhook", headers=headers).status_code == 404
    # 定时任务：创建（流程引用 404）
    r = client.post(
        "/api/schedules",
        json={"name": "任务", "flow_id": fid, "version": "v1", "cron": "0 9 * * *"},
        headers=headers,
    )
    assert r.status_code == 404
    # 开放端口（登录态）+ openapi 文档
    assert client.get(f"/api/open/{fid}/v1", headers=headers).status_code == 404
    assert client.get(f"/api/open/{fid}/v1/openapi.json", headers=headers).status_code == 404
    # 分享一览过滤已删除流程
    shares = client.get("/api/shares", headers=headers).json()
    assert all(s["flow_id"] != fid for s in shares)
