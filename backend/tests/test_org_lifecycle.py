"""组织生命周期闭环测试（orgspace X5：设置 / 转让 / 删除级联）。

验收硬门槛（卡面 + 00 文档 §6/§9 冻结契约）：
- PATCH 改名记 change_log(update)；
- POST /transfer 仅 owner、目标须成员且 admin+，成功后原 owner 降 admin，
  角色矩阵逐行核对，change_log(permission_change)+audit_logs 双轨；
- DELETE ?confirm=name 名称不符 400；删除后 members/invites 级联清空，
  七资源 org_id 归还 NULL（创建者个人空间），每实体一条 update 留痕。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_orgs_api.py 同款隔离模式）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


def _login(client: TestClient, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client: TestClient, admin_token: str, username: str) -> str:
    """管理员建账号并登录，返回该账号 token。"""
    r = client.post(
        "/api/users",
        json={"username": username, "password": f"{username}-pass-123"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, f"{username}-pass-123")


@pytest.fixture()
def admin_token(client) -> str:
    return _login(client, "admin", "admin123")


def _create_org(client: TestClient, token: str, name: str = "研发组") -> int:
    r = client.post("/api/orgs", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _role_matrix(client: TestClient, token: str, org_id: int) -> dict[str, str]:
    """成员名 → 角色 映射（角色矩阵核对用）。"""
    r = client.get(f"/api/orgs/{org_id}/members", headers=_auth(token))
    assert r.status_code == 200, r.text
    return {m["user"]["username"]: m["role"] for m in r.json()}


def _add_member(
    client: TestClient, owner_token: str, admin_token: str,
    org_id: int, username: str, role: str,
) -> tuple[str, int]:
    """发邀请→新用户接受入组。返回 (新成员 token, user_id)。"""
    r = client.post(
        f"/api/orgs/{org_id}/invites", json={"role": role}, headers=_auth(owner_token)
    )
    assert r.status_code == 201, r.text
    invite_token = r.json()["invite_url"].rsplit("/", 1)[1]
    token = _make_user(client, admin_token, username)
    r = client.post(f"/api/invites/{invite_token}/accept", headers=_auth(token))
    assert r.status_code == 200, r.text
    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(owner_token)).json()
    uid = next(m["user"]["id"] for m in members if m["user"]["username"] == username)
    return token, uid


# ── PATCH 组织设置 ──


def test_patch_org_rename_logs_update(client, admin_token):
    """改名成功 + change_log(update) 带 diff。"""
    org_id = _create_org(client, admin_token)
    r = client.patch(
        f"/api/orgs/{org_id}",
        json={"name": "新名字", "description": "新描述"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "新名字"
    assert body["description"] == "新描述"

    items = client.get(
        f"/api/orgs/{org_id}/changes", headers=_auth(admin_token)
    ).json()["items"]
    updates = [i for i in items if i["entity_type"] == "org" and i["action"] == "update"]
    assert updates, "改名必须留 update 记录"
    diff = updates[0]["diff"] or {}
    assert diff.get("name") == ["研发组", "新名字"]
    assert diff.get("description") == ["", "新描述"]


def test_patch_org_editor_403_non_member_404(client, admin_token):
    """editor 改组织设置 403；非成员 PATCH 组织 404（不泄露存在性）。"""
    org_id = _create_org(client, admin_token)
    ed_token, _ = _add_member(
        client, admin_token, admin_token, org_id, "ed", "editor"
    )

    r = client.patch(
        f"/api/orgs/{org_id}", json={"name": "越权改名"}, headers=_auth(ed_token)
    )
    assert r.status_code == 403

    mallory_token = _make_user(client, admin_token, "mallory")
    r = client.patch(
        f"/api/orgs/{org_id}", json={"name": "外人改名"}, headers=_auth(mallory_token)
    )
    assert r.status_code == 404


# ── POST /{id}/transfer 转让 ──


def test_transfer_success_role_matrix_and_dual_log(client, admin_token):
    """owner → admin 转让：矩阵翻转 + 双轨留痕 + 原 owner 降 admin。"""
    org_id = _create_org(client, admin_token)
    bob_token, bob_uid = _add_member(
        client, admin_token, admin_token, org_id, "bob", "admin"
    )

    # 转让前矩阵：admin=owner / bob=admin
    assert _role_matrix(client, admin_token, org_id) == {"admin": "owner", "bob": "admin"}

    r = client.post(
        f"/api/orgs/{org_id}/transfer",
        json={"to_user_id": bob_uid},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["my_role"] == "admin"  # 原 owner 视角已降 admin

    # 转让后矩阵：bob=owner / admin=admin —— 新 owner 全权可见
    matrix = _role_matrix(client, bob_token, org_id)
    assert matrix == {"admin": "admin", "bob": "owner"}

    # 新 owner 行受保护：原 owner（现 admin）改/删它 → 403
    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(bob_token)).json()
    new_owner_mid = next(m["id"] for m in members if m["role"] == "owner")
    r = client.patch(
        f"/api/orgs/{org_id}/members/{new_owner_mid}",
        json={"role": "viewer"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 403
    r = client.delete(
        f"/api/orgs/{org_id}/members/{new_owner_mid}",
        headers=_auth(admin_token),
    )
    assert r.status_code == 403

    # 双轨：change_log(permission_change) 人话摘要含「转让」
    changes = client.get(
        f"/api/orgs/{org_id}/changes",
        params={"entity_type": "member"},
        headers=_auth(bob_token),
    ).json()["items"]
    assert any(
        c["action"] == "permission_change" and "转让" in c["summary"] for c in changes
    )

    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.action == "org_permission_change")
            .all()
        )
    assert any(
        (r.detail or {}).get("transfer_to") is not None for r in rows
    ), "audit_logs 必须有转让痕迹（detail.transfer_to）"


def test_transfer_only_owner_can_initiate(client, admin_token):
    """admin/viewer 发起转让一律 403；非成员 404；失败后角色矩阵原样。"""
    org_id = _create_org(client, admin_token)
    bob_token, bob_uid = _add_member(
        client, admin_token, admin_token, org_id, "bob", "admin"
    )
    cat_token, cat_uid = _add_member(
        client, admin_token, admin_token, org_id, "cat", "viewer"
    )

    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
    uid_by_name = {m["user"]["username"]: m["user"]["id"] for m in members}
    admin_uid = uid_by_name["admin"]

    r = client.post(
        f"/api/orgs/{org_id}/transfer",
        json={"to_user_id": admin_uid},
        headers=_auth(bob_token),  # admin 发起
    )
    assert r.status_code == 403
    r = client.post(
        f"/api/orgs/{org_id}/transfer",
        json={"to_user_id": admin_uid},
        headers=_auth(cat_token),  # viewer 发起
    )
    assert r.status_code == 403

    # 非成员发起 404（不泄露存在性）
    mallory_token = _make_user(client, admin_token, "mallory")
    r = client.post(
        f"/api/orgs/{org_id}/transfer",
        json={"to_user_id": admin_uid},
        headers=_auth(mallory_token),
    )
    assert r.status_code == 404

    # 矩阵未被破坏（无半写状态）
    assert _role_matrix(client, admin_token, org_id) == {
        "admin": "owner", "bob": "admin", "cat": "viewer",
    }


def test_transfer_target_requirements(client, admin_token):
    """目标须成员且 admin 及以上：editor/viewer 400、非成员 403、不存在 404。"""
    org_id = _create_org(client, admin_token)
    _, ed_uid = _add_member(client, admin_token, admin_token, org_id, "ed", "editor")

    # editor 不够格 → 400
    r = client.post(
        f"/api/orgs/{org_id}/transfer", json={"to_user_id": ed_uid},
        headers=_auth(admin_token),
    )
    assert r.status_code == 400

    # 已注册但未入组的用户 → 403（目标必须是组织成员）
    outsider_token = _make_user(client, admin_token, "outsider")
    r2 = client.get("/api/users", headers=_auth(admin_token))
    assert r2.status_code == 200
    out_uid = next(u["id"] for u in r2.json() if u["username"] == "outsider")
    r = client.post(
        f"/api/orgs/{org_id}/transfer", json={"to_user_id": out_uid},
        headers=_auth(admin_token),
    )
    assert r.status_code == 403

    # 用户不存在 → 404
    r = client.post(
        f"/api/orgs/{org_id}/transfer", json={"to_user_id": 999999},
        headers=_auth(admin_token),
    )
    assert r.status_code == 404

    # 失败后矩阵原样（无半写状态）
    assert _role_matrix(client, admin_token, org_id) == {"admin": "owner", "ed": "editor"}


# ── DELETE 级联归还 ──


def _seed_org_resources(client, admin_token: str, org_id: int) -> None:
    """ORM 直插七类资源挂到组织（P2-F 前资源 create 尚不吃 X-Org-Id）。"""
    from app.db import SessionLocal
    from app.models import (
        ApiKey,
        DataSource,
        FileAsset,
        Flow,
        FlowSchedule,
        FlowTestCase,
        Form,
        User as UserModel,
    )

    with SessionLocal() as db:
        owner = db.query(UserModel).filter(UserModel.username == "admin").one()
        flow = Flow(
            name="日报流程", dsl={"nodes": [], "edges": []},
            owner_id=owner.id, org_id=org_id,
        )
        ds = DataSource(name="主库", db_type="sqlite", owner_id=owner.id, org_id=org_id)
        form = Form(
            name=f"表单-{org_id}", title="报名表", definition={"fields": []},
            owner_id=owner.id, org_id=org_id,
        )
        ak = ApiKey(
            name="共享Key", key_hash=f"x5-hash-{org_id}", key_prefix="x5",
            owner_id=owner.id, org_id=org_id,
        )
        db.add_all([flow, ds, form, ak])
        db.flush()
        sched = FlowSchedule(
            name="每日跑", flow_id=flow.id, version="v1", cron="0 8 * * *",
            owner_id=owner.id, org_id=org_id,
        )
        case = FlowTestCase(
            flow_id=flow.id, name="冒烟用例", params={},
            owner_id=owner.id, org_id=org_id,
        )
        file = FileAsset(
            filename="数据.xlsx", content=b"binary", size=6,
            owner_id=owner.id, org_id=org_id,
        )
        db.add_all([sched, case, file])
        db.commit()


def test_delete_org_returns_resources_to_personal_space(client, admin_token):
    """删除级联：confirm 错误 400 / 非 owner 403 / 成功后 members+invites 清空、
    七资源 org_id=NULL 归创建者个人空间、每实体一条 update 归还留痕。"""
    org_name = "短命组织"
    org_id = _create_org(client, admin_token, name=org_name)
    cat_token, _ = _add_member(
        client, admin_token, admin_token, org_id, "cat", "viewer"
    )
    # 再挂一条 pending 邀请（级联清空断言用）
    client.post(
        f"/api/orgs/{org_id}/invites", json={"role": "editor"}, headers=_auth(admin_token)
    )

    _seed_org_resources(client, admin_token, org_id)

    # confirm 名称不符 → 400，什么都没发生
    r = client.delete(
        f"/api/orgs/{org_id}", params={"confirm": "错的名字"}, headers=_auth(admin_token)
    )
    assert r.status_code == 400

    # 非 owner（viewer 成员）删除 → 403
    r = client.delete(
        f"/api/orgs/{org_id}", params={"confirm": org_name}, headers=_auth(cat_token)
    )
    assert r.status_code == 403

    # 正确确认 → 204
    r = client.delete(
        f"/api/orgs/{org_id}", params={"confirm": org_name}, headers=_auth(admin_token)
    )
    assert r.status_code == 204

    # 组织消失：owner 与成员视角都 404
    assert client.get(f"/api/orgs/{org_id}", headers=_auth(admin_token)).status_code == 404
    assert client.get(f"/api/orgs/{org_id}", headers=_auth(cat_token)).status_code == 404

    # members / invites 级联清空（API 已 404，直查 DB 验证）
    from app.db import SessionLocal
    from app.models import (
        ApiKey,
        ChangeLog,
        DataSource,
        FileAsset,
        Flow,
        FlowSchedule,
        FlowTestCase,
        Form,
        OrgInvite,
        OrgMember,
    )

    with SessionLocal() as db:
        assert db.query(OrgMember).filter(OrgMember.org_id == org_id).count() == 0
        assert db.query(OrgInvite).filter(OrgInvite.org_id == org_id).count() == 0

        # 七资源全部归还：org_id 一律 NULL（不残留任何悬挂归属）
        models = (Flow, DataSource, Form, ApiKey, FlowSchedule, FlowTestCase, FileAsset)
        for model in models:
            dangling = db.query(model).filter(model.org_id.isnot(None)).all()
            assert dangling == [], f"{model.__name__} 的 org_id 必须全部归还 NULL"

        # 资源本体还在（归还不等于删除）
        assert db.query(Flow).filter(Flow.name == "日报流程").count() == 1
        assert db.query(Form).filter(Form.title == "报名表").count() == 1

    # 归还留痕：每类实体各一条 update（org_id=NULL 个人空间口径）
    with SessionLocal() as db:
        rows = (
            db.query(ChangeLog)
            .filter(ChangeLog.action == "update", ChangeLog.org_id.is_(None))
            .all()
        )
        by_type: dict[str, int] = {}
        for row in rows:
            if "归还" in (row.summary or ""):
                by_type[row.entity_type] = by_type.get(row.entity_type, 0) + 1
        assert by_type == {
            "flow": 1, "datasource": 1, "form": 1, "api_key": 1,
            "schedule": 1, "testcase": 1, "file": 1,
        }, f"七实体各一条归还记录，实际 {by_type}"

    # 删除动作本身留痕（org delete）
    with SessionLocal() as db:
        del_rows = (
            db.query(ChangeLog)
            .filter(ChangeLog.entity_type == "org", ChangeLog.action == "delete")
            .all()
        )
        assert any(org_name in (r.summary or "") for r in del_rows)


def test_delete_org_preserves_its_change_history(client, admin_token):
    """change_log 只增不改不删：组织删后历史行仍在库内可查。"""
    org_id = _create_org(client, admin_token, name="历史组织")
    client.patch(
        f"/api/orgs/{org_id}", json={"name": "历史组织2"}, headers=_auth(admin_token)
    )
    from app.db import SessionLocal
    from app.models import ChangeLog

    with SessionLocal() as db:
        before = db.query(ChangeLog).filter(ChangeLog.org_id == org_id).count()
    assert before >= 2  # create + rename(update)

    client.delete(
        f"/api/orgs/{org_id}", params={"confirm": "历史组织2"},
        headers=_auth(admin_token),
    )

    with SessionLocal() as db:
        after = db.query(ChangeLog).filter(ChangeLog.org_id == org_id).count()
    assert after == before, "删除组织不得清洗其改动记录"
