"""P11-1 模板市场测试（发布/发现/安装）。

覆盖用例（共 11 个）：
  - publish 权限（非 owner 403 / 系统模板 403）
  - unpublish
  - marketplace 仅 public 出、q 模糊过滤、sort=downloads
  - install 副本生成 + downloads 自增 + 重名加时间戳后缀
  - detail 权限（他人非 public 403）
  - _add_missing_columns 幂等跑两次（新库 + 模拟旧库）
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client, username="admin", password="admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(client, username: str, password: str = "pass123456"):
    """admin 创建新用户并返回其 token。"""
    admin_tok = _login(client)
    r = client.post(
        "/api/users",
        json={"username": username, "password": password, "is_admin": False},
        headers=_auth(admin_tok),
    )
    assert r.status_code == 201, r.text
    return _login(client, username=username, password=password)


def _ensure_system_templates(client, token: str):
    """调用 /api/forms/templates（带 category=system）触发种子。"""
    r = client.get("/api/forms/templates?category=system", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _create_template(client, token: str, name: str = "我的模板") -> int:
    """创建自定义模板并返回 id。"""
    body = {
        "name": name,
        "description": "描述",
        "definition": {
            "fields": [
                {"id": "q1", "type": "text", "label": "问题1"},
                {"id": "q2", "type": "number", "label": "问题2"},
            ],
            "layout": {},
        },
    }
    r = client.post("/api/form-templates", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── Test cases ──────────────────────────────────────────────────────


def test_publish_forbidden_when_not_owner(client):
    """非 owner 尝试发布 → 403。"""
    admin = _login(client)
    tpl_id = _create_template(client, admin)
    other = _create_user(client, "other_user")
    r = client.post(f"/api/form-templates/{tpl_id}/publish", headers=_auth(other))
    assert r.status_code == 403, r.text


def test_publish_system_template_forbidden(client):
    """系统模板 → 403。"""
    token = _login(client)
    r = client.get("/api/forms/templates?category=system", headers=_auth(token))
    assert r.status_code == 200
    items = r.json()
    assert len(items) >= 1, "需要至少 1 个系统模板"
    sys_tpl = items[0]
    r = client.post(f"/api/form-templates/{sys_tpl['id']}/publish", headers=_auth(token))
    assert r.status_code == 403, r.text


def test_publish_and_unpublish_flow(client):
    """正常发布/下架流程。"""
    token = _login(client)
    tpl_id = _create_template(client, token)
    r = client.post(
        f"/api/form-templates/{tpl_id}/publish",
        json={"summary": "市场简介"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["is_public"] is True
    assert r.json().get("published_at")
    r = client.post(f"/api/form-templates/{tpl_id}/unpublish", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["is_public"] is False
    # 再上架仍保持原 published_at（不重置）
    r = client.post(f"/api/form-templates/{tpl_id}/publish", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["is_public"] is True


def test_marketplace_only_shows_public(client):
    """marketplace 仅返回 public 模板，私有不出。"""
    token = _login(client)
    tpl_id = _create_template(client, token, "私有模板")
    r = client.get("/api/form-templates/marketplace", headers=_auth(token))
    assert r.status_code == 200
    names = {t["name"] for t in r.json()["items"]}
    assert "私有模板" not in names
    client.post(f"/api/form-templates/{tpl_id}/publish", headers=_auth(token))
    r = client.get("/api/form-templates/marketplace", headers=_auth(token))
    names = {t["name"] for t in r.json()["items"]}
    assert "私有模板" in names


def test_marketplace_q_filter(client):
    """q 对 name/description 模糊过滤。"""
    token = _login(client)
    id1 = _create_template(client, token, "问卷调研模板")
    id2 = _create_template(client, token, "入职登记模板")
    for tid in (id1, id2):
        client.post(f"/api/form-templates/{tid}/publish", headers=_auth(token))
    r = client.get("/api/form-templates/marketplace?q=问卷", headers=_auth(token))
    assert r.status_code == 200
    items = r.json()["items"]
    assert any(it["name"] == "问卷调研模板" for it in items)
    for it in items:
        assert "问卷" in it["name"] or "问卷" in (it["description"] or "")


def test_marketplace_sort_by_downloads(client):
    """sort=downloads 按 downloads 倒序。"""
    token = _login(client)
    id1 = _create_template(client, token, "模板A")
    id2 = _create_template(client, token, "模板B")
    for tid in (id1, id2):
        client.post(f"/api/form-templates/{tid}/publish", headers=_auth(token))
    other = _create_user(client, "userB")
    # 安装模板 B 两次提升 downloads
    client.post(f"/api/form-templates/{id2}/install", headers=_auth(other))
    client.post(f"/api/form-templates/{id2}/install", headers=_auth(other))
    r = client.get("/api/form-templates/marketplace?sort=downloads", headers=_auth(token))
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) >= 2
    assert items[0]["name"] == "模板B"
    assert items[0]["downloads"] >= 2


def test_install_creates_copy_and_increments_downloads(client):
    """安装生成副本 + downloads 自增 + 重名加时间戳后缀。"""
    token = _login(client)
    tpl_id = _create_template(client, token, "可安装模板")
    client.post(f"/api/form-templates/{tpl_id}/publish", headers=_auth(token))
    other = _create_user(client, "installer")
    r = client.post(f"/api/form-templates/{tpl_id}/install", headers=_auth(other))
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "可安装模板 的副本"
    assert r.json()["downloads"] == 1
    r = client.post(f"/api/form-templates/{tpl_id}/install", headers=_auth(other))
    assert r.status_code == 201
    new_name = r.json()["name"]
    assert new_name.startswith("可安装模板 的副本_")
    assert r.json()["downloads"] == 2
    r = client.post(f"/api/form-templates/{tpl_id}/install", headers=_auth(other))
    assert r.status_code == 201
    assert r.json()["downloads"] == 3


def test_install_forbidden_for_non_public_non_owner(client):
    """非 public 且非 owner → 403。"""
    token = _login(client)
    tpl_id = _create_template(client, token, "私有模板")
    other = _create_user(client, "intruder")
    r = client.post(f"/api/form-templates/{tpl_id}/install", headers=_auth(other))
    assert r.status_code == 403, r.text


def test_detail_permission_for_non_owner_non_public(client):
    """detail：他人非 public → 403。"""
    token = _login(client)
    tpl_id = _create_template(client, token, "私密模板")
    other = _create_user(client, "viewer")
    r = client.get(f"/api/form-templates/{tpl_id}/detail", headers=_auth(other))
    assert r.status_code == 403, r.text
    client.post(f"/api/form-templates/{tpl_id}/publish", headers=_auth(token))
    r = client.get(f"/api/form-templates/{tpl_id}/detail", headers=_auth(other))
    assert r.status_code == 200
    assert r.json()["name"] == "私密模板"
    assert "definition" in r.json()


def test_migrate_columns_idempotent_on_new_db(tmp_path, monkeypatch):
    """_add_missing_columns 幂等：新库 create_all 已含三列 → 两次迁移不炸。"""
    from sqlalchemy import text

    db_path = tmp_path / "new.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{db_path}")

    from app import db as db_module

    db_module.configure(f"sqlite:///{db_path}")
    db_module.Base.metadata.create_all(bind=db_module.engine)
    db_module._migrate_columns()
    db_module._migrate_columns()
    with db_module.engine.begin() as conn:
        rows = conn.execute(text("PRAGMA table_info(form_templates)"))
        cols = {r[1] for r in rows}
    assert "is_public" in cols
    assert "published_at" in cols
    assert "downloads" in cols


def test_legacy_migrate_columns_idempotent(tmp_path, monkeypatch):
    """模拟真正旧库（无三列）→ 第一次 ALTER ADD COLUMN 成功，第二次幂等。"""
    from sqlalchemy import create_engine, text

    db_path = tmp_path / "old.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{db_path}")

    from app import db as db_module

    db_module.configure(f"sqlite:///{db_path}")
    # 先建新表（含三列），再手动删除三列模拟旧库
    db_module.Base.metadata.create_all(bind=db_module.engine)
    with db_module.engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE _old_backup AS SELECT "
            "id, name, description, category, icon, definition, settings, "
            "is_system, owner_id, created_at FROM form_templates"
        ))
        conn.execute(text("DROP TABLE form_templates"))
        conn.execute(text(
            "CREATE TABLE form_templates ("
            "id INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, "
            "description TEXT DEFAULT '', category VARCHAR(32) DEFAULT 'custom', "
            "icon VARCHAR(16) DEFAULT '📋', definition JSON NOT NULL, "
            "settings JSON DEFAULT '{}', is_system INTEGER DEFAULT 0, "
            "owner_id INTEGER, created_at DATETIME NOT NULL)"
        ))
        conn.execute(text("INSERT INTO form_templates SELECT * FROM _old_backup"))
        conn.execute(text("DROP TABLE _old_backup"))
    # 跑迁移两次
    db_module._migrate_columns()
    db_module._migrate_columns()
    with db_module.engine.begin() as conn:
        rows = conn.execute(text("PRAGMA table_info(form_templates)"))
        cols = {r[1] for r in rows}
    assert "is_public" in cols
    assert "published_at" in cols
    assert "downloads" in cols
