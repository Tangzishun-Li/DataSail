"""Run58-A：数据源定义导出/导入 JSON——迁移完整性（密码密文不随包）。

覆盖验收逐条：
- 导出形状：connection 参数全量携带（name/db_type/host/port/database/username/
  options(含 ssl_mode/connect_timeout)/tags/mask_fields），format/exported_at/
  exported_by 标记；响应绝无 password 键（断言 raw JSON 无 password 子串）；
  password_configured 仅记「有没有」；
- 权限隔离：普通用户导出仅自己的，管理员导出全量（与列表口径一致）；
- 导入重建：删库后导入恢复同配置数据源，owner 归导入者，密码为空（库内断言），
  password_configured=true 条目追加「密码未随包」警告；
- 名称冲突加「（导入）」后缀（已存在 / 批内自撞两场景）；
- 容错：缺失必填 / db_type 非法 / port 非整数 / options 非法 / 条目非对象 →
  skipped + reason（不整体 500）；空清单 {imported:0}；缺 datasources 数组 422；
- 密码绝不落库：payload 显式带 password/password_encrypted 键 → 导入后
  password_encrypted 仍为空，响应不含任何密码值；
- 审计：export/import 的 detail 记录数量（count/imported/skipped/warnings），
  绝不落密码字段。
"""
from __future__ import annotations

import json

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


