"""Run43-D 用户批量导入（CSV 建号 + 一次性密码回显）集成测试。

覆盖验收点：
- 混合成功/失败批次：单行失败（弱密码/用户名已存在）不阻断整批，返回
  {created, errors}（row 为 1-based 行号，reason 中文原因）；
- 同一请求内用户名重复：先到先建，后到行报「用户名已存在」；
- password 缺省由服务端生成随机串（secrets.token_urlsafe(12)），明文仅本响应
  返回一次、落库只存哈希（任何后续接口查不回明文）；
- 空密码用户沿用 O4 语义：must_change_password=true 首登强制改密（改密后清零）；
  显式提供密码的行不置位（与单建 create_user 行为一致）；
- nickname / is_admin / is_active 字段落库生效；
- 越权：非管理员 403、未登录 401；rows 为空 422；
- 审计：action=batch_import，detail 带 created/errors 计数与失败原因分布，
  不落任何密码；整批 0 成功仍落审计。
"""
from __future__ import annotations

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
    assert "access_token" in r.json(), f"预期直接发正式 token，实际 {r.json()}"
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _import(client, token: str, rows: list[dict]) -> dict:
    r = client.post("/api/users/batch-import", json={"rows": rows}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _import_raw(client, token: str, rows: list[dict]):
    return client.post("/api/users/batch-import", json={"rows": rows}, headers=_auth(token))


# ---------- 一、混合成功/失败批次：单行失败不阻断整批 ----------

def test_batch_import_mixed_success_failure(client):
    admin = _login(client)
    body = _import(
        client, admin,
        [
            {"username": "zhangsan", "nickname": "张三"},
            {"username": "lisi", "password": "lisi123456", "nickname": "李四", "is_admin": True},
            {"username": "weak", "password": "123"},            # 弱密码 → 该行失败
            {"username": "admin"},                              # 已存在 → 该行失败
        ],
    )
    assert [c["username"] for c in body["created"]] == ["zhangsan", "lisi"]
    assert len(body["errors"]) == 2, body
    by_row = {e["row"]: e["reason"] for e in body["errors"]}
    assert by_row[3] == "密码需 6-128 位", by_row
    assert by_row[4] == "用户名已存在", by_row

    # 成功行落库：昵称/角色正确
    users = {u["username"]: u for u in client.get("/api/users", headers=_auth(admin)).json()}
    assert users["zhangsan"]["nickname"] == "张三"
    assert users["zhangsan"]["is_admin"] is False
    assert users["lisi"]["is_admin"] is True
    # 失败行未创建
    assert "weak" not in users


def test_batch_import_duplicate_rows_within_batch(client):
    """同一请求内重复用户名：先到先建，后到行报「用户名已存在」。"""
    admin = _login(client)
    body = _import(client, admin, [{"username": "alice"}, {"username": "alice"}])
    assert [c["username"] for c in body["created"]] == ["alice"]
    assert len(body["errors"]) == 1 and body["errors"][0]["row"] == 2
    assert body["errors"][0]["reason"] == "用户名已存在"


def test_batch_import_weak_password_and_long_username_per_row(client):
    admin = _login(client)
    body = _import(
        client, admin,
        [
            {"username": "x" * 65},          # 超长用户名 → 该行失败
            {"username": "okuser"},          # 正常行不受影响
            {"username": "shortpwd", "password": "12345"},  # 弱密码 → 该行失败
            {"username": "   "},             # 空白用户名 → 该行失败
        ],
    )
    assert [c["username"] for c in body["created"]] == ["okuser"]
    assert {e["row"]: e["reason"] for e in body["errors"]} == {
        1: "用户名过长（最多 64 字符）",
        3: "密码需 6-128 位",
        4: "用户名不能为空",
    }


def test_batch_import_empty_rows_422(client):
    admin = _login(client)
    r = _import_raw(client, admin, [])
    assert r.status_code == 422, r.text


# ---------- 二、随机密码用户：首登强制改密（O4 语义） ----------

def test_batch_import_random_password_first_login_must_change(client):
    admin = _login(client)
    body = _import(
        client, admin,
        [
            {"username": "randpwd"},                            # 缺省密码 → 服务端生成
            {"username": "fixedpwd", "password": "fixed123456"},  # 显式密码 → 不强制
        ],
    )
    created = {c["username"]: c for c in body["created"]}
    # 明文密码本响应可见
    assert len(created["randpwd"]["password"]) >= 12, created["randpwd"]
    assert created["fixedpwd"]["password"] == "fixed123456"

    # 落库只存哈希：任何查询都拿不回明文
    users = {u["username"]: u for u in client.get("/api/users", headers=_auth(admin)).json()}
    assert "password" not in users["randpwd"]

    # 随机密码用户：首登响应 must_change_password=True（O4 强制改密）
    r = client.post("/api/auth/login", json={"username": "randpwd", "password": created["randpwd"]["password"]})
    assert r.status_code == 200, r.text
    assert r.json()["must_change_password"] is True
    tok = r.json()["access_token"]
    # 改密成功后标志清零（重新登录返回 False）
    r = client.post(
        "/api/me/password",
        json={"old_password": created["randpwd"]["password"], "new_password": "newpass123456"},
        headers=_auth(tok),
    )
    assert r.status_code == 200, r.text
    r = client.post("/api/auth/login", json={"username": "randpwd", "password": "newpass123456"})
    assert r.status_code == 200 and r.json()["must_change_password"] is False, r.text

    # 显式密码用户：与单建 create_user 一致，不强制改密
    r = client.post("/api/auth/login", json={"username": "fixedpwd", "password": "fixed123456"})
    assert r.status_code == 200 and r.json()["must_change_password"] is False, r.text


# ---------- 三、字段落库 / 越权 ----------

def test_batch_import_fields_honored(client):
    admin = _login(client)
    body = _import(
        client, admin,
        [
            {"username": "boss", "is_admin": True},
            {"username": "dormant", "is_active": False},
            {"username": "plainuser"},
        ],
    )
    assert len(body["created"]) == 3 and body["errors"] == []
    users = {u["username"]: u for u in client.get("/api/users", headers=_auth(admin)).json()}
    assert users["boss"]["is_admin"] is True
    assert users["dormant"]["is_active"] is False
    assert users["plainuser"]["is_active"] is True
    # 被禁用账号登录被拒（is_active 生效）
    r = client.post("/api/auth/login", json={"username": "dormant", "password": body["created"][1]["password"]})
    assert r.status_code == 403, r.text


def test_batch_import_forbidden_for_non_admin(client):
    admin = _login(client)
    r = client.post(
        "/api/users",
        json={"username": "bob", "password": "pass123456", "is_admin": False},
        headers=_auth(admin),
    )
    assert r.status_code == 201, r.text
    bob_tok = _login(client, "bob", "pass123456")

    r = _import_raw(client, bob_tok, [{"username": "x"}])
    assert r.status_code == 403, r.text
    # 未登录 → 401
    r = client.post("/api/users/batch-import", json={"rows": [{"username": "x"}]})
    assert r.status_code == 401, r.text


# ---------- 四、审计 ----------

def test_batch_import_audit_logged(client):
    admin = _login(client)
    body = _import(
        client, admin,
        [
            {"username": "audit_ok"},
            {"username": "admin"},          # 已存在 → 失败行
            {"username": "audit_weak", "password": "1"},  # 弱密码 → 失败行
        ],
    )
    assert len(body["created"]) == 1 and len(body["errors"]) == 2

    rows = client.get(
        "/api/admin/audit-logs?action=batch_import&resource=user", headers=_auth(admin)
    ).json()["items"]
    assert len(rows) == 1, rows
    detail = rows[0]["detail"]
    assert detail["created"] == 1, detail
    assert detail["errors"] == 2, detail
    assert set(detail["error_reasons"]) == {"用户名已存在", "密码需 6-128 位"}, detail
    # 审计不落任何密码：detail 只允许计数与原因分布（created 行明文绝不进审计）
    plaintext = body["created"][0]["password"]
    assert plaintext not in str(detail), detail
    assert set(detail.keys()) == {"created", "errors", "error_reasons", "username"}, detail


def test_batch_import_audit_logged_even_all_failed(client):
    """整批 0 成功仍落审计（管理员批量操作必须留痕）。"""
    admin = _login(client)
    body = _import(client, admin, [{"username": "admin"}, {"username": "admin"}])
    assert body["created"] == [] and len(body["errors"]) == 2

    rows = client.get(
        "/api/admin/audit-logs?action=batch_import&resource=user", headers=_auth(admin)
    ).json()["items"]
    assert len(rows) == 1, rows
    detail = rows[0]["detail"]
    assert detail["created"] == 0 and detail["errors"] == 2, detail
