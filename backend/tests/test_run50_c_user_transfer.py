"""Run50-C 用户资产移交（离职/换人：流程/数据源/Key/调度一键交接）集成测试。

覆盖（对照验收清单）：
- 全资产移交计数正确：flows（含 testcases/webhooks/schedules 级联归属列）、
  datasources、apikeys、files、shares 全部转给目标用户且计数逐一匹配；
- 目标用户不存在 404 / 已停用 422 / 移交给自己 422 / 非管理员 403；
- 移交后新 owner 可访问旧资源（流程列表/详情、数据源、Key 鉴权恢复）；
- 旧 owner 不可再访问（流程/数据源 404，列表不再包含）；
- 审计 detail 记录 {from, to, flows: N, datasources: N, keys: N, ...}；
- 幂等：无资产用户移交返回 200 + 计数全 0（不是错误）；
- 约束保留：调度 next_run_at 不变、Key 的 flow_id 绑定不变、文件字节不变；
- 资产计数预览 GET /api/users/{id}/assets 与移交口径一致。
"""
from __future__ import annotations

import io
import sqlite3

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


def _make_user(client, token: str, username: str, is_admin: bool = False, is_active: bool = True) -> int:
    """建普通用户，返回 id；密码统一 pass123456（显式给密码 → 不触发强制改密）。"""
    body: dict = {"username": username, "password": "pass123456", "is_admin": is_admin}
    if not is_active:
        body["is_active"] = False
    r = client.post("/api/users/batch-import", json={"rows": [body]}, headers=_auth(token))
    assert r.status_code == 201 and r.json()["errors"] == [], r.text
    uid = [u for u in r.json()["created"] if u["username"] == username][0]["id"]
    return uid


def _make_flow(client, token: str, name: str) -> int:
    """建一个可发布可运行的流程（constant → output，无需外部数据源）。"""
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a"], "rows": [{"a": 1}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["version"]