def _create_ds(client, token, *, name, db_type="mysql", host="db.internal", port=3306,
               database="sales", username="reader", password="secret-pw-123",
               options=None, tags=None, mask_fields=None):
    body = {
        "name": name,
        "db_type": db_type,
        "host": host,
        "port": port,
        "database": database,
        "username": username,
        "password": password,
        "options": options or ({"connect_timeout": 30, "ssl_mode": "require"} if db_type != "sqlite" else {}),
        "tags": tags or [],
        "mask_fields": mask_fields or [],
    }
    r = client.post("/api/datasources", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _export(client, token) -> dict:
    r = client.get("/api/datasources/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _import(client, token, payload: dict):
    return client.post("/api/datasources/import", json=payload, headers=_auth(token))


def _list_ds(client, token) -> list[dict]:
    r = client.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _db_assert_password_empty(ds_id: int):
    """直连测试库断言导入行 password_encrypted 为空（密码绝不落库）。"""
    from app import db as db_module

    with db_module.SessionLocal() as s:
        from app.models import DataSource

        row = s.get(DataSource, ds_id)
        assert row is not None and row.password_encrypted == ""


def _normal_user(client, admin, username="bob") -> tuple[str, int]:
    r = client.post("/api/users", json={"username": username, "password": "pass123456"}, headers=_auth(admin))
    assert r.status_code == 201, r.text
    bob = _login(client, username, "pass123456")
    users = client.get("/api/users", headers=_auth(admin)).json()
    bob_id = next(u["id"] for u in users if u["username"] == username)
    return bob, bob_id


def test_export_shape_and_password_not_leaked(client):
    """导出形状：连接参数全量（含 options/tags/mask_fields）、password_configured 标记、
    响应 raw JSON 无 password 键（密文绝不出现）。"""
    token = _login(client)
    _create_ds(
        client, token, name="订单库",
        options={"connect_timeout": 30, "ssl_mode": "require"},
        tags=["prod", "订单域"], mask_fields=["phone*", "id_card"],
    )
    pkg = _export(client, token)
    assert pkg["format"] == "datasail-datasources"
    assert pkg["format_version"] == 1
    assert pkg["exported_by"] == "admin"
    assert "exported_at" in pkg
    ds = pkg["datasources"][0]
    assert ds["name"] == "订单库"
    assert ds["db_type"] == "mysql"
    assert ds["host"] == "db.internal"
    assert ds["port"] == 3306
    assert ds["database"] == "sales"
    assert ds["username"] == "reader"
    assert ds["options"] == {"connect_timeout": 30, "ssl_mode": "require"}
    assert ds["tags"] == ["prod", "订单域"]
    assert ds["mask_fields"] == ["phone*", "id_card"]
    assert ds["password_configured"] is True  # 仅记「有没有」
    raw = json.dumps(pkg, ensure_ascii=False)
    # 断言「password 键」不存在：password_configured 允许（它本就是「有没有」标记），
    # 但任何 `"password"`（含 password_encrypted 等密文字段）绝不出现
    assert '"password"' not in raw, f"导出包出现 password 键: {raw}"
    for banned in ("secret-pw-123", "password_encrypted"):
        assert banned not in raw, f"导出包泄露敏感字段/值: {banned}"


def test_export_permission_isolation_normal_user(client):
    """权限隔离：普通用户导出仅自己的数据源；管理员导出全量（与列表口径一致）。"""
    admin = _login(client)
    _create_ds(client, admin, name="管理员库")
    bob, _ = _normal_user(client, admin)
    _create_ds(client, bob, name="我的库", password="bob-pw")

    admin_pkg = _export(client, admin)
    assert {d["name"] for d in admin_pkg["datasources"]} == {"管理员库", "我的库"}

    bob_pkg = _export(client, bob)
    assert [d["name"] for d in bob_pkg["datasources"]] == ["我的库"]


def test_import_rebuilds_and_password_stays_empty(client):
    """导入重建：删库后导回同配置，owner 归导入者，密码为空 + 「密码未随包」警告。"""
    token = _login(client)
    _create_ds(client, token, name="订单库", tags=["prod"], mask_fields=["phone*"])
    pkg = _export(client, token)

    # 删库 → 导出清单仍可导入重建
    for ds in _list_ds(client, token):
        assert client.delete(f"/api/datasources/{ds['id']}", headers=_auth(token)).status_code == 204
    assert _list_ds(client, token) == []

    r = _import(client, token, pkg)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1 and body["skipped"] == []
    assert any("密码未随包迁移" in w["reason"] for w in body["warnings"])

    items = _list_ds(client, token)
    assert len(items) == 1
    restored = items[0]
    assert restored["name"] == "订单库"
    assert restored["db_type"] == "mysql"
    assert restored["host"] == "db.internal"
    assert restored["port"] == 3306
    assert restored["database"] == "sales"
    assert restored["username"] == "reader"
    assert restored["tags"] == ["prod"]
    assert restored["mask_fields"] == ["phone*"]
    assert restored["options"]["connect_timeout"] == 30
    assert restored["options"]["ssl_mode"] == "require"
    _db_assert_password_empty(restored["id"])


def test_import_name_conflict_suffix(client):
    """名称冲突：已存在同名 → 导入加「（导入）」后缀；再导入 → 「（导入2）」。"""
    token = _login(client)
    _create_ds(client, token, name="订单库")
    pkg = _export(client, token)

    r = _import(client, token, pkg)
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1
    names = {d["name"] for d in _list_ds(client, token)}
    assert names == {"订单库", "订单库（导入）"}

    r = _import(client, token, pkg)
    assert r.status_code == 200, r.text
    names = {d["name"] for d in _list_ds(client, token)}
    assert names == {"订单库", "订单库（导入）", "订单库（导入2）"}


def test_import_batch_duplicate_names(client):
    """批内自撞防重：同批 3 条同名 → 「X」「X（导入）」「X（导入2）」（与流程导入同语义）。"""
    token = _login(client)
    payload = {
        "datasources": [
            {"name": "订单库", "db_type": "mysql", "host": "h1"},
            {"name": "订单库", "db_type": "mysql", "host": "h2"},
            {"name": "订单库", "db_type": "mysql", "host": "h3"},
        ]
    }
    r = _import(client, token, payload)
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 3 and r.json()["skipped"] == []
    by_name = {d["name"]: d for d in _list_ds(client, token)}
    assert set(by_name) == {"订单库", "订单库（导入）", "订单库（导入2）"}
    assert by_name["订单库"]["host"] == "h1"
    assert by_name["订单库（导入）"]["host"] == "h2"
    assert by_name["订单库（导入2）"]["host"] == "h3"


def test_import_skips_invalid_items(client):
    """容错：非法条目（缺 name / db_type 非法 / port 非整数 / options 非法 / 非对象）
    → skipped + reason，合法条目正常导入，不整体 500。"""
    token = _login(client)
    payload = {
        "datasources": [
            {"name": "合法库", "db_type": "mysql", "host": "h1"},
            {"name": "", "db_type": "mysql", "host": "h1"},                      # 缺 name
            {"name": "坏类型", "db_type": "oracle", "host": "h1"},               # db_type 非法
            {"name": "坏端口", "db_type": "mysql", "port": "abc"},               # port 非整数
            {"name": "坏配置", "db_type": "mysql", "options": {"connect_timeout": 99999}},  # options 非法
            "not-a-dict",                                                        # 非对象
            {"name": "坏标签", "db_type": "mysql", "tags": [123]},               # tags 非字符串数组
        ]
    }
    r = _import(client, token, payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1
    assert len(body["skipped"]) == 6
    reasons = " | ".join(s["reason"] for s in body["skipped"])
    assert "缺少必填字段 name" in reasons
    assert "db_type 非法" in reasons
    assert "port 必须为整数" in reasons
    assert "options 非法" in reasons
    assert "条目不是 JSON 对象" in reasons
    assert "tags 必须为非空字符串数组" in reasons
    assert len(_list_ds(client, token)) == 1


def test_import_password_never_stored_even_if_supplied(client):
    """安全：payload 显式携带 password / password_encrypted 键（恶意/误操作包）→
    声明式丢弃绝不落库；响应也不回显任何密码值。"""
    token = _login(client)
    payload = {
        "datasources": [
            {
                "name": "带密码包",
                "db_type": "mysql",
                "host": "h1",
                "password": "plain-secret-456",
                "password_encrypted": "garbage-cipher",
                "password_configured": True,
            }
        ]
    }
    r = _import(client, token, payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1
    raw = json.dumps(body, ensure_ascii=False)
    for banned in ("plain-secret-456", "garbage-cipher"):
        assert banned not in raw, f"导入响应回显敏感值: {banned}"
    items = _list_ds(client, token)
    assert len(items) == 1 and items[0]["name"] == "带密码包"
    _db_assert_password_empty(items[0]["id"])
    assert any("密码未随包迁移" in w["reason"] for w in body["warnings"])


def test_import_empty_and_malformed(client):
    """空清单 {imported:0}（200）；缺 datasources 数组 / 非数组 → 422 不 500。"""
    token = _login(client)
    r = _import(client, token, {"datasources": []})
    assert r.status_code == 200, r.text
    assert r.json() == {"imported": 0, "skipped": [], "warnings": []}

    r = _import(client, token, {"foo": 1})
    assert r.status_code == 422, r.text
    r = _import(client, token, {"datasources": "not-list"})
    assert r.status_code == 422, r.text
    r = _import(client, token, [{"name": "x", "db_type": "mysql"}])  # 裸数组非对象体
    assert r.status_code == 422, r.text


def test_export_import_audit_counts(client):
    """审计：export/import 的 detail 记录数量（count / imported / skipped / warnings），
    且不含任何 password 字段。"""
    token = _login(client)
    _create_ds(client, token, name="订单库")
    _create_ds(client, token, name="报表库")
    r = _export(client, token)
    assert len(r["datasources"]) == 2

    bad = {"datasources": [{"name": "坏", "db_type": "oracle"}]}
    r = _import(client, token, bad)
    assert r.status_code == 200, r.text
    import_body = r.json()
    assert import_body["imported"] == 0 and len(import_body["skipped"]) == 1

    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    exp = next(i for i in items if i["action"] == "export" and i["resource_type"] == "datasource")
    imp = [
        i for i in items
        if i["action"] == "import" and i["resource_type"] == "datasource"
    ][0]
    assert exp["detail"]["count"] == 2
    assert imp["detail"]["imported"] == 0
    assert imp["detail"]["skipped"] == 1
    assert imp["detail"]["warnings"] == 0
    for rec in (exp, imp):
        raw = json.dumps(rec["detail"], ensure_ascii=False)
        assert "password" not in raw, f"审计 detail 泄露敏感字段: {raw}"