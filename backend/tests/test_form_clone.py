"""表单克隆 API 测试（Run65-P11-2）。

覆盖：正常克隆（definition/settings/theme 逐字段相等）、缺省命名规则、
显式 name 生效、name 冲突 409、克隆后 status=draft 且源表单
replies/shares 不被复制、访问他人表单 404。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Form, FormResponse, FormShare, User


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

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


@pytest.fixture()
def auth_token(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture()
def db_session(client, tmp_path):
    """Direct DB session for inserting test data."""
    from app import db as db_module
    with db_module.SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_form_body(name="clone_src", title="满意度调查") -> dict:
    return {
        "name": name,
        "title": title,
        "description": "源表单描述",
        "definition": {
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名", "required": True},
                {"id": "f2", "type": "select", "label": "满意度",
                 "config": {"options": [{"label": "满意", "value": "4"}]}},
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
        },
        "settings": {"allow_anonymous": True, "collect_ip": True},
        "theme": "minimal",
    }


def _create_form(client, token: str, name="clone_src", title="满意度调查") -> dict:
    r = client.post("/api/forms", json=_make_form_body(name, title),
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201, r.text
    return r.json()


def _publish(client, token: str, form_id: int) -> str:
    r = client.post(f"/api/forms/{form_id}/publish",
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()["share_token"]


def _add_share(db: Session, form_id: int) -> FormShare:
    share = FormShare(form_id=form_id, token_hash="hash-" + str(form_id),
                      token_prefix="abcd1234")
    db.add(share)
    db.commit()
    db.refresh(share)
    return share


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestFormClone:
    """POST /api/forms/{id}/clone。"""

    def test_clone_copies_definition_settings_theme(self, client, auth_token):
        """正常克隆：definition/settings/theme 逐字段与源相等，title 加（副本）后缀。"""
        token = auth_token
        src = _create_form(client, token, name="deep_copy_src", title="客户反馈")

        r = client.post(f"/api/forms/{src['id']}/clone",
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["status"] == "draft"
        assert data["name"] == "deep_copy_src 的副本"
        assert data["title"] == "客户反馈（副本）"

        # 逐字段比对：克隆体的 definition / settings / theme 与源完全一致
        src_detail = client.get(f"/api/forms/{src['id']}",
                                headers={"Authorization": f"Bearer {token}"}).json()
        r2 = client.get(f"/api/forms/{data['id']}",
                        headers={"Authorization": f"Bearer {token}"})
        assert r2.status_code == 200
        clone = r2.json()
        assert clone["definition"] == src_detail["definition"]
        assert clone["settings"] == src_detail["settings"]
        assert clone["theme"] == src_detail["theme"]
        assert clone["description"] == "源表单描述"
        # 时间戳字段重置
        assert clone["published_at"] is None
        assert clone["closed_at"] is None

    def test_clone_default_naming_rule(self, client, auth_token):
        """缺省命名：name = f"{src.name} 的副本"，title = f"{src.title}（副本）"。"""
        token = auth_token
        src = _create_form(client, token, name="naming_src", title="命名规则")
        r = client.post(f"/api/forms/{src['id']}/clone",
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 201
        data = r.json()
        assert data["name"] == "naming_src 的副本"
        assert data["title"] == "命名规则（副本）"

    def test_clone_explicit_name_overrides(self, client, auth_token):
        """显式 name 生效：body 传 {"name": ...} 覆盖缺省命名。"""
        token = auth_token
        src = _create_form(client, token, name="explicit_src")
        r = client.post(f"/api/forms/{src['id']}/clone",
                        json={"name": "my_custom_clone"},
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["name"] == "my_custom_clone"
        # title 仍按缺省规则
        assert data["title"].endswith("（副本）")

    def test_clone_name_conflict_409(self, client, auth_token):
        """name 与现有表单冲突 → 409（对齐 POST /api/forms 行为）。"""
        token = auth_token
        src = _create_form(client, token, name="conflict_src")
        # 先造一个占位表单占用目标 name
        _create_form(client, token, name="occupied_name", title="占位")

        r = client.post(f"/api/forms/{src['id']}/clone",
                        json={"name": "occupied_name"},
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 409
        assert "已存在" in r.json()["detail"]

        # 缺省命名撞上已存在同名表单同样 409
        _create_form(client, token, name="conflict_src 的副本", title="占位2")
        r2 = client.post(f"/api/forms/{src['id']}/clone",
                         headers={"Authorization": f"Bearer {token}"})
        assert r2.status_code == 409

    def test_clone_resets_status_and_skips_replies_shares(self, client, auth_token, db_session):
        """克隆后 status=draft；源表单的 replies/shares 不被复制。"""
        token = auth_token
        src = _create_form(client, token, name="chain_src", title="链路隔离")
        share_token = _publish(client, token, src["id"])
        # 源表单：1 条回复 + 1 个分享（publish 自带）+ 再手工加 1 个
        r_sub = client.post(f"/form/{share_token}/responses",
                            json={"answers": {"f1": "张三"}})
        assert r_sub.status_code == 201
        _add_share(db_session, src["id"])

        r = client.post(f"/api/forms/{src['id']}/clone",
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 201, r.text
        clone_id = r.json()["id"]
        assert r.json()["status"] == "draft"

        # 源表单回复/分享数量不变
        src_detail = client.get(f"/api/forms/{src['id']}",
                                headers={"Authorization": f"Bearer {token}"}).json()
        assert src_detail["response_count"] == 1
        # 克隆体：0 回复 0 分享
        clone_detail = client.get(f"/api/forms/{clone_id}",
                                  headers={"Authorization": f"Bearer {token}"}).json()
        assert clone_detail["response_count"] == 0
        assert clone_detail["share_count"] == 0
        assert clone_detail["status"] == "draft"
        # DB 层面兜底断言
        assert db_session.query(FormResponse).filter(
            FormResponse.form_id == clone_id).count() == 0
        assert db_session.query(FormShare).filter(
            FormShare.form_id == clone_id).count() == 0

    def test_clone_published_source_stays_published(self, client, auth_token, db_session):
        """克隆已发布表单：源保持 published，副本为 draft 且 published_at 为空。"""
        token = auth_token
        src = _create_form(client, token, name="pub_src")
        _publish(client, token, src["id"])
        db_session.expire_all()
        src_row = db_session.query(Form).filter(Form.id == src["id"]).first()
        assert src_row.status == "published"
        assert src_row.published_at is not None

        r = client.post(f"/api/forms/{src['id']}/clone",
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 201
        assert r.json()["status"] == "draft"

        db_session.expire_all()
        src_row = db_session.query(Form).filter(Form.id == src["id"]).first()
        clone_row = db_session.query(Form).filter(
            Form.id == r.json()["id"]).first()
        # 源不受影响
        assert src_row.status == "published"
        assert src_row.published_at is not None
        # 副本重置
        assert clone_row.status == "draft"
        assert clone_row.published_at is None
        assert clone_row.closed_at is None
        assert clone_row.openapi_enabled is None

    def test_clone_other_users_form_404(self, client, auth_token, db_session):
        """非 owner 访问他人表单 → 404（不泄露存在性，get_owned_or_404 惯例）。

        auth_token 是 admin（can_access 对 admin 全放行），故用
        dependency_overrides 模拟普通用户身份发起克隆（同 test_form_anomaly 惯例）。
        """
        # admin 建一个自己的表单
        token = auth_token
        src = _create_form(client, token, name="owner_src", title="有主的表单")

        other = User(username="someone", password_hash="x", is_admin=False)
        db_session.add(other)
        db_session.commit()

        from app.main import app as _app
        from app.routers.deps import get_current_user

        _app.dependency_overrides[get_current_user] = lambda: other
        try:
            # 普通用户克隆他人（admin）的表单 → 404
            r = client.post(f"/api/forms/{src['id']}/clone",
                            headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == 404

            # 不存在的表单同样 404
            r2 = client.post("/api/forms/99999/clone",
                             headers={"Authorization": f"Bearer {token}"})
            assert r2.status_code == 404
        finally:
            _app.dependency_overrides.pop(get_current_user, None)
