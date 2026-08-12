"""Run48-E 文件资产治理——存储统计 + 无引用文件批量清理（FileAsset BLOB 膨胀控制）。

覆盖：
- GET  /api/files/stats：count / total_bytes / orphan_count 计数正确；
  引用变化（删流程）后 orphan 口径同步；归属隔离（普通用户只看自己，管理员全量）；
- POST /api/files/cleanup-orphans：只删无引用文件、有引用保留；
  owner 隔离（默认只清自己的，他人孤儿不受影响）；管理员 all_users=true 清全量；
  普通用户带 all_users=true → 403；无孤儿幂等 {deleted: 0}；未登录 401；
- 审计：action=file_cleanup / resource=file 汇总一行，detail 带 deleted 计数。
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


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _csv_bytes(text: str = "name,amount\nAlice,100\nBob,200.5\n") -> bytes:
    return text.encode("utf-8")


def _upload(client, token: str, filename: str = "数据.csv", content: bytes | None = None) -> dict:
    r = client.post(
        "/api/files",
        files={"file": (filename, content if content is not None else _csv_bytes(), "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _excel_flow_dsl(file_id) -> dict:
    """excel_source → 输出 的流程 DSL（file_id 支持数字或字符串存法）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "数据.csv"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_user(client, token: str, username: str) -> None:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text


