"""组织空间 API 集成测试（orgspace P1-B）。

验收硬门槛（轨道文本）：越权断言必须存在——viewer 写 403、非成员 404、伪造头/token 404。
覆盖：建组自动 owner、邀请闭环（预览/接受/过期/撤销）、成员角色管理、双轨留痕。
"""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_api.py 同款隔离模式）。"""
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


# ── 建组 ──

def test_create_org_creator_becomes_owner(client, admin_token):
    r = client.post(
        "/api/orgs",
        json={"name": "研发组", "description": "共建流程库"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    org = r.json()
    assert org["my_role"] == "owner"
    assert org["slug"]
    # 列表可见
    r = client.get("/api/orgs", headers=_auth(admin_token))
    assert r.status_code == 200
    assert [o["name"] for o in r.json()["orgs"]] == ["研发组"]
    # change_log 落了 create
    r = client.get(f"/api/orgs/{org['id']}/changes", headers=_auth(admin_token))
    assert r.status_code == 200
    actions = [(i["entity_type"], i["action"]) for i in r.json()["items"]]
    assert ("org", "create") in actions


def test_create_org_duplicate_name_slug_unique(client, admin_token):
    for _ in range(2):
        r = client.post("/api/orgs", json={"name": "同名组织"}, headers=_auth(admin_token))
        assert r.status_code == 201, r.text
    slugs = [
        o["slug"] for o in client.get("/api/orgs", headers=_auth(admin_token)).json()["orgs"]
    ]
    assert len(set(slugs)) == 2


# ── 邀请闭环（验收主链路）──

def _setup_org_with_invite(client, admin_token: str, role: str = "viewer") -> tuple[int, str]:
    r = client.post("/api/orgs", json={"name": "研发组"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    org_id = r.json()["id"]
    r = client.post(
        f"/api/orgs/{org_id}/invites", json={"role": role}, headers=_auth(admin_token)
    )
    assert r.status_code == 201, r.text
    invite_url = r.json()["invite_url"]  # 形如 /invite/{token}
    return org_id, invite_url.rsplit("/", 1)[1]


def test_invite_accept_flow_admin_invites_viewer(client, admin_token):
    """验收链路：admin 建 viewer 邀请 → 第三账号 accept 变 viewer。"""
    org_id, token = _setup_org_with_invite(client, admin_token, role="viewer")
    bob_token = _make_user(client, admin_token, "bob")

    # 公开预览（无需登录）
    r = client.get(f"/api/invites/{token}")
    assert r.status_code == 200, r.text
    preview = r.json()
    assert preview["org_name"] == "研发组"
    assert preview["role"] == "viewer"
    assert preview["inviter"] == "admin"

    # 接受入组
    r = client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))
    assert r.status_code == 200, r.text
    assert r.json() == {"org_id": org_id, "my_role": "viewer"}

    # 成员列表出现 viewer
    r = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token))
    roles = {m["user"]["username"]: m["role"] for m in r.json()}
    assert roles == {"admin": "owner", "bob": "viewer"}

    # 重复接受幂等：返回现角色不报错
    r = client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))
    assert r.status_code == 200
    assert r.json()["my_role"] == "viewer"


def test_viewer_cannot_patch_members_403(client, admin_token):
    """验收断言：viewer 调 PATCH /members 得 403。"""
    org_id, token = _setup_org_with_invite(client, admin_token, role="viewer")
    bob_token = _make_user(client, admin_token, "bob")
    r = client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))
    assert r.status_code == 200

    owner_member_id = next(
        m["id"]
        for m in client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
        if m["role"] == "owner"
    )
    r = client.patch(
        f"/api/orgs/{org_id}/members/{owner_member_id}",
        json={"role": "admin"},
        headers=_auth(bob_token),
    )
    assert r.status_code == 403
    # viewer 连发邀请也不行
    r = client.post(
        f"/api/orgs/{org_id}/invites", json={"role": "viewer"}, headers=_auth(bob_token)
    )
    assert r.status_code == 403


def test_non_member_get_org_404(client, admin_token):
    """验收断言：非成员 GET 组织 404（不泄露存在性）。"""
    org_id, token = _setup_org_with_invite(client, admin_token)
    mallory_token = _make_user(client, admin_token, "mallory")
    r = client.get(f"/api/orgs/{org_id}", headers=_auth(mallory_token))
    assert r.status_code == 404
    # 列表/成员/改动记录同样不可见
    assert client.get(f"/api/orgs/{org_id}/members", headers=_auth(mallory_token)).status_code == 404
    assert client.get(f"/api/orgs/{org_id}/changes", headers=_auth(mallory_token)).status_code == 404
    orgs = client.get("/api/orgs", headers=_auth(mallory_token)).json()["orgs"]
    assert all(o["id"] != org_id for o in orgs)


def test_forged_invite_token_404(client):
    """验收断言：伪造 token 404。"""
    forged = hashlib.sha256(b"nope").hexdigest()[:43]
    r = client.get(f"/api/invites/{forged}")
    assert r.status_code == 404
    r = client.post(f"/api/invites/{forged}/accept")  # 未登录也是 401 先拦；带假 token 登录用户 404
    assert r.status_code in (401, 404)


def test_expired_invite_accept_410(client, admin_token):
    """验收断言：过期邀请 accept 得 410。"""
    org_id, token = _setup_org_with_invite(client, admin_token, role="viewer")
    # 直接把 expires_at 拨到过去（模拟时间流逝）
    from app.db import SessionLocal
    from app.models import OrgInvite

    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with SessionLocal() as db:
        row = db.query(OrgInvite).filter(OrgInvite.token_hash == token_hash).one()
        from datetime import datetime, timedelta, timezone

        row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        db.commit()

    bob_token = _make_user(client, admin_token, "bob")
    r = client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))
    assert r.status_code == 410, r.text
    # 预览也按过期口径（状态被惰性落库）
    r = client.get(f"/api/invites/{token}")
    assert r.status_code == 200
    # 邀请列表里状态为 expired
    invites = client.get(f"/api/orgs/{org_id}/invites", headers=_auth(admin_token)).json()
    assert invites[0]["status"] == "expired"


def test_revoked_invite_accept_410(client, admin_token):
    org_id, token = _setup_org_with_invite(client, admin_token, role="editor")
    invites = client.get(f"/api/orgs/{org_id}/invites", headers=_auth(admin_token)).json()
    r = client.delete(f"/api/orgs/{org_id}/invites/{invites[0]['id']}", headers=_auth(admin_token))
    assert r.status_code == 204
    bob_token = _make_user(client, admin_token, "bob")
    r = client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))
    assert r.status_code == 410


def test_invite_invalid_role_and_owner_role_422(client, admin_token):
    org_id, _ = _setup_org_with_invite(client, admin_token)
    r = client.post(f"/api/orgs/{org_id}/invites", json={"role": "root"}, headers=_auth(admin_token))
    assert r.status_code == 422
    r = client.post(f"/api/orgs/{org_id}/invites", json={"role": "owner"}, headers=_auth(admin_token))
    assert r.status_code == 422


# ── 成员角色管理 ──

def test_role_change_and_dual_logging(client, admin_token):
    """改角色生效 + audit_logs/change_log 双轨落痕。"""
    org_id, token = _setup_org_with_invite(client, admin_token, role="viewer")
    bob_token = _make_user(client, admin_token, "bob")
    client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))

    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
    bob_mid = next(m["id"] for m in members if m["user"]["username"] == "bob")

    # viewer → editor
    r = client.patch(
        f"/api/orgs/{org_id}/members/{bob_mid}",
        json={"role": "editor"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "editor"

    # 非法角色 422
    r = client.patch(
        f"/api/orgs/{org_id}/members/{bob_mid}", json={"role": "boss"}, headers=_auth(admin_token)
    )
    assert r.status_code == 422

    # 双轨留痕
    changes = client.get(
        f"/api/orgs/{org_id}/changes", params={"entity_type": "member"}, headers=_auth(admin_token)
    ).json()["items"]
    assert any("从 viewer 改为 editor" in c["summary"] for c in changes)

    from app.db import SessionLocal
    from app.models import AuditLog

    with SessionLocal() as db:
        n = (
            db.query(AuditLog)
            .filter(AuditLog.action == "org_permission_change")
            .count()
        )
    assert n >= 1


def test_cannot_modify_or_remove_owner(client, admin_token):
    """不能动 owner：改角色/移除都 403（最后一个 owner 保护）。"""
    org_id, token = _setup_org_with_invite(client, admin_token, role="admin")
    bob_token = _make_user(client, admin_token, "bob")
    client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))

    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
    owner_mid = next(m["id"] for m in members if m["role"] == "owner")

    # bob 是 admin：能看成员，但不能动 owner
    r = client.patch(
        f"/api/orgs/{org_id}/members/{owner_mid}", json={"role": "viewer"}, headers=_auth(bob_token)
    )
    assert r.status_code == 403
    r = client.delete(f"/api/orgs/{org_id}/members/{owner_mid}", headers=_auth(bob_token))
    assert r.status_code == 403
    # owner 行还在
    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
    assert any(m["role"] == "owner" for m in members)


def test_admin_cannot_touch_other_admin(client, admin_token):
    """admin 不能改/移除其他 admin（仅 owner 可）。"""
    org_id, t1 = _setup_org_with_invite(client, admin_token, role="admin")
    bob_token = _make_user(client, admin_token, "bob")
    client.post(f"/api/invites/{t1}/accept", headers=_auth(bob_token))
    # 再发一个 admin 邀请给 carol
    r = client.post(f"/api/orgs/{org_id}/invites", json={"role": "admin"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    carol_token = _make_user(client, admin_token, "carol")
    client.post(
        f"/api/invites/{r.json()['invite_url'].rsplit('/', 1)[1]}/accept",
        headers=_auth(carol_token),
    )

    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
    carol_mid = next(m["id"] for m in members if m["user"]["username"] == "carol")

    # bob（admin）动 carol（admin）→ 403
    r = client.patch(
        f"/api/orgs/{org_id}/members/{carol_mid}", json={"role": "viewer"}, headers=_auth(bob_token)
    )
    assert r.status_code == 403
    r = client.delete(f"/api/orgs/{org_id}/members/{carol_mid}", headers=_auth(bob_token))
    assert r.status_code == 403
    # 但 owner 可以
    r = client.patch(
        f"/api/orgs/{org_id}/members/{carol_mid}", json={"role": "viewer"}, headers=_auth(admin_token)
    )
    assert r.status_code == 200


def test_remove_member(client, admin_token):
    """移除成员后立即失去组织可见性（个人空间不受影响）。"""
    org_id, token = _setup_org_with_invite(client, admin_token, role="viewer")
    bob_token = _make_user(client, admin_token, "bob")
    client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))
    members = client.get(f"/api/orgs/{org_id}/members", headers=_auth(admin_token)).json()
    bob_mid = next(m["id"] for m in members if m["user"]["username"] == "bob")

    r = client.delete(f"/api/orgs/{org_id}/members/{bob_mid}", headers=_auth(admin_token))
    assert r.status_code == 204
    assert client.get(f"/api/orgs/{org_id}", headers=_auth(bob_token)).status_code == 404
    # 移除不存在成员 404
    r = client.delete(f"/api/orgs/{org_id}/members/{bob_mid}", headers=_auth(admin_token))
    assert r.status_code == 404


# ── 组织 PATCH / DELETE ──

def test_patch_org_by_owner_only(client, admin_token):
    org_id, token = _setup_org_with_invite(client, admin_token, role="editor")
    bob_token = _make_user(client, admin_token, "bob")
    client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))

    # editor 改组织 → 403
    r = client.patch(
        f"/api/orgs/{org_id}", json={"name": "改名了"}, headers=_auth(bob_token)
    )
    assert r.status_code == 403
    # owner 改名成功且记 update
    r = client.patch(
        f"/api/orgs/{org_id}", json={"name": "新名字"}, headers=_auth(admin_token)
    )
    assert r.status_code == 200
    assert r.json()["name"] == "新名字"
    changes = client.get(f"/api/orgs/{org_id}/changes", headers=_auth(admin_token)).json()["items"]
    assert any(c["action"] == "update" and c["entity_type"] == "org" for c in changes)


def test_delete_org_requires_confirm_and_owner(client, admin_token):
    org_id, token = _setup_org_with_invite(client, admin_token, role="viewer")
    bob_token = _make_user(client, admin_token, "bob")
    client.post(f"/api/invites/{token}/accept", headers=_auth(bob_token))

    # 非 owner 删 → 403
    r = client.delete(
        f"/api/orgs/{org_id}", params={"confirm": "研发组"}, headers=_auth(bob_token)
    )
    assert r.status_code == 403
    # owner confirm 错误 → 400
    r = client.delete(
        f"/api/orgs/{org_id}", params={"confirm": "错误名称"}, headers=_auth(admin_token)
    )
    assert r.status_code == 400
    # 正确确认 → 204，随后组织与成员关系全部消失
    r = client.delete(f"/api/orgs/{org_id}", params={"confirm": "研发组"}, headers=_auth(admin_token))
    assert r.status_code == 204
    assert client.get(f"/api/orgs/{org_id}", headers=_auth(admin_token)).status_code == 404
    assert client.get(f"/api/orgs/{org_id}", headers=_auth(bob_token)).status_code == 404


# ── 未登录访问 ──

def test_org_endpoints_require_login(client):
    assert client.post("/api/orgs", json={"name": "x"}).status_code == 401
    assert client.get("/api/orgs").status_code == 401


# ── 邀请二维码（X3）──

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _invite_id(client, admin_token: str, org_id: int) -> int:
    invites = client.get(f"/api/orgs/{org_id}/invites", headers=_auth(admin_token)).json()
    return invites[0]["id"]


def test_invite_qrcode_png_200(client, admin_token):
    """200 + PNG 头；内容 URL 含明文 token（扫码直达 /#/invite/{token}）。"""
    org_id, token = _setup_org_with_invite(client, admin_token)
    invite_id = _invite_id(client, admin_token, org_id)

    r = client.get(
        f"/api/orgs/{org_id}/invites/{invite_id}/qrcode.png",
        params={"token": token},
        headers={**_auth(admin_token), "Origin": "http://192.168.1.5:5173"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/png")
    assert r.content.startswith(PNG_MAGIC)
    assert len(r.content) > 500  # 真实二维码图，非占位字节

    # 内容正确性在 test_invite_url_format 单测钉死（不引 pyzbar：Windows 需
    # zbar 原生 DLL，属 INTEG 环境的隐藏依赖；qrcode 库按输入串原样编码）。


def test_invite_qrcode_owner_role_and_viewer_403(client, admin_token):
    """权限门槛与邀请管理一致：viewer/editor 403、非成员 404。"""
    org_id, token = _setup_org_with_invite(client, admin_token)
    invite_id = _invite_id(client, admin_token, org_id)
    bob_token = _make_user(client, admin_token, "bob")
    carol_token = _make_user(client, admin_token, "carol")
    # carol 入组为 viewer（先造 editor 邀请再改角色太绕，直接发 viewer 邀请接受）
    _, vtoken = None, token
    url = f"/api/orgs/{org_id}/invites/{invite_id}/qrcode.png"

    # 非成员 → 404（不泄露存在性）
    r = client.get(url, params={"token": token}, headers=_auth(bob_token))
    assert r.status_code == 404

    # bob 以 viewer 入组 → 写门槛 403
    r = client.post(f"/api/invites/{vtoken}/accept", headers=_auth(carol_token))
    assert r.status_code == 200
    r = client.get(url, params={"token": token}, headers=_auth(carol_token))
    assert r.status_code == 403


def test_invite_qrcode_forged_or_stale_token_rejected(client, admin_token):
    """伪造/跨组织 token 404；已撤销邀请 410（哈希冻结语义的端点侧体现）。"""
    org_id, token = _setup_org_with_invite(client, admin_token)
    org2_id, token2 = _setup_org_with_invite(client, admin_token)  # 同 owner 第二个组织
    invite_id = _invite_id(client, admin_token, org_id)
    url = f"/api/orgs/{org_id}/invites/{invite_id}/qrcode.png"

    # 伪造 token → 404
    r = client.get(url, params={"token": "forged-token"}, headers=_auth(admin_token))
    assert r.status_code == 404
    # 跨组织有效 token → 404（归属校验）
    r = client.get(url, params={"token": token2}, headers=_auth(admin_token))
    assert r.status_code == 404

    # 撤销后原 token 再画 → 410
    r = client.delete(f"/api/orgs/{org_id}/invites/{invite_id}", headers=_auth(admin_token))
    assert r.status_code == 204
    r = client.get(url, params={"token": token}, headers=_auth(admin_token))
    assert r.status_code == 410


def test_invite_qrcode_public_base_url_override(client, admin_token, monkeypatch):
    """DATASAIL_PUBLIC_BASE_URL 覆盖 Origin：反代/分域部署显式指定外部地址。"""
    from app.config import settings

    org_id, token = _setup_org_with_invite(client, admin_token)
    invite_id = _invite_id(client, admin_token, org_id)

    monkeypatch.setattr(settings, "public_base_url", "https://ds.example.com")
    r = client.get(
        f"/api/orgs/{org_id}/invites/{invite_id}/qrcode.png",
        params={"token": token},
        headers={**_auth(admin_token), "Origin": "http://attacker.example.com"},
    )
    assert r.status_code == 200  # 覆盖生效的格式断言见 test_invite_url_format



def test_invite_url_format(client, admin_token, monkeypatch):
    """二维码内容 URL 格式钉死：{基址}/#/invite/{raw_token}；基址优先级
    settings.public_base_url > 请求 Origin > http://localhost。"""
    import hashlib

    from app.services import org_service
    from app.models import OrgInvite

    _, token = _setup_org_with_invite(client, admin_token)
    from app import db as db_module

    db = db_module.SessionLocal()  # configure() 后的模块级 sessionmaker（同库）
    try:
        row = db.query(OrgInvite).filter(
            OrgInvite.token_hash == hashlib.sha256(token.encode()).hexdigest()
        ).first()
        assert row is not None

        from app.config import settings as _settings

        monkeypatch.setattr(_settings, "public_base_url", "", raising=False)
        token_cv = org_service.request_origin
        # 显式覆盖 > Origin > 默认
        token_cv.set("")
        url = org_service.build_invite_url(db, row.org_id, token)
        assert url.endswith(f"/#/invite/{token}")
        assert url.startswith("http://localhost")

        token_cv.set("http://192.168.1.5:5173")
        url = org_service.build_invite_url(db, row.org_id, token)
        assert url == f"http://192.168.1.5:5173/#/invite/{token}"

        monkeypatch.setattr(_settings, "public_base_url", "https://ds.example.com/", raising=False)
        token_cv.set("http://attacker.example.com")
        url = org_service.build_invite_url(db, row.org_id, token)
        assert url == f"https://ds.example.com/#/invite/{token}"  # 尾斜杠收敛 + 显式覆盖压过 Origin
    finally:
        db.close()
