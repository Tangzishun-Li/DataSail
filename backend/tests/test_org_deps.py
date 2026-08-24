"""orgspace P1-C 鉴权扩展测试：deps.py org_context / org_role / can_access 组织分支。

验收清单（卡面冻结）：
- 带合法 X-Org-Id 头 → 组织上下文端点 200；
- 无头 = 个人空间，存量行为回归不变；
- 伪造头（非成员/不存在组织/垃圾格式）→ 404；
- viewer 写操作 403（can_write 组织分支）；
- 既有 test_api.py 30 个测试全绿（回归证明，另行运行）。

模型说明：orgspace P1-A 的 models/org.py 尚未合入主干，本文件按
00-完整架构设计.md §5 冻结契约自建最小影子表（organizations/org_members，
字段名与 §5 SQL 一一对应），INTEG 合并后由 A 卡真模型接管——deps 层只依赖
「Organization.id / OrgMember.org_id+user_id+role」形状，不依赖建表位置。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, String,
)
from sqlalchemy.orm import Mapped, mapped_column


# ---------- 影子模型（P1-A 契约先行；字段与 00 文档 §5 冻结 SQL 对齐） ----------

def _register_shadow_models():
    """把 organizations/org_members 挂到 app.db.Base + app.models 命名空间。

    deps.py 经「契约先行桥」从 app.models 读 Organization/OrgMember（P1-A 的
    models/org.py 合入后桥自动切换到真模型）。幂等：模块级注册一次。
    """
    import app.models as m
    from app.db import Base

    if "organizations" in Base.metadata.tables:
        return

    class Organization(Base):
        __tablename__ = "organizations"

        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(128), nullable=False)
        slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
        description: Mapped[str] = mapped_column(String(512), default="")
        created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)

    def _now() -> datetime:
        return datetime.now(timezone.utc)

    class OrgMember(Base):
        __tablename__ = "org_members"

        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        org_id: Mapped[int] = mapped_column(
            ForeignKey("organizations.id"), index=True, nullable=False
        )
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
        role: Mapped[str] = mapped_column(String(16), nullable=False)  # owner/admin/editor/viewer
        created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    # 挂到 app.models：deps.py 的 `from ..models import Organization/OrgMember` 走这里
    m.Organization = Organization
    m.OrgMember = OrgMember

    # 资源表补列（P1-A 迁移的测试期等价物）：Flow.org_id，仅本测试进程生效
    if not hasattr(m.Flow, "org_id"):
        m.Flow.org_id = mapped_column(Integer, nullable=True, index=True)  # type: ignore[attr-defined]

    return Organization, OrgMember


_register_shadow_models()


# ---------- 测试端点：直接消费 deps 扩展点（P1-C 单元语义验证） ----------

def _mount_probe_endpoints(app):
    """挂三个探针端点，逐一直测 deps 新函数（不经过六资源路由——那是 P2-D）。"""
    from fastapi import APIRouter, HTTPException

    from app.routers.deps import can_access, can_write, get_current_user, org_context, org_role
    from app.db import get_db
    from app.models import Flow

    router = APIRouter(prefix="/api/_probe")

    @router.get("/ctx")
    def probe_ctx(ctx=Depends(org_context)):
        org, role = ctx
        if org is None:
            return {"scope": "personal", "role": None}
        return {"scope": "org", "org_id": org.id, "role": role}

    @router.get("/role/{org_id}")
    def probe_role(org_id: int, user=Depends(get_current_user), db=Depends(get_db)):
        return {"role": org_role(db, user.id, org_id)}

    @router.get("/flow/{flow_id}/can")
    def probe_can(flow_id: int, mode: str = "read", user=Depends(get_current_user), db=Depends(get_db)):
        flow = db.get(Flow, flow_id)
        if not flow:
            raise HTTPException(status_code=404, detail="流程不存在")
        ok = (
            can_access(user, flow, db) if mode == "read" else can_write(user, flow, db)
        )
        return {"allowed": ok}

    app.include_router(router)


# ---------- fixtures（照抄 test_api.py 客户端模式） ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    _mount_probe_endpoints(app)
    return TestClient(app)


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(client, admin_token: str, username: str, is_admin: bool = False) -> str:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": is_admin},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    return _login(client, username, "pass123456")


def _seed_org(db, owner_id: int, slug: str, members: list[tuple[int, str]]) -> int:
    """直插组织+成员行（角色字面量按轨道文本冻结：owner/admin/editor/viewer）。"""
    from app.models import Organization as O  # 影子类已在 Base 注册
    from app.db import Base

    OrgMember = Base.metadata.tables["org_members"]
    raise NotImplementedError  # placeholder replaced below


# ---------- 场景构造辅助：用 Session 直插组织数据 ----------

def _mk_org(db, owner_user_id: int, slug: str) -> int:
    from sqlalchemy import insert
    from app.db import Base

    orgs = Base.metadata.tables["organizations"]
    members = Base.metadata.tables["org_members"]
    r = db.execute(
        insert(orgs).values(name=f"Org-{slug}", slug=slug, description="", created_by=owner_user_id)
    )
    org_id = r.inserted_primary_key[0]
    db.execute(
        insert(members).values(org_id=org_id, user_id=owner_user_id, role="owner")
    )
    db.commit()
    return org_id


def _add_member(db, org_id: int, user_id: int, role: str) -> None:
    from sqlalchemy import insert
    from app.db import Base

    members = Base.metadata.tables["org_members"]
    db.execute(insert(members).values(org_id=org_id, user_id=user_id, role=role))
    db.commit()


def _db():
    from app.db import SessionLocal

    return SessionLocal()


# ---------- ① 无头 = 个人空间，存量行为回归不变 ----------

def test_no_header_personal_space_regression(client):
    token = _login(client)
    r = client.get("/api/_probe/ctx", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"scope": "personal", "role": None}


def test_empty_header_equals_missing(client):
    token = _login(client)
    r = client.get("/api/_probe/ctx", headers={**_auth(token), "X-Org-Id": ""})
    assert r.status_code == 200
    assert r.json()["scope"] == "personal"


# ---------- ② 带头合法 → (org, role) ----------

def test_valid_header_returns_org_and_role(client):
    token = _login(client)  # id=1 默认管理员
    db = _db()
    org_id = _mk_org(db, owner_user_id=1, slug="acme")
    db.close()

    r = client.get("/api/_probe/ctx", headers={**_auth(token), "X-Org-Id": str(org_id)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"scope": "org", "org_id": org_id, "role": "owner"}


def test_org_role_helper_all_four_roles(client):
    admin_tok = _login(client)  # uid 1
    alice = _make_user(client, admin_tok, "alice")  # uid 2
    bob = _make_user(client, admin_tok, "bob")      # uid 3
    carol = _make_user(client, admin_tok, "carol")  # uid 4
    db = _db()
    org_id = _mk_org(db, owner_user_id=1, slug="roles")
    _add_member(db, org_id, 2, "admin")
    _add_member(db, org_id, 3, "editor")
    _add_member(db, org_id, 4, "viewer")
    db.close()

    for tok, expected in ((admin_tok, "owner"), (alice, "admin"), (bob, "editor"), (carol, "viewer")):
        r = client.get(f"/api/_probe/role/{org_id}", headers=_auth(tok))
        assert r.status_code == 200, r.text
        assert r.json()["role"] == expected


# ---------- ③ 伪头/非成员/不存在 → 404 ----------

def test_forged_header_non_member_404(client):
    _login(client)
    alice = _make_user(client, _login(client), "intruder")  # uid 2，不入组
    db = _db()
    org_id = _mk_org(db, owner_user_id=1, slug="private")
    db.close()

    # alice 带着别人组织的头调接口 → 404（不泄露组织存在性）
    r = client.get("/api/_probe/ctx", headers={**_auth(alice), "X-Org-Id": str(org_id)})
    assert r.status_code == 404
    # 组织根本不存在同样 404
    r2 = client.get("/api/_probe/ctx", headers={**_auth(alice), "X-Org-Id": "99999"})
    assert r2.status_code == 404


def test_garbage_header_404(client):
    token = _login(client)
    for bad in ("abc", "0", "-3", "1.5", " 12"):
        r = client.get("/api/_probe/ctx", headers={**_auth(token), "X-Org-Id": bad})
        assert r.status_code == 404, f"X-Org-Id={bad!r} 应 404，实得 {r.status_code}"


def test_unauthenticated_header_ignored_without_token(client):
    # 未登录带组织头 → 先过鉴权关（401），组织头不能替代登录态
    r = client.get("/api/_probe/ctx", headers={"X-Org-Id": "1"})
    assert r.status_code == 401


# ---------- ④ can_access/can_write 组织分支 + viewer 写 403 ----------

def _make_flow(client, token: str, name: str) -> int:
    dsl = {"nodes": [], "edges": []}
    r = client.post("/api/flows", json={"name": name, "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_org_resource_read_any_member_allowed(client):
    admin_tok = _login(client)
    viewer = _make_user(client, admin_tok, "readonly")
    db = _db()
    org_id = _mk_org(db, owner_user_id=1, slug="readorg")
    _add_member(db, org_id, 2, "viewer")
    db.close()

    flow_id = _make_flow(client, admin_tok, "共享流程")
    db = _db()
    from app.models import Flow

    flow = db.get(Flow, flow_id)
    flow.org_id = org_id
    db.commit()
    db.close()

    # owner 可读、viewer 也可读（成员即可见）
    for tok, label in ((admin_tok, "owner"), (viewer, "viewer")):
        r = client.get(f"/api/_probe/flow/{flow_id}/can?mode=read", headers=_auth(tok))
        assert r.status_code == 200 and r.json()["allowed"] is True, label


def test_viewer_cannot_write_org_resource(client):
    admin_tok = _login(client)
    editor_tok = _make_user(client, admin_tok, "writer")
    viewer_tok = _make_user(client, admin_tok, "looker")
    outsider_tok = _make_user(client, admin_tok, "stranger")
    db = _db()
    org_id = _mk_org(db, owner_user_id=1, slug="writeorg")
    _add_member(db, org_id, 2, "editor")
    _add_member(db, org_id, 3, "viewer")
    db.close()

    flow_id = _make_flow(client, admin_tok, "编辑目标")
    db = _db()
    from app.models import Flow

    flow = db.get(Flow, flow_id)
    flow.org_id = org_id
    db.commit()
    db.close()

    def allowed(tok, mode):
        rr = client.get(f"/api/_probe/flow/{flow_id}/can?mode={mode}", headers=_auth(tok))
        assert rr.status_code == 200
        return rr.json()["allowed"]

    assert allowed(admin_tok, "write") is True       # owner 可写
    assert allowed(editor_tok, "write") is True      # editor 可写
    assert allowed(viewer_tok, "write") is False     # viewer 只读
    assert allowed(viewer_tok, "read") is True       # 但可读
    assert allowed(outsider_tok, "read") is False    # 非成员不可读
    assert allowed(outsider_tok, "write") is False   # 非成员不可写


def test_viewer_write_endpoint_real_403(client):
    """越权断言硬门槛：viewer 走真实写端点必须 403（00 文档 §9）。"""
    admin_tok = _login(client)
    viewer_tok = _make_user(client, admin_tok, "peekonly")
    db = _db()
    org_id = _mk_org(db, owner_user_id=1, slug="gate")
    _add_member(db, org_id, 2, "viewer")
    db.close()

    flow_id = _make_flow(client, admin_tok, "门禁流程")
    db = _db()
    from app.models import Flow

    db.get(Flow, flow_id).org_id = org_id
    db.commit()
    db.close()

    # 探针写端点以 403 收口 can_write 结果——模拟业务路由的标准写法
    from app.main import app as fastapi_app
    from fastapi import APIRouter, HTTPException, Depends
    from app.db import get_db
    from app.models import Flow as F
    from app.routers.deps import can_write, get_current_user

    gate = APIRouter(prefix="/api/_gate")

    @gate.put("/flow/{flow_id}/name")
    def rename(flow_id: int, body: dict, user=Depends(get_current_user), session=Depends(get_db)):
        flow_obj = session.get(F, flow_id)
        if not flow_obj:
            raise HTTPException(status_code=404, detail="流程不存在")
        if not can_write(user, flow_obj, session):
            raise HTTPException(status_code=403, detail="无写权限")
        flow_obj.name = body.get("name", flow_obj.name)
        session.commit()
        return {"ok": True}

    fastapi_app.include_router(gate)

    r_owner = client.put(f"/api/_gate/flow/{flow_id}/name", json={"name": "改名A"}, headers=_auth(admin_tok))
    assert r_owner.status_code == 200
    r_viewer = client.put(f"/api/_gate/flow/{flow_id}/name", json={"name": "改名B"}, headers=_auth(viewer_tok))
    assert r_viewer.status_code == 403


# ---------- ⑤ 个人空间路径零破坏（getattr 容缺回归） ----------

def test_personal_flow_untouched_for_nonmember(client):
    """个人空间资源对非成员（含同组织同事）依旧不可见。"""
    admin_tok = _login(client)
    other = _make_user(client, admin_tok, "colleague")
    flow_id = _make_flow(client, admin_tok, "私人流程")

    # 无 org_id 列赋值——纯个人空间
    r = client.get(f"/api/_probe/flow/{flow_id}/can?mode=read", headers=_auth(other))
    assert r.json()["allowed"] is False
    r2 = client.get(f"/api/_probe/flow/{flow_id}/can?mode=write", headers=_auth(other))
    assert r2.json()["allowed"] is False