def _stats(client, token: str) -> dict:
    r = client.get("/api/files/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _cleanup(client, token: str, all_users: bool = False) -> dict:
    r = client.post(
        "/api/files/cleanup-orphans" + ("?all_users=true" if all_users else ""),
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _audit_rows(client, token: str) -> list[dict]:
    r = client.get("/api/admin/audit-logs?action=file_cleanup&resource=file", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- stats：计数正确 / 引用变化同步 / 归属隔离 ----------

def test_stats_counts_and_orphan_sync(client):
    """stats 三要素计数正确；被流程引用后 orphan 减一；软删除流程仍算引用（可恢复，
    文件保持安全），彻底删除后 orphan 回升。"""
    token = _login(client)
    content_a = _csv_bytes("a,b\n1,2\n")
    content_b = _csv_bytes("x,y\n9,8\n")
    fa = _upload(client, token, "A.csv", content_a)
    fb = _upload(client, token, "B.csv", content_b)

    st = _stats(client, token)
    assert st["count"] == 2
    assert st["total_bytes"] == len(content_a) + len(content_b)
    assert st["orphan_count"] == 2

    r = client.post("/api/flows", json={"name": "引用B", "dsl": _excel_flow_dsl(fb["id"])}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    st = _stats(client, token)
    assert st["count"] == 2
    assert st["orphan_count"] == 1  # B 被引用后不再是孤儿

    # H6 软删除（进回收站）：引用仍计入——文件不能被误清，流程恢复后依然可用
    client.delete(f"/api/flows/{flow_id}", headers=_auth(token))
    st = _stats(client, token)
    assert st["orphan_count"] == 1

    # 彻底删除（回收站永久删除）：引用消失 → orphan 回升（清理入口存在的意义）
    client.delete(f"/api/flows/{flow_id}/permanent", headers=_auth(token))
    st = _stats(client, token)
    assert st["orphan_count"] == 2


def test_stats_owner_isolation(client):
    """归属隔离：普通用户 stats 只看自己的文件；管理员看全量。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "bob48e")
    bob_token = _login(client, "bob48e", "pass123456")

    _upload(client, admin_token, "admin1.csv")
    _upload(client, admin_token, "admin2.csv")
    bob_content = _csv_bytes()
    _upload(client, bob_token, "bob1.csv", bob_content)

    st = _stats(client, bob_token)
    assert st["count"] == 1
    assert st["total_bytes"] == len(bob_content)
    assert st["orphan_count"] == 1

    st = _stats(client, admin_token)
    assert st["count"] == 3
    assert st["orphan_count"] == 3


# ---------- cleanup：只删无引用 / 有引用保留 / 幂等 ----------

def test_cleanup_only_unreferenced_keeps_referenced(client):
    """cleanup 只删引用计数 0 的文件；被引用文件原样保留；列表与 stats 同步。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")
    fb = _upload(client, token, "B.csv")
    r = client.post("/api/flows", json={"name": "引用A", "dsl": _excel_flow_dsl(fa["id"])}, headers=_auth(token))
    assert r.status_code == 201, r.text

    assert _cleanup(client, token) == {"deleted": 1}

    # 列表只剩被引用的 A
    r = client.get("/api/files", headers=_auth(token))
    assert r.status_code == 200
    left = r.json()
    assert [f["id"] for f in left] == [fa["id"]]
    assert left[0]["ref_count"] == 1

    # stats 同步：count=1 / orphan=0 / total_bytes 只剩 A
    st = _stats(client, token)
    assert st["count"] == 1
    assert st["orphan_count"] == 0
    assert st["total_bytes"] == fa["size"]


def test_cleanup_idempotent_no_orphans(client):
    """无孤儿幂等：返回 {deleted: 0} 不报错；审计照常留痕（deleted=0，与 audit_purge 先例一致）。"""
    token = _login(client)
    fa = _upload(client, token, "A.csv")
    r = client.post("/api/flows", json={"name": "引用A", "dsl": _excel_flow_dsl(fa["id"])}, headers=_auth(token))
    assert r.status_code == 201, r.text

    assert _cleanup(client, token) == {"deleted": 0}
    rows = _audit_rows(client, token)
    assert len(rows) == 1
    assert rows[0]["detail"]["deleted"] == 0
    assert rows[0]["detail"]["all_users"] is False


def test_cleanup_requires_auth(client):
    """未登录 cleanup → 401；未登录 stats → 401。"""
    assert client.post("/api/files/cleanup-orphans").status_code == 401
    assert client.get("/api/files/stats").status_code == 401


# ---------- owner 隔离 / admin all_users / 403 ----------

def test_cleanup_owner_isolation_and_admin_all_users(client):
    """默认只清自己的孤儿（他人孤儿不受影响）；admin all_users=true 清全量；
    普通用户带 all_users=true → 403；全量清理同样保留有引用文件。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "carol48e")
    carol_token = _login(client, "carol48e", "pass123456")

    fa = _upload(client, admin_token, "admin-orphan.csv")
    fb = _upload(client, carol_token, "carol-orphan.csv")
    fc = _upload(client, carol_token, "carol-ref.csv")
    r = client.post("/api/flows", json={"name": "Carol引用", "dsl": _excel_flow_dsl(fc["id"])}, headers=_auth(carol_token))
    assert r.status_code == 201, r.text

    # carol 默认清理：只清自己的孤儿（fb），动不了 admin 的 fa
    assert _cleanup(client, carol_token) == {"deleted": 1}
    r = client.get("/api/files", headers=_auth(admin_token))
    assert r.status_code == 200
    assert fa["id"] in [f["id"] for f in r.json()]

    # 普通用户带 all_users=true → 403
    r = client.post("/api/files/cleanup-orphans?all_users=true", headers=_auth(carol_token))
    assert r.status_code == 403

    # admin 默认（不带 all_users）也只清自己的：fa 被清，但 admin 无引用文件已清空 → 0
    assert _cleanup(client, admin_token) == {"deleted": 1}
    r = client.get("/api/files", headers=_auth(admin_token))
    assert r.status_code == 200
    assert [f["id"] for f in r.json()] == [fc["id"]]  # 只剩 carol 被引用的 fc

    # admin all_users=true：全量扫描（含 carol 的流程）→ 无孤儿，幂等 0
    assert _cleanup(client, admin_token, all_users=True) == {"deleted": 0}
    r = client.get("/api/files", headers=_auth(admin_token))
    assert r.status_code == 200
    assert [f["id"] for f in r.json()] == [fc["id"]]  # 有引用文件始终保留


def test_cleanup_admin_all_users_deletes_others_orphans(client):
    """admin all_users=true：跨用户清全量孤儿；被任一用户流程引用的文件保留。"""
    admin_token = _login(client)
    _create_user(client, admin_token, "dave48e")
    dave_token = _login(client, "dave48e", "pass123456")

    _upload(client, admin_token, "admin-orphan.csv")
    _upload(client, dave_token, "dave-orphan.csv")
    fd = _upload(client, dave_token, "dave-ref.csv")
    r = client.post("/api/flows", json={"name": "Dave引用", "dsl": _excel_flow_dsl(fd["id"])}, headers=_auth(dave_token))
    assert r.status_code == 201, r.text

    assert _cleanup(client, admin_token, all_users=True) == {"deleted": 2}
    r = client.get("/api/files", headers=_auth(admin_token))
    assert r.status_code == 200
    assert [f["id"] for f in r.json()] == [fd["id"]]

    st = _stats(client, admin_token)
    assert st["count"] == 1
    assert st["orphan_count"] == 0


# ---------- 审计落行 ----------

def test_cleanup_audit_written(client):
    """审计汇总一行：action=file_cleanup / resource=file / detail 带 deleted 计数与 all_users。"""
    token = _login(client)
    _upload(client, token, "A.csv")
    _upload(client, token, "B.csv")

    assert _cleanup(client, token) == {"deleted": 2}
    rows = _audit_rows(client, token)
    assert len(rows) == 1
    row = rows[0]
    assert row["resource_type"] == "file"
    assert row["detail"]["deleted"] == 2
    assert row["detail"]["all_users"] is False
    assert row["detail"]["username"] == "admin"
    assert row["resource_id"] is None  # 批量操作不落具体文件 id
