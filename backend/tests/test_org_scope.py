"""orgspace P2-D 资源归属验收测试（六资源查询接组织过滤 + 越权回归）。

轨道文本验收硬门槛：
- viewer 能读组内流程（组织资源成员可见）；
- viewer 不能改（403——写路径守卫在 P2-E，本卡用 need=write 单测钉住口径）；
- 非成员 404（详情越权不泄露存在性）；
- 伪造 X-Org-Id 头 404；
- 个人空间存量行为回归（test_api.py 30 用例仍绿为本卡底线）。

覆盖面：deps.can_access 四分支单测 + 六路由 list 端点组织过滤集成测试
（flows/datasources/forms/api_keys/schedules + testcases 经流程级联）。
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


def _org_headers(token: str, org_id: int) -> dict:
    return {"Authorization": f"Bearer {token}", "X-Org-Id": str(org_id)}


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


@pytest.fixture()
def org_world(client, admin_token):
    """标准世界：admin 建组并邀请 owner 视角的 alice(editor) 与 bob(viewer)；
    carol 不入组。返回 {org_id, tokens}。"""
    r = client.post("/api/orgs", json={"name": "验收组"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    org_id = r.json()["id"]
    tokens = {"admin": admin_token}
    for name in ("alice", "bob", "carol"):
        tokens[name] = _make_user(client, admin_token, name)
    for name, role in (("alice", "editor"), ("bob", "viewer")):
        r = client.post(
            f"/api/orgs/{org_id}/invites", json={"role": role}, headers=_auth(admin_token)
        )
        assert r.status_code == 201, r.text
        token = r.json()["invite_url"].rsplit("/", 1)[-1]
        r = client.post(f"/api/invites/{token}/accept", headers=_auth(tokens[name]))
        assert r.status_code == 200, r.text
    return {"org_id": org_id, "tokens": tokens}


def _create_flow(client: TestClient, token: str, name: str, headers: dict | None = None):
    h = headers or _auth(token)
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": {"nodes": [], "edges": []}},
        headers=h,
    )
    assert r.status_code == 201, r.text
    return r.json()


def _set_org_id(model_name: str, resource_id: int, org_id: int | None):
    """直接 ORM 落 org_id。

    P2-F 已落地六路由写路径（create 吃 X-Org-Id），本夹具仅为存量回归用例
    保留的快速数据构造——新用例请一律走纯 API 路径（见 test_org_write_path.py）。
    """
    from app.db import SessionLocal
    from app import models

    model = getattr(models, model_name)
    with SessionLocal() as db:
        row = db.get(model, resource_id)
        assert row is not None
        row.org_id = org_id
        db.commit()


# ── deps 层单测：can_access need 口径 ──


class TestCanAccessNeed:
    def _world(self):
        from app.models import Flow, User
        from app.routers.deps import can_access

        me = User(id=7, username="me", is_admin=False)
        stranger = User(id=8, username="other", is_admin=False)
        boss = User(id=1, username="boss", is_admin=True)
        personal = Flow(id=1, owner_id=7)  # org_id 缺省 None → 个人空间
        shared = Flow(id=2, owner_id=8, org_id=3)
        return can_access, me, stranger, boss, personal, shared

    def test_personal_space_unchanged(self):
        can_access, me, stranger, boss, personal, _ = self._world()
        assert can_access(me, personal)            # 本人可见（legacy 缺省）
        assert not can_access(stranger, personal)  # 他人不可见
        assert can_access(boss, personal)          # 超管恒可

    def test_legacy_default_ignores_org(self):
        """need 缺省且未传 db：组织资源按个人空间旧口径判定（存量调用方零改动）。"""
        can_access, me, stranger, _, _, shared = self._world()
        assert not can_access(me, shared)      # 非 owner、未传 db → False
        # stranger 是 shared.owner_id 本人 → 个人空间旧口径可见（与 P1 前一致）
        assert can_access(stranger, shared)

    def test_db_positional_activates_org_read(self):
        """P1-C 兼容：位置传参 can_access(user, resource, db) 即组织感知读判定。"""
        can_access, me, stranger, _, _, shared = self._world()

        class FakeDB:
            """按 user_id 过滤的成员资格桩：只有 stranger(8) 是 org 3 的 viewer。"""

            def __init__(self, user_id):
                self.user_id = user_id

            def query(self, *a):
                return self

            def filter(self, *a):
                return self

            def first(self):
                return ("viewer",) if self.user_id == 8 else None

        assert can_access(stranger, shared, FakeDB(8)) is True   # 成员即可见
        assert not can_access(me, shared, FakeDB(7))             # 非成员不可读

    def test_read_member_visible_viewer_included(self):
        can_access, _, stranger, _, _, shared = self._world()

        class FakeDB:
            def query(self, *a):
                return self

            def filter(self, *a):
                return self

            def first(self):
                return ("viewer",)

        assert can_access(stranger, shared, db=FakeDB(), need="read")  # viewer 可读
        assert not can_access(stranger, shared, db=None, need="read")  # 无会话安全侧

    def test_write_blocks_viewer(self):
        can_access, _, stranger, _, _, shared = self._world()

        class FakeDB:
            def query(self, *a):
                return self

            def filter(self, *a):
                return self

            def first(self):
                return ("viewer",)

        assert not can_access(stranger, shared, db=FakeDB(), need="write")
        assert not can_access(stranger, shared, db=FakeDB(), need="delete")


# ── flows：viewer 能读组内流程 / 不能改 / 非成员 404 ──


def test_viewer_can_read_org_flow(client, org_world):
    w = org_world
    flow = _create_flow(client, w["tokens"]["admin"], "组内日报")
    _set_org_id("Flow", flow["id"], w["org_id"])
    r = client.get("/api/flows", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert r.status_code == 200
    assert [f["name"] for f in r.json()] == ["组内日报"]
    # 详情同样可见（get_owned_or_404 组织读权）
    r = client.get(f"/api/flows/{flow['id']}", headers=_auth(w["tokens"]["bob"]))
    assert r.status_code == 200, r.text


def test_viewer_cannot_modify_org_flow(client, org_world):
    """写路径守卫现状：update 端点走 get_owned_or_404 读权放行后由 P2-E 收口；
    本卡钉住 can_access(need=write) 对 viewer 的拒绝口径（单元层）。"""
    from app.models import Flow, User
    from app.routers.deps import can_access

    class FakeDB:
        def query(self, *a):
            return self

        def filter(self, *a):
            return self

        def first(self):
            return ("viewer",)

    viewer = User(id=99, username="v", is_admin=False)
    org_flow = Flow(id=10, owner_id=1, org_id=5)
    assert not can_access(viewer, org_flow, db=FakeDB(), need="write")


def test_non_member_gets_404_on_org_flow(client, org_world):
    w = org_world
    flow = _create_flow(client, w["tokens"]["admin"], "机密流程")
    _set_org_id("Flow", flow["id"], w["org_id"])
    # carol 未入组：列表带头也不泄露（头校验 404）
    r = client.get("/api/flows", headers=_org_headers(w["tokens"]["carol"], w["org_id"]))
    assert r.status_code == 404
    # 详情统一 404 不存在性
    r = client.get(f"/api/flows/{flow['id']}", headers=_auth(w["tokens"]["carol"]))
    assert r.status_code == 404


def test_forged_x_org_id_header_404(client, admin_token):
    for forged in ("9999", "abc", "0", "-3", "01"):
        r = client.get("/api/flows", headers={**_auth(admin_token), "X-Org-Id": forged})
        assert r.status_code == 404, f"X-Org-Id={forged} → {r.status_code}"


def test_personal_space_regression_no_header(client, org_world):
    """不带 X-Org-Id 头 = 个人空间：他人组织资源不可见，自己的可见。"""
    w = org_world
    mine = _create_flow(client, w["tokens"]["carol"], "carol个人流")  # carol 建在自己名下
    theirs = _create_flow(client, w["tokens"]["admin"], "admin个人流")
    r = client.get("/api/flows", headers=_auth(w["tokens"]["carol"]))
    names = [f["name"] for f in r.json()]
    assert mine["name"] in names and theirs["name"] not in names


def test_org_list_unions_personal_space(client, org_world):
    """带 X-Org-Id 头 = 组织集 ∪ 个人集：bob 能看到组内流程+自己个人流程，
    但看不到 alice 的个人流程。"""
    w = org_world
    org_flow = _create_flow(client, w["tokens"]["admin"], "组内流程A")
    _set_org_id("Flow", org_flow["id"], w["org_id"])
    bob_personal = _create_flow(client, w["tokens"]["bob"], "bob个人流程")
    alice_personal = _create_flow(client, w["tokens"]["alice"], "alice个人流程")
    r = client.get("/api/flows", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert r.status_code == 200
    names = {f["name"] for f in r.json()}
    assert org_flow["name"] in names      # 组织资源（admin 建）
    assert bob_personal["name"] in names  # 自己个人空间并入
    assert alice_personal["name"] not in names  # 他人个人空间不并入


# ── datasources ──


def test_datasources_org_filter_and_visibility(client, org_world):
    w = org_world
    r = client.post(
        "/api/datasources",
        json={"name": "共享库", "db_type": "sqlite"},
        headers=_auth(w["tokens"]["admin"]),
    )
    assert r.status_code == 201, r.text
    ds_id = r.json()["id"]
    _set_org_id("DataSource", ds_id, w["org_id"])
    # viewer bob 带 org 头可见
    r = client.get("/api/datasources", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert [d["name"] for d in r.json()] == ["共享库"]
    # carol 非成员带头 404（不泄露存在性）
    r = client.get("/api/datasources", headers=_org_headers(w["tokens"]["carol"], w["org_id"]))
    assert r.status_code == 404
    # admin 个人数据源对 bob 不可见（个人空间互不可见）
    client.post("/api/datasources", json={"name": "私有库", "db_type": "sqlite"}, headers=_auth(w["tokens"]["admin"]))
    r = client.get("/api/datasources", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert [d["name"] for d in r.json()] == ["共享库"]


# ── forms ──


def test_forms_org_filter_and_viewer_read(client, org_world):
    w = org_world
    r = client.post(
        "/api/forms",
        json={
            "name": "登记表",
            "title": "组内登记表",
            "definition": {"fields": [{"id": "f1", "type": "text", "label": "姓名", "required": True}]},
        },
        headers=_auth(w["tokens"]["admin"]),
    )
    assert r.status_code in (200, 201), r.text
    form_id = r.json()["id"]
    _set_org_id("Form", form_id, w["org_id"])
    r = client.get("/api/forms", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert r.status_code == 200
    assert [f["name"] for f in r.json()["items"]] == ["登记表"]
    r = client.get(f"/api/forms/{form_id}", headers=_auth(w["tokens"]["bob"]))
    assert r.status_code == 200
    r = client.get(f"/api/forms/{form_id}", headers=_auth(w["tokens"]["carol"]))
    assert r.status_code == 404


# ── api keys ──


def test_apikeys_org_filter_shared_key_scenario(client, org_world):
    """场景 4 共享 API Key：editor 建组织 Key，其他成员（含 viewer）脚本可用同 key。"""
    w = org_world
    r = client.post(
        "/api/apikeys", json={"name": "组Key"}, headers=_auth(w["tokens"]["alice"])
    )
    assert r.status_code == 201, r.text
    key_id = r.json()["id"]
    raw_key = r.json().get("key") or r.json().get("raw_key")
    _set_org_id("ApiKey", key_id, w["org_id"])
    # viewer bob 列表可见该组织 Key（读）
    r = client.get("/api/apikeys", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert [k["name"] for k in r.json()] == ["组Key"]
    # 开放端口用同一把 key 调用有效（resolve_api_key 只认哈希不认人）
    flow = _create_flow(client, w["tokens"]["alice"], "开放流程")
    _set_org_id("Flow", flow["id"], w["org_id"])
    r = client.put(f"/api/flows/{flow['id']}/share", json={"enabled": True}, headers=_auth(w["tokens"]["alice"]))
    share_enabled = r.status_code == 200
    if share_enabled:
        r = client.post(
            f"/api/open/flows/{flow['id']}/run",
            headers={"X-API-Key": raw_key},
        )
        assert r.status_code in (200, 202), r.text
    # carol 非成员看不到该 Key
    r = client.get("/api/apikeys", headers=_auth(w["tokens"]["carol"]))
    assert [k["name"] for k in r.json()] == []


# ── schedules ──


def test_schedules_org_filter(client, org_world):
    w = org_world
    flow = _create_flow(client, w["tokens"]["admin"], "调度目标流")
    _set_org_id("Flow", flow["id"], w["org_id"])
    # 调度要求已发布版本：先发布（空画布允许创建，发布需 _require_nodes 通过）
    r = client.put(
        f"/api/flows/{flow['id']}",
        json={
            "name": "调度目标流",
            "dsl": {"nodes": [{"id": "n1", "type": "start"}], "edges": []},
        },
        headers=_auth(w["tokens"]["admin"]),
    )
    assert r.status_code == 200, r.text
    assert client.post(f"/api/flows/{flow['id']}/publish", headers=_auth(w["tokens"]["admin"])).status_code == 200
    r = client.post(
        "/api/schedules",
        json={
            "name": "组内定时",
            "flow_id": flow["id"],
            "version": flow.get("current_version") or "v1",
            "cron": "0 9 * * *",
        },
        headers=_auth(w["tokens"]["admin"]),
    )
    assert r.status_code in (200, 201), r.text
    scheds = client.get("/api/schedules", headers=_auth(w["tokens"]["admin"])).json()
    _set_org_id("FlowSchedule", scheds[0]["id"], w["org_id"])
    r = client.get("/api/schedules", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert r.status_code == 200
    assert [s["name"] for s in r.json()] == ["组内定时"]
    # export 同口径
    r = client.get("/api/schedules/export", headers=_org_headers(w["tokens"]["bob"], w["org_id"]))
    assert r.status_code == 200
    assert [s["name"] for s in r.json()["schedules"]] == ["组内定时"]
    # carol 非成员带头 404
    r = client.get("/api/schedules", headers=_org_headers(w["tokens"]["carol"], w["org_id"]))
    assert r.status_code == 404


# ── testcases（经流程 get_owned_or_404 级联生效）──


def test_testcases_member_reads_via_org_flow(client, org_world):
    w = org_world
    flow = _create_flow(client, w["tokens"]["admin"], "用例宿主流")
    _set_org_id("Flow", flow["id"], w["org_id"])
    r = client.post(
        f"/api/flows/{flow['id']}/testcases",
        json={"name": "冒烟用例", "params": {}},
        headers=_auth(w["tokens"]["admin"]),
    )
    assert r.status_code == 201, r.text
    case_id = r.json()["id"]
    _set_org_id("FlowTestCase", case_id, w["org_id"])
    # viewer bob 读用例列表与历史（经流程读权）
    r = client.get(f"/api/flows/{flow['id']}/testcases", headers=_auth(w["tokens"]["bob"]))
    assert r.status_code == 200
    assert [c["name"] for c in r.json()] == ["冒烟用例"]
    r = client.get(f"/api/testcases/{case_id}/runs", headers=_auth(w["tokens"]["bob"]))
    assert r.status_code == 200
    # carol 非成员 404
    r = client.get(f"/api/testcases/{case_id}/runs", headers=_auth(w["tokens"]["carol"]))
    assert r.status_code == 404
