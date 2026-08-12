"""Run46-B 用户列表导出 CSV（管理员账号盘点/审计）集成测试。

覆盖验收点：
- 非管理员 403 / 未登录 401；管理员 200；
- UTF-8 BOM 头存在（\\xef\\xbb\\xbf），Excel 打开中文不乱码；
- 表头 username/nickname/role/enabled/created_at/last_login_at；
- 全量导出包含全部用户（含昵称、角色、状态、时间列）；
- 筛选参数生效：role=admin/user、status=active/disabled、keyword 子串
  （用户名/昵称，大小写不敏感），AND 叠加，与列表页筛选链同口径；
- 审计留痕：action=user_export，detail 带导出条数 count（含 0 条场景）。
"""
from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-0123456789abcdef")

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


def _export(client, token: str, **params) -> tuple[int, bytes, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    r = client.get(f"/api/users/export?{qs}" if qs else "/api/users/export", headers=_auth(token))
    return r.status_code, r.content, {k.lower(): v for k, v in r.headers.items()}


def _csv_rows(content: bytes) -> list[list[str]]:
    """BOM 校验 + CSV 解析：首字节必须为 UTF-8 BOM（Excel 中文兼容）。"""
    assert content.startswith(b"\xef\xbb\xbf"), content[:16]
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def _make_user(client, token: str, username: str, nickname: str | None = None, is_admin: bool = False, is_active: bool = True) -> None:
    """批量导入建用户（Run43-D 接口支持 nickname/is_active 字段；单建接口只收
    username/password/is_admin，昵称只能走批量导入）。显式给密码 → 不触发强制改密。"""
    body: dict = {"username": username, "password": "pass123456", "is_admin": is_admin}
    if nickname is not None:
        body["nickname"] = nickname
    if not is_active:
        body["is_active"] = False
    r = client.post("/api/users/batch-import", json={"rows": [body]}, headers=_auth(token))
    assert r.status_code == 201 and r.json()["errors"] == [], r.text


# ---------- 一、权限 ----------

def test_export_forbidden_for_non_admin(client):
    admin = _login(client)
    _make_user(client, admin, "bob")
    bob_tok = _login(client, "bob", "pass123456")

    r = client.get("/api/users/export", headers=_auth(bob_tok))
    assert r.status_code == 403, r.text
    # 未登录 → 401
    r = client.get("/api/users/export")
    assert r.status_code == 401, r.text


# ---------- 二、全量导出：BOM / 表头 / 内容 ----------

def test_export_full_contains_all_users(client):
    admin = _login(client)
    _make_user(client, admin, "alice", nickname="爱丽丝")
    _make_user(client, admin, "boss", nickname="老板", is_admin=True)
    _make_user(client, admin, "dormant", nickname="休眠号", is_active=False)

    st, content, headers = _export(client, admin)
    assert st == 200
    assert "attachment" in headers.get("content-disposition", ""), headers
    assert "users_" in headers.get("content-disposition", ""), headers
    assert headers.get("x-datasail-export-rows") == "4", headers

    rows = _csv_rows(content)
    assert rows[0] == ["username", "nickname", "role", "enabled", "created_at", "last_login_at"], rows[0]
    data = {r[0]: r for r in rows[1:]}
    assert set(data) == {"admin", "alice", "boss", "dormant"}, data.keys()
    # 角色/状态中文值 + 昵称
    assert data["boss"][1] == "老板" and data["boss"][2] == "管理员" and data["boss"][3] == "启用"
    assert data["alice"][1] == "爱丽丝" and data["alice"][2] == "普通用户" and data["alice"][3] == "启用"
    assert data["dormant"][2] == "普通用户" and data["dormant"][3] == "停用"
    # 时间列非空（created_at 一定有值），last_login_at 未登录为空白
    assert data["admin"][4] != ""
    assert data["alice"][4] != ""
    assert data["dormant"][5] == ""  # 从未登录（本测试未登过）
    # 行按 id 升序（列表接口同口径）：admin 是 id=1 首行
    assert rows[1][0] == "admin"


def test_export_last_login_at_reflects_login(client):
    """last_login_at 直接用 User.last_login_at：登录过的用户该列非空。"""
    admin = _login(client)
    _make_user(client, admin, "alice")
    _login(client, "alice", "pass123456")

    _, content, _ = _export(client, admin)
    rows = _csv_rows(content)
    data = {r[0]: r for r in rows[1:]}
    assert data["alice"][5] != "", data["alice"]
    assert data["admin"][5] != ""  # 本测试 admin 已登录


# ---------- 三、筛选参数生效（role/enabled/keyword，AND 叠加） ----------

def test_export_filter_role(client):
    admin = _login(client)
    _make_user(client, admin, "alice")
    _make_user(client, admin, "boss", is_admin=True)

    _, content, _ = _export(client, admin, role="admin")
    rows = _csv_rows(content)
    names = {r[0] for r in rows[1:]}
    assert names == {"admin", "boss"}, names

    _, content, _ = _export(client, admin, role="user")
    rows = _csv_rows(content)
    names = {r[0] for r in rows[1:]}
    assert names == {"alice"}, names


def test_export_filter_status(client):
    admin = _login(client)
    _make_user(client, admin, "alice")
    _make_user(client, admin, "dormant", is_active=False)

    _, content, _ = _export(client, admin, status="active")
    rows = _csv_rows(content)
    names = {r[0] for r in rows[1:]}
    assert names == {"admin", "alice"}, names

    _, content, _ = _export(client, admin, status="disabled")
    rows = _csv_rows(content)
    names = {r[0] for r in rows[1:]}
    assert names == {"dormant"}, names


def test_export_filter_keyword(client):
    admin = _login(client)
    _make_user(client, admin, "alice", nickname="爱丽丝")
    _make_user(client, admin, "bob_li", nickname="李四")
    _make_user(client, admin, "carol", nickname="王五")

    # 用户名子串（大小写不敏感）
    _, content, _ = _export(client, admin, keyword="BOB")
    rows = _csv_rows(content)
    assert {r[0] for r in rows[1:]} == {"bob_li"}

    # 昵称子串
    _, content, _ = _export(client, admin, keyword="丽丝")
    rows = _csv_rows(content)
    assert {r[0] for r in rows[1:]} == {"alice"}

    # keyword + role + status 叠加（AND）：搜索「无匹配」→ 空导出（仍 200 + BOM）
    _, content, _ = _export(client, admin, keyword="xyz", role="admin", status="active")
    rows = _csv_rows(content)
    assert rows[1:] == []


# ---------- 四、审计留痕 ----------

def test_export_audit_logged(client):
    admin = _login(client)
    _make_user(client, admin, "alice")
    _make_user(client, admin, "boss", is_admin=True)

    st, _, headers = _export(client, admin, role="admin")
    assert st == 200 and headers.get("x-datasail-export-rows") == "2"

    rows = client.get(
        "/api/admin/audit-logs?action=user_export&resource=user", headers=_auth(admin)
    ).json()["items"]
    assert len(rows) == 1, rows
    detail = rows[0]["detail"]
    assert detail["count"] == 2, detail
    assert rows[0]["user_id"] is not None  # 操作者留痕

    # 筛选后的空导出同样留痕（count=0）
    _export(client, admin, keyword="no_such_user")
    rows = client.get(
        "/api/admin/audit-logs?action=user_export&resource=user", headers=_auth(admin)
    ).json()["items"]
    assert len(rows) == 2 and rows[0]["detail"]["count"] == 0, rows