def _make_datasource(client, token: str, name: str) -> int:
    r = client.post(
        "/api/datasources",
        json={"name": name, "db_type": "sqlite", "options": {"path": "/tmp/x.db"}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_key(client, token: str, name: str, flow_id: int) -> dict:
    r = client.post(
        "/api/apikeys", json={"name": name, "flow_id": flow_id}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return r.json()  # {id, key, ...}


def _make_file(client, token: str) -> int:
    r = client.post(
        "/api/files",
        files={"file": ("t.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_schedule(client, token: str, flow_id: int, version: str, cron: str = "0 9 * * *") -> dict:
    r = client.post(
        "/api/schedules",
        json={"name": "每日汇总", "flow_id": flow_id, "version": version, "cron": cron},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _make_testcase(client, token: str, flow_id: int) -> int:
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": "用例1", "params": {"a": 1}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/webhook", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _make_share(client, token: str, flow_id: int) -> str:
    r = client.post(f"/api/flows/{flow_id}/share", json={"expires_days": 7}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _transfer(client, token: str, user_id: int, target_user_id: int):
    return client.post(
        f"/api/users/{user_id}/transfer",
        json={"target_user_id": target_user_id},
        headers=_auth(token),
    )


def _assets(client, token: str, user_id: int):
    return client.get(f"/api/users/{user_id}/assets", headers=_auth(token))


def _db_owner(tmp_path, table: str, row_id: int, col: str = "owner_id") -> int | None:
    """直查元数据库确认归属列（绕过 ORM 缓存，验证落库值）。"""
    conn = sqlite3.connect(tmp_path / "meta.db")
    try:
        row = conn.execute(f"SELECT {col} FROM {table} WHERE id = ?", (row_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


# ---------- 一、权限与校验 ----------

def test_transfer_requires_admin(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    _make_user(client, admin, "bob")
    bob_tok = _login(client, "bob", "pass123456")

    # 未登录 401 / 非管理员 403
    r = client.post(f"/api/users/{a_id}/transfer", json={"target_user_id": 3})
    assert r.status_code == 401, r.text
    r = _transfer(client, bob_tok, a_id, 3)
    assert r.status_code == 403, r.text


def test_transfer_target_not_found_404(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    r = _transfer(client, admin, a_id, 99999)
    assert r.status_code == 404, r.text


def test_transfer_source_not_found_404(client):
    admin = _login(client, "admin", "admin123")
    _make_user(client, admin, "bob")
    r = _transfer(client, admin, 99999, 3)
    assert r.status_code == 404, r.text


def test_transfer_to_self_422(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    r = _transfer(client, admin, a_id, a_id)
    assert r.status_code == 422, r.text


def test_transfer_target_disabled_422(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    _make_user(client, admin, "dormant", is_active=False)
    # 停用用户 id：从列表接口取（batch-import created 不含 disabled 也含 id）
    users = client.get("/api/users", headers=_auth(admin)).json()
    dormant_id = [u for u in users if u["username"] == "dormant"][0]["id"]
    r = _transfer(client, admin, a_id, dormant_id)
    assert r.status_code == 422, r.text
    assert "禁用" in r.json()["detail"], r.text


# ---------- 二、全资产移交与计数 ----------

def test_transfer_moves_all_assets_counts(client, tmp_path):
    """A 建全品类资产 → 管理员移交 B → 计数逐一匹配 + 落库归属列全部变更。"""
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")
    a_tok = _login(client, "alice", "pass123456")

    # A 的全品类资产
    flow_id = _make_flow(client, a_tok, "A的流程")
    ver = _publish(client, a_tok, flow_id)
    ds_id = _make_datasource(client, a_tok, "A的数据源")
    key = _make_key(client, a_tok, "A的Key", flow_id)
    key_id, key_token = key["id"], key["key"]
    file_id = _make_file(client, a_tok)
    schedule = _make_schedule(client, a_tok, flow_id, ver)
    testcase_id = _make_testcase(client, a_tok, flow_id)
    webhook_token = _make_webhook(client, a_tok, flow_id)
    share_token = _make_share(client, a_tok, flow_id)

    # 预览计数与移交口径一致
    r = _assets(client, admin, a_id)
    assert r.status_code == 200, r.text
    preview = r.json()["counts"]
    assert preview == {
        "flows": 1, "datasources": 1, "keys": 1, "files": 1,
        "shares": 1, "testcases": 1, "schedules": 1, "webhooks": 1,
    }, preview

    r = _transfer(client, admin, a_id, b_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["from_user_id"] == a_id and body["to_user_id"] == b_id
    assert body["counts"] == preview, body["counts"]

    # 落库归属列全部变更（直查元库）
    assert _db_owner(tmp_path, "flows", flow_id) == b_id
    assert _db_owner(tmp_path, "datasources", ds_id) == b_id
    assert _db_owner(tmp_path, "api_keys", key_id) == b_id
    assert _db_owner(tmp_path, "file_assets", file_id) == b_id
    assert _db_owner(tmp_path, "flow_testcases", testcase_id) == b_id
    assert _db_owner(tmp_path, "flow_schedules", schedule["id"]) == b_id
    # webhooks / shares 归属列是 created_by
    conn = sqlite3.connect(tmp_path / "meta.db")
    wh_id = conn.execute(
        "SELECT id FROM flow_webhooks WHERE flow_id = ?", (flow_id,)
    ).fetchone()[0]
    sh_id = conn.execute(
        "SELECT id FROM flow_shares WHERE flow_id = ?", (flow_id,)
    ).fetchone()[0]
    conn.close()
    assert _db_owner(tmp_path, "flow_webhooks", wh_id, col="created_by") == b_id
    assert _db_owner(tmp_path, "flow_shares", sh_id, col="created_by") == b_id

    # 引用不变量：Key 明文仍可用（旧 Key 调用开放端口成功 = 绑定 flow_id 未变）
    r = client.post(
        f"/api/open/{flow_id}/{ver}",
        headers={"X-Api-Key": key_token},
        json={},
    )
    assert r.status_code in (200, 400), r.text  # 400=空流程执行失败，鉴权已通过；非 401/403
    # 分享 token 仍可访问（分享归属不变）
    r = client.get(f"/share/{share_token}")
    assert r.status_code == 200, r.text
    # webhook token 仍可触发（流程归属变了但 webhook 绑定 flow_id 未变）
    r = client.post(f"/api/webhook/{webhook_token}", json={})
    assert r.status_code in (200, 400), r.text


# ---------- 三、移交后访问权：新 owner 可用 / 旧 owner 失效 ----------

def test_transfer_new_owner_can_access_old_resources(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")
    a_tok = _login(client, "alice", "pass123456")
    b_tok = _login(client, "bob", "pass123456")

    flow_id = _make_flow(client, a_tok, "A的流程")
    ver = _publish(client, a_tok, flow_id)
    ds_id = _make_datasource(client, a_tok, "A的数据源")
    schedule = _make_schedule(client, a_tok, flow_id, ver)

    _transfer(client, admin, a_id, b_id)

    # B 列表可见 + 详情可读
    flows = client.get("/api/flows", headers=_auth(b_tok)).json()
    assert [f["id"] for f in flows] == [flow_id], flows
    assert client.get(f"/api/flows/{flow_id}", headers=_auth(b_tok)).status_code == 200
    dss = client.get("/api/datasources", headers=_auth(b_tok)).json()
    assert [d["id"] for d in dss] == [ds_id], dss
    scheds = client.get("/api/schedules", headers=_auth(b_tok)).json()
    assert [s["id"] for s in scheds] == [schedule["id"]], scheds

    # 调度可触发（新 owner 名下恢复可用）
    r = client.post(f"/api/schedules/{schedule['id']}/run", headers=_auth(b_tok))
    assert r.status_code == 200, r.text


def test_transfer_old_owner_loses_access(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")
    a_tok = _login(client, "alice", "pass123456")

    flow_id = _make_flow(client, a_tok, "A的流程")
    ver = _publish(client, a_tok, flow_id)
    ds_id = _make_datasource(client, a_tok, "A的数据源")
    schedule = _make_schedule(client, a_tok, flow_id, ver)

    _transfer(client, admin, a_id, b_id)

    # A 列表不再包含；详情 404（不泄露存在性）
    flows = client.get("/api/flows", headers=_auth(a_tok)).json()
    assert flows == [], flows
    assert client.get(f"/api/flows/{flow_id}", headers=_auth(a_tok)).status_code == 404
    dss = client.get("/api/datasources", headers=_auth(a_tok)).json()
    assert dss == [], dss
    assert client.get(f"/api/datasources/{ds_id}/refs", headers=_auth(a_tok)).status_code == 404
    scheds = client.get("/api/schedules", headers=_auth(a_tok)).json()
    assert scheds == [], scheds
    assert client.post(f"/api/schedules/{schedule['id']}/run", headers=_auth(a_tok)).status_code == 404


# ---------- 四、审计 ----------

def test_transfer_audit_detail(client):
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")
    a_tok = _login(client, "alice", "pass123456")

    flow_id = _make_flow(client, a_tok, "A的流程")
    ver = _publish(client, a_tok, flow_id)
    _make_datasource(client, a_tok, "A的数据源")
    key = _make_key(client, a_tok, "A的Key", flow_id)
    key_token = key["key"]
    _make_schedule(client, a_tok, flow_id, ver)

    _transfer(client, admin, a_id, b_id)

    rows = client.get(
        "/api/admin/audit-logs?action=transfer&resource=user", headers=_auth(admin)
    ).json()["items"]
    assert len(rows) == 1, rows
    detail = rows[0]["detail"]
    assert detail["from"] == "alice", detail
    assert detail["to"] == "bob", detail
    assert detail["flows"] == 1 and detail["datasources"] == 1, detail
    assert detail["keys"] == 1 and detail["schedules"] == 1, detail
    assert detail["files"] == 0 and detail["shares"] == 0, detail
    assert detail["testcases"] == 0 and detail["webhooks"] == 0, detail
    assert rows[0]["user_id"] is not None  # 操作者留痕


# ---------- 五、幂等与约束 ----------

def test_transfer_empty_assets_returns_200_zero_counts(client):
    """无资产用户移交：200 + 计数全 0（不是错误）。"""
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")

    r = _transfer(client, admin, a_id, b_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert all(v == 0 for v in body["counts"].values()), body["counts"]
    assert body["counts"] == {
        "flows": 0, "datasources": 0, "keys": 0, "files": 0,
        "shares": 0, "testcases": 0, "schedules": 0, "webhooks": 0,
    }, body["counts"]


def test_transfer_preserves_schedule_next_run_and_key_binding(client, tmp_path):
    """调度 next_run_at 原样保留；Key 的 flow_id 绑定不变；文件字节不变。"""
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")
    a_tok = _login(client, "alice", "pass123456")

    flow_id = _make_flow(client, a_tok, "A的流程")
    ver = _publish(client, a_tok, flow_id)
    schedule = _make_schedule(client, a_tok, flow_id, ver, cron="*/5 * * * *")
    assert schedule["next_run_at"] is not None, schedule  # 启用调度必有下次触发点
    file_id = _make_file(client, a_tok)
    key_id = client.post("/api/apikeys", json={"name": "K", "flow_id": flow_id}, headers=_auth(a_tok)).json()["id"]

    _transfer(client, admin, a_id, b_id)

    # 调度：next_run_at 不变（直查元库对比，DB 存 naive datetime，API 回 ISO 串）
    conn = sqlite3.connect(tmp_path / "meta.db")
    sched_row = conn.execute(
        "SELECT next_run_at, owner_id, flow_id FROM flow_schedules WHERE id = ?",
        (schedule["id"],),
    ).fetchone()
    assert sched_row[0] is not None
    # API 的 ISO 串 → naive datetime 与 DB 值对齐比较（微秒级一致）
    from datetime import datetime as _dt

    api_ts = _dt.fromisoformat(schedule["next_run_at"])
    db_ts = _dt.fromisoformat(sched_row[0])  # sqlite3 直查返回字符串，需解析对齐
    assert db_ts == api_ts, (db_ts, api_ts)  # 时间原样
    assert sched_row[1] == b_id and sched_row[2] == flow_id  # owner 换、flow 绑定不变
    # Key：flow_id 绑定不变 + 字节不变的启用态（enabled 不随移交改动）
    key_row = conn.execute(
        "SELECT owner_id, flow_id, enabled FROM api_keys WHERE id = ?", (key_id,)
    ).fetchone()
    assert key_row[0] == b_id and key_row[1] == flow_id and key_row[2] == 1, key_row
    # 文件：字节不变
    file_row = conn.execute("SELECT owner_id, size FROM file_assets WHERE id = ?", (file_id,)).fetchone()
    assert file_row[0] == b_id and file_row[1] == 8, file_row  # b"a,b\n1,2\n" = 8 字节
    conn.close()


def test_transfer_disabled_source_assets_revive_under_new_owner(client):
    """源用户被禁用后其 Key 失效；移交到启用用户后 Key 恢复可用。"""
    admin = _login(client, "admin", "admin123")
    a_id = _make_user(client, admin, "alice")
    b_id = _make_user(client, admin, "bob")
    a_tok = _login(client, "alice", "pass123456")

    flow_id = _make_flow(client, a_tok, "A的流程")
    ver = _publish(client, a_tok, flow_id)
    key = _make_key(client, a_tok, "A的Key", flow_id)
    key_token = key["key"]

    # 禁用源用户 → Key 立即失效（403）
    client.patch(f"/api/users/{a_id}", json={"is_active": False}, headers=_auth(admin))
    r = client.post(f"/api/open/{flow_id}/{ver}", headers={"X-Api-Key": key_token}, json={})
    assert r.status_code == 403, r.text

    # 移交到启用中的 B → Key 恢复可用（鉴权通过，空流程执行报 400 属业务层）
    r = _transfer(client, admin, a_id, b_id)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/open/{flow_id}/{ver}", headers={"X-Api-Key": key_token}, json={})
    assert r.status_code in (200, 400), r.text
