"""D4/E2 审计日志集成测试。

覆盖：登录/登出/登录失败留痕、流程增删改发留痕、数据源/API Key/定时任务/
用户管理留痕、敏感值（密码/Key/参数值）不落库、管理员筛选分页、普通用户 403。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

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


def _audit(client, token: str, **params) -> dict:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    r = client.get(f"/api/admin/audit-logs?{qs}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _actions(client, token: str, **params) -> list[dict]:
    return _audit(client, token, **params)["items"]


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查",
             "config": {"datasource_id": 1, "sql": "SELECT 1 AS x", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }


def _make_flow(client, token: str, name: str = "审计流程") -> int:
    r = client.post("/api/flows", json={"name": name, "dsl": _make_flow_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------- 登录 / 登出 ----------

def test_login_and_logout_audited(client):
    token = _admin_token(client)
    r = client.post("/api/auth/logout", headers=_auth(token))
    assert r.status_code == 204
    # Run41-A：登出即删会话行，旧 token 立即失效——重新登录后再查审计
    token = _admin_token(client)

    items = _actions(client, token)
    actions = [(i["action"], i["resource_type"]) for i in items]
    assert ("login", "auth") in actions
    assert ("logout", "auth") in actions
    # 倒序：重新登录最新，其前一条即 logout（登出留痕仍在）
    assert items[0]["action"] == "login"
    assert items[1]["action"] == "logout"
    assert items[1]["username"] == "admin"
    # TestClient 环境有 client.host
    assert items[1]["ip"]


def test_failed_login_audited_without_password(client):
    _admin_token(client)
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-pwd-xyz"})
    assert r.status_code == 401
    # 不存在的用户也留痕（user_id 可空）
    client.post("/api/auth/login", json={"username": "ghost_user", "password": "nope-nope-1"})

    items = _actions(client, _admin_token(client), action="login_failed")
    assert len(items) == 2
    reasons = {(i["detail"].get("username"), i["detail"].get("reason")) for i in items}
    assert ("admin", "bad_credentials") in reasons
    assert ("ghost_user", "bad_credentials") in reasons
    ghost = [i for i in items if i["detail"].get("username") == "ghost_user"][0]
    assert ghost["user_id"] is None  # 用户不存在 → user_id 可空，username 在 detail
    # 密码值绝不落库
    blob = str(items)
    assert "wrong-pwd-xyz" not in blob and "nope-nope-1" not in blob


def test_disabled_account_login_audited(client):
    token = _admin_token(client)
    r = client.post("/api/users", json={"username": "bob", "password": "pass123456"}, headers=_auth(token))
    bob_id = r.json()["id"]
    client.patch(f"/api/users/{bob_id}", json={"is_active": False}, headers=_auth(token))
    client.post("/api/auth/login", json={"username": "bob", "password": "pass123456"})

    items = _actions(client, token, action="login_failed")
    assert any(i["detail"].get("reason") == "disabled" for i in items)


def test_logout_requires_token(client):
    assert client.post("/api/auth/logout").status_code == 401


# ---------- 流程操作 ----------

def test_flow_lifecycle_audited(client):
    token = _admin_token(client)
    fid = _make_flow(client, token, "关键流程")
    # 编辑（PUT）
    r = client.put(f"/api/flows/{fid}", json={"name": "关键流程v2", "dsl": _make_flow_dsl()}, headers=_auth(token))
    assert r.status_code == 200
    # 局部操作（PATCH 归档）
    client.patch(f"/api/flows/{fid}", json={"archived": True}, headers=_auth(token))
    # 发布
    client.post(f"/api/flows/{fid}/publish", headers=_auth(token))
    # 复制
    r = client.post(f"/api/flows/{fid}/duplicate", headers=_auth(token))
    copy_id = r.json()["id"]
    # 删除
    assert client.delete(f"/api/flows/{copy_id}", headers=_auth(token)).status_code == 204

    items = _actions(client, token, resource="flow")
    by_action: dict[str, list[dict]] = {}
    for i in items:
        by_action.setdefault(i["action"], []).append(i)

    assert len(by_action["create"]) == 1
    assert by_action["create"][0]["detail"]["name"] == "关键流程"
    assert by_action["create"][0]["resource_id"] == fid

    # 倒序返回：PATCH 在前、PUT 在后，按 detail 特征区分
    put_entry = next(i for i in by_action["update"] if "changed" not in i["detail"])
    patch_entry = next(i for i in by_action["update"] if "changed" in i["detail"])
    assert put_entry["detail"]["name"] == "关键流程v2"
    # PATCH 只改了 archived → changed 列表不含 name
    assert patch_entry["detail"]["changed"] == ["archived"]
    assert patch_entry["detail"]["archived"] is True

    assert by_action["publish"][0]["detail"]["version"] == "v1"
    assert by_action["duplicate"][0]["detail"]["source_id"] == fid
    assert by_action["delete"][0]["resource_id"] == copy_id
    assert by_action["delete"][0]["detail"]["name"] == "关键流程v2（副本）"


def test_flow_import_audited(client):
    token = _admin_token(client)
    import json as _json

    pkg = _json.dumps({"name": "导入的流程", "description": "", "dsl": _make_flow_dsl()}).encode()
    r = client.post(
        "/api/flows/import",
        files={"file": ("pkg.flow.json", pkg, "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 201
    items = _actions(client, token, action="import")
    assert items[0]["detail"]["name"] == "导入的流程"
    assert items[0]["resource_id"] == r.json()["flow"]["id"]


def test_share_audited(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    r = client.post(f"/api/flows/{fid}/share", headers=_auth(token))
    assert r.status_code == 200
    client.delete(f"/api/flows/{fid}/share", headers=_auth(token))

    items = _actions(client, token, resource="flow_share")
    assert [i["action"] for i in items] == ["share_revoke", "share_create"]
    assert items[0]["detail"]["name"] == "审计流程"
    # token 明文绝不落库
    assert r.json()["token"] not in str(items)


# ---------- 数据源 / API Key / 定时任务 ----------

def test_datasource_audited_password_not_stored(client):
    token = _admin_token(client)
    r = client.post(
        "/api/datasources",
        json={"name": "订单库", "db_type": "sqlite", "options": {"path": "/tmp/x.db"},
              "password": "ds-pass-S3cret"},
        headers=_auth(token),
    )
    ds_id = r.json()["id"]
    assert client.delete(f"/api/datasources/{ds_id}", headers=_auth(token)).status_code == 204

    items = _actions(client, token, resource="datasource")
    assert [i["action"] for i in items] == ["delete", "create"]
    assert items[0]["detail"] == {"username": "admin", "name": "订单库"}
    assert "ds-pass-S3cret" not in str(items)


def test_apikey_audited_key_not_stored(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    client.post(f"/api/flows/{fid}/publish", headers=_auth(token))
    r = client.post(
        "/api/apikeys",
        json={"name": "生产Key", "flow_id": fid, "rate_limit_per_minute": 60},
        headers=_auth(token),
    )
    raw_key = r.json()["key"]
    key_id = r.json()["id"]
    client.patch(f"/api/apikeys/{key_id}?enabled=false", headers=_auth(token))
    assert client.delete(f"/api/apikeys/{key_id}", headers=_auth(token)).status_code == 204

    items = _actions(client, token, resource="api_key")
    assert [i["action"] for i in items] == ["delete", "disable", "create"]
    # Run35-D：创建审计含 flow_ids（多流程白名单；旧单流程 key 为 []）
    assert items[2]["detail"] == {"username": "admin", "name": "生产Key", "flow_id": fid, "flow_ids": []}
    assert raw_key not in str(items)


def test_schedule_audited_params_not_stored(client):
    token = _admin_token(client)
    fid = _make_flow(client, token)
    client.post(f"/api/flows/{fid}/publish", headers=_auth(token))
    r = client.post(
        "/api/schedules",
        json={"name": "每日汇总", "flow_id": fid, "version": "v1", "cron": "0 9 * * *",
              "params": {"secret_token": "sk-super-secret-999", "date": "{{today}}"},
              "enabled": True},
        headers=_auth(token),
    )
    sid = r.json()["id"]
    client.patch(f"/api/schedules/{sid}", json={"enabled": False, "params": {"secret_token": "new-value"}},
                 headers=_auth(token))
    assert client.delete(f"/api/schedules/{sid}", headers=_auth(token)).status_code == 204

    items = _actions(client, token, resource="schedule")
    assert [i["action"] for i in items] == ["delete", "update", "create"]
    create_entry = items[2]
    assert create_entry["detail"]["cron"] == "0 9 * * *"
    assert "params" not in create_entry["detail"]  # 参数值不落库
    assert "sk-super-secret-999" not in str(items)
    assert "new-value" not in str(items)
    # update 只记字段名列表（按路由固定顺序）
    assert items[1]["detail"]["changed"] == ["params", "enabled"]


# ---------- 用户管理 ----------

def test_user_management_audited_password_not_stored(client):
    token = _admin_token(client)
    r = client.post("/api/users", json={"username": "alice", "password": "alice-pw-1", "is_admin": False},
                    headers=_auth(token))
    alice_id = r.json()["id"]
    client.patch(f"/api/users/{alice_id}", json={"password": "alice-pw-2", "is_active": False}, headers=_auth(token))

    items = _actions(client, token, resource="user")
    assert [i["action"] for i in items] == ["update", "create"]
    assert items[1]["detail"]["username"] == "alice"
    assert items[1]["detail"]["is_admin"] is False
    assert items[0]["detail"]["changed"] == ["password", "is_active"]
    blob = str(items)
    assert "alice-pw-1" not in blob and "alice-pw-2" not in blob


# ---------- 权限 / 筛选 / 分页 ----------

def test_audit_logs_admin_only(client):
    token = _admin_token(client)
    client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    t2 = _login(client, "alice", "pass123456")

    assert client.get("/api/admin/audit-logs", headers=_auth(t2)).status_code == 403
    assert client.get("/api/admin/audit-logs").status_code == 401
    # 管理员可查
    assert client.get("/api/admin/audit-logs", headers=_auth(token)).status_code == 200


def test_audit_filter_by_action_and_resource(client):
    token = _admin_token(client)
    _make_flow(client, token, "筛选流程")

    by_action = _actions(client, token, action="create", resource="flow")
    assert len(by_action) == 1
    assert by_action[0]["detail"]["name"] == "筛选流程"

    by_resource = _actions(client, token, resource="auth")
    assert all(i["resource_type"] == "auth" for i in by_resource)


def test_audit_filter_by_username(client):
    token = _admin_token(client)
    client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    t2 = _login(client, "alice", "pass123456")
    _make_flow(client, t2, "alice的流程")  # alice 的操作

    items = _actions(client, token, user="alice")
    assert items and all(i["username"] == "alice" for i in items)
    # admin 的登录记录不应出现在 alice 的过滤结果里
    assert all(i["username"] == "alice" for i in items)


def test_audit_pagination(client):
    token = _admin_token(client)
    for i in range(5):
        _make_flow(client, token, f"分页流程{i}")

    total = _audit(client, token)["total"]
    p1 = _audit(client, token, page=1, page_size=3)
    assert p1["total"] == total and len(p1["items"]) == 3
    p2 = _audit(client, token, page=2, page_size=3)
    assert len(p2["items"]) == min(3, total - 3)
    # 倒序且两页不重叠
    ids1 = [i["id"] for i in p1["items"]]
    ids2 = [i["id"] for i in p2["items"]]
    assert ids1 == sorted(ids1, reverse=True)
    assert not set(ids1) & set(ids2)
    assert max(ids2) < min(ids1)


def test_audit_page_size_capped(client):
    token = _admin_token(client)
    r = client.get("/api/admin/audit-logs?page_size=999", headers=_auth(token))
    assert r.status_code == 422  # le=100


# ---------- O3 审计日志导出 ----------


def _export(client, token: str, **params) -> tuple[int, bytes, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    r = client.get(f"/api/admin/audit-logs/export?{qs}" if qs else "/api/admin/audit-logs/export",
                   headers=_auth(token))
    assert r.status_code == 200, r.text
    # httpx Headers 的键是小写，统一转小写字典便于断言
    return r.status_code, r.content, {k.lower(): v for k, v in r.headers.items()}


def _csv_rows(content: bytes) -> list[list[str]]:
    import csv as _csv
    import io as _io

    assert content.startswith(b"\xef\xbb\xbf")  # utf-8-sig BOM（Excel 中文兼容）
    return list(_csv.reader(_io.StringIO(content.decode("utf-8-sig"))))


def test_audit_export_filtered_rows_match_list(client):
    """导出带过滤（action+resource+user）时，行集合与列表接口一致且列值正确。"""
    token = _admin_token(client)
    _make_flow(client, token, "导出流程A")
    _make_flow(client, token, "导出,流程B")  # 逗号进 detail JSON → CSV 引号转义
    client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    t2 = _login(client, "alice", "pass123456")
    _make_flow(client, t2, "alice的流程")  # alice 的操作不应出现在 admin 过滤结果里

    _, content, _ = _export(client, token, action="create", resource="flow", user="admin")
    rows = _csv_rows(content)
    assert rows[0] == ["id", "time", "username", "action", "resource_type", "resource_id", "detail", "ip"]
    data = rows[1:]
    assert len(data) == 2  # 只有 admin 的两条 create；alice 的 create 被过滤掉
    # 与列表接口同过滤条件的返回集合一致（id 倒序）
    listed = _actions(client, token, action="create", resource="flow", user="admin")
    assert [int(r[0]) for r in data] == [i["id"] for i in listed]
    for r, item in zip(data, listed):
        assert r[1] == item["created_at"]  # time 为 ISO 文本
        assert r[2] == "admin"
        assert r[3] == "create"
        assert r[4] == "flow"
        assert r[5] == str(item["resource_id"])
        assert r[7]  # ip 非空
        # detail 单元格是 JSON 文本（含逗号的流程名也完好）
        detail = json.loads(r[6])
        assert detail["username"] == "admin" and detail["name"]


def test_audit_export_no_filter_full(client):
    """无过滤导出 = 全量（行数与列表 total 一致），时间倒序。"""
    token = _admin_token(client)
    for i in range(3):
        _make_flow(client, token, f"全量导出{i}")

    total = _audit(client, token)["total"]
    _, content, headers = _export(client, token)
    rows = _csv_rows(content)
    assert len(rows) == total + 1  # 表头 + 全量行
    ids = [int(r[0]) for r in rows[1:]]
    assert ids == sorted(ids, reverse=True)
    assert headers["x-datasail-export-rows"] == str(total)


def test_audit_export_max_rows_truncation(client):
    """max_rows 截断：响应头标记 truncated，只导出上限行。"""
    token = _admin_token(client)
    for i in range(5):
        _make_flow(client, token, f"截断流程{i}")

    _, content, headers = _export(client, token, max_rows=2)
    assert headers.get("x-datasail-export-truncated") == "true"
    assert headers["x-datasail-export-rows"] == "2"
    rows = _csv_rows(content)
    assert len(rows) == 3  # 表头 + 2 行


def test_audit_export_admin_only(client):
    """导出与列表同权限：未登录 401，普通用户 403。"""
    token = _admin_token(client)
    client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    t2 = _login(client, "alice", "pass123456")

    assert client.get("/api/admin/audit-logs/export").status_code == 401
    assert client.get("/api/admin/audit-logs/export", headers=_auth(t2)).status_code == 403
    # 管理员 200 且是 CSV 附件
    r = client.get("/api/admin/audit-logs/export", headers=_auth(token))
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]


# ---------- S2 时间范围筛选（start_at/end_at，t_fb2a1596） ----------

def _seed_audit(client, *created_ats, action="login", resource_type="auth"):
    """直插审计行（显式 created_at，naive UTC），返回插入的 id 列表。"""
    from app import db as db_module
    from app.models import AuditLog

    ids = []
    db = db_module.SessionLocal()
    try:
        for ts in created_ats:
            row = AuditLog(
                action=action,
                resource_type=resource_type,
                detail={"username": "admin", "seed": ts.isoformat()},
                ip="127.0.0.1",
                created_at=ts,
            )
            db.add(row)
            db.flush()
            ids.append(row.id)
        db.commit()
    finally:
        db.close()
    return ids


def test_audit_filter_start_at(client):
    token = _admin_token(client)
    base = datetime(2026, 8, 5, 12, 0, 0)
    ids = _seed_audit(client, base, base + timedelta(days=1), base + timedelta(days=2))

    items = _actions(client, token, start_at="2026-08-06")
    got = {i["id"] for i in items}
    assert ids[1] in got and ids[2] in got  # 08-06 00:00:00 起的条目
    assert ids[0] not in got  # 08-05 12:00 在窗口外

    # ISO 时间串精确到秒（>= 含边界：12:00:00 整点仍命中，12:00:01 起才排除）
    items = _actions(client, token, start_at="2026-08-06T12:00:01")
    got = {i["id"] for i in items}
    assert ids[2] in got and ids[1] not in got
    assert ids[0] not in got


def test_audit_filter_end_at(client):
    token = _admin_token(client)
    base = datetime(2026, 8, 5, 12, 0, 0)
    ids = _seed_audit(client, base, base + timedelta(days=1), base + timedelta(days=2))

    items = _actions(client, token, end_at="2026-08-06")
    got = {i["id"] for i in items}
    assert ids[0] in got and ids[1] in got  # 08-06 23:59:59 及以前
    assert ids[2] not in got


def test_audit_filter_interval(client):
    token = _admin_token(client)
    base = datetime(2026, 8, 5, 12, 0, 0)
    ids = _seed_audit(client, base, base + timedelta(days=1), base + timedelta(days=2))

    items = _actions(client, token, start_at="2026-08-06", end_at="2026-08-07T11:59:59")
    got = {i["id"] for i in items}
    assert got == {ids[1]}


def test_audit_date_string_boundary_inclusive(client):
    """日期串边界含入：start 00:00:00 含当天 0 点整；end 23:59:59 含当天 23:59:59。"""
    token = _admin_token(client)
    ids = _seed_audit(
        client,
        datetime(2026, 8, 6, 0, 0, 0),        # 恰在 start 边界上
        datetime(2026, 8, 6, 23, 59, 59),     # 恰在 end 边界上
        datetime(2026, 8, 7, 0, 0, 1),
    )
    items = _actions(client, token, start_at="2026-08-06", end_at="2026-08-06")
    assert {i["id"] for i in items} == {ids[0], ids[1]}


def test_audit_invalid_time_422(client):
    token = _admin_token(client)
    for bad in ("not-a-date", "2026-13-99", "2026-08-01T25:00:00"):
        r = client.get(f"/api/admin/audit-logs?start_at={bad}", headers=_auth(token))
        assert r.status_code == 422
        assert r.json()["detail"]
    r = client.get("/api/admin/audit-logs?end_at=2026-08-01", headers=_auth(token))
    assert r.status_code == 200
    r = client.get("/api/admin/audit-logs?end_at=oops", headers=_auth(token))
    assert r.status_code == 422
    assert "无效的时间参数" in r.json()["detail"]


def test_audit_time_range_and_action_stacked(client):
    token = _admin_token(client)
    base = datetime(2026, 8, 5, 12, 0, 0)
    ids = _seed_audit(
        client,
        base,
        base + timedelta(days=1),
        base + timedelta(days=2),
        action="login_failed",
        resource_type="auth",
    )

    # 区间 + action 叠加（AND）：窗口内只有 login_failed 条目
    items = _actions(client, token, start_at="2026-08-06", action="login_failed")
    got = {i["id"] for i in items}
    assert got == {ids[1], ids[2]}
    # 换 action 互斥
    items = _actions(client, token, start_at="2026-08-06", action="create")
    assert {i["id"] for i in items} == set()
    # 用户筛选 + 时间叠加（测试自身的 admin 登录也会产生窗口内的审计行，
    # 故用包含断言：种子行全命中、窗口外种子行排除即可）
    items = _actions(client, token, start_at="2026-08-06", user="admin")
    got = {i["id"] for i in items}
    assert {ids[1], ids[2]} <= got and ids[0] not in got


# ---------- Run31-B 关键词搜索（keyword，t_3ec21a69） ----------

def _seed_audit_detail(client, *rows):
    """直插审计行（自定义 detail/action/resource_type），返回插入的 id 列表。"""
    from app import db as db_module
    from app.models import AuditLog

    ids = []
    db = db_module.SessionLocal()
    try:
        for detail, action, resource_type in rows:
            row = AuditLog(
                action=action,
                resource_type=resource_type,
                detail=detail,
                ip="127.0.0.1",
            )
            db.add(row)
            db.flush()
            ids.append(row.id)
        db.commit()
    finally:
        db.close()
    return ids


def test_audit_keyword_matches_username(client):
    """keyword 命中用户名（alice 本人的登录/建流程，及 admin 建 alice 的审计行）。"""
    token = _admin_token(client)
    client.post("/api/users", json={"username": "alice", "password": "pass123456"}, headers=_auth(token))
    t2 = _login(client, "alice", "pass123456")
    _make_flow(client, t2, "alice的流程")

    items = _actions(client, token, keyword="alice")
    assert items
    # alice 本人的 login + create flow 都在命中集内
    by_action = {(i["action"], i["resource_type"]) for i in items}
    assert ("login", "auth") in by_action
    assert ("create", "flow") in by_action
    # 命中的每行都「提到」alice：用户名命中，或详情文本命中
    # （如 admin 建 alice 用户那条：detail.name == "alice"，属关键词搜索的预期行为）
    assert all(
        i["username"] == "alice" or "alice" in json.dumps(i["detail"], ensure_ascii=False)
        for i in items
    )


def test_audit_keyword_matches_action(client):
    """keyword 命中操作类型（publish/duplicate），资源类型同参（flow）。"""
    token = _admin_token(client)
    fid = _make_flow(client, token, "关键词动作流程")
    client.post(f"/api/flows/{fid}/publish", headers=_auth(token))
    r = client.post(f"/api/flows/{fid}/duplicate", headers=_auth(token))
    copy_id = r.json()["id"]
    client.delete(f"/api/flows/{copy_id}", headers=_auth(token))

    items = _actions(client, token, keyword="publish")
    assert items and {i["action"] for i in items} == {"publish"}
    items = _actions(client, token, keyword="duplicate")
    assert items and {i["action"] for i in items} == {"duplicate"}
    # resource_type 命中：只有 flow 类条目
    items = _actions(client, token, keyword="flow")
    assert items and all(i["resource_type"] == "flow" for i in items)


def test_audit_keyword_matches_detail_resource_name(client):
    """keyword 命中详情里的资源名称（detail JSON 文本）。"""
    token = _admin_token(client)
    _make_flow(client, token, "虹膜扫描风险流程")
    _make_flow(client, token, "普通流程")

    items = _actions(client, token, keyword="虹膜")
    assert items
    assert all(i["detail"].get("name") == "虹膜扫描风险流程" for i in items)
    # 反向：普通流程不命中虹膜
    assert _actions(client, token, keyword="虹膜不存在") == []


def test_audit_keyword_no_match_empty(client):
    """关键词不命中返回空列表且 total=0（分页/计数随过滤联动）。"""
    token = _admin_token(client)
    _make_flow(client, token, "关键词流程")
    got = _audit(client, token, keyword="zzz_不存在的关键词")
    assert got["items"] == [] and got["total"] == 0


def test_audit_keyword_special_chars_literal(client):
    """%/_ 转义按字面匹配（防通配符注入）：只命中含字面字符的行，且不报错。"""
    token = _admin_token(client)
    ids = _seed_audit_detail(
        client,
        ({"name": "进度100%完成", "username": "admin"}, "update", "flow"),
        ({"name": "进度完成", "username": "admin"}, "update", "flow"),
        ({"name": "折扣_方案", "username": "admin"}, "update", "flow"),
        ({"name": "折扣方案", "username": "admin"}, "update", "flow"),
    )
    # '%' 字面：只命中含 % 的行（不作任意通配）
    r = client.get("/api/admin/audit-logs?keyword=%25", headers=_auth(token))
    assert r.status_code == 200
    assert {i["id"] for i in r.json()["items"]} == {ids[0]}
    # '_' 字面：只命中含下划线的那行（_ 不作单字符通配）
    r = client.get("/api/admin/audit-logs?keyword=%E6%8A%98%E6%89%A3_", headers=_auth(token))  # 折扣_
    assert r.status_code == 200
    assert {i["id"] for i in r.json()["items"]} == {ids[2]}
    # 反斜杠等特殊字符组合不报错
    r = client.get("/api/admin/audit-logs?keyword=%25_%5C%25", headers=_auth(token))  # %_\%
    assert r.status_code == 200


def test_audit_keyword_stacked_with_filters(client):
    """keyword 与 user/action 叠加（AND）。"""
    token = _admin_token(client)
    _make_flow(client, token, "星空检索流程")
    _make_flow(client, token, "麦田数据流程")

    items = _actions(client, token, keyword="星空", action="create")
    assert items and all(i["detail"].get("name") == "星空检索流程" for i in items)
    # 互斥组合：publish 里没有「星空」（未发布）
    assert _actions(client, token, keyword="星空", action="publish") == []
    items = _actions(client, token, keyword="麦田", user="admin")
    assert items and all(i["detail"].get("name") == "麦田数据流程" for i in items)


def test_audit_keyword_total_and_pagination(client):
    """total 随关键词过滤联动，分页只在过滤子集内翻页。"""
    token = _admin_token(client)
    for i in range(3):
        _make_flow(client, token, f"分页流程{i}")
    _make_flow(client, token, "独立流程")

    p1 = _audit(client, token, keyword="分页流程", page=1, page_size=2)
    assert p1["total"] == 3 and len(p1["items"]) == 2
    p2 = _audit(client, token, keyword="分页流程", page=2, page_size=2)
    assert p2["total"] == 3 and len(p2["items"]) == 1
    names = {i["detail"]["name"] for i in p1["items"] + p2["items"]}
    assert names == {"分页流程0", "分页流程1", "分页流程2"}
