"""orgspace P2-F 写路径验收测试：六资源 create 接 X-Org-Id 落 org_id。

轨道文本验收硬门槛（01 §验收总则）：
- 带 X-Org-Id 创建 → 资源 org_id 落库为该组织（响应形状不变，DB 断言）；
- 不带头创建 → org_id NULL 个人空间存量行为不变；
- viewer 带头建资源 403（角色矩阵写权拒绝）；
- 非成员带头 404、伪造头 404（不泄露存在性）；
- duplicate 副本继承源资源 org_id（组织内复制不逃逸到个人空间）；
- change_log 经 record_change 自动继承资源归属（组织账本不再靠补标）。

本卡合入后 tests/test_org_scope.py 的 _set_org_id 夹具仅为回归保留——
新用例一律走纯 API 路径。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_org_scope.py 同款隔离模式）。"""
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
    r = client.post("/api/orgs", json={"name": "写路径验收组"}, headers=_auth(admin_token))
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


def _orm_field(model_name: str, resource_id: int, field: str = "org_id"):
    """独立会话读库断言用（P2-F 后仅作验证，不再承担打标职责）。"""
    from app.db import SessionLocal
    from app import models

    model = getattr(models, model_name)
    with SessionLocal() as db:
        row = db.get(model, resource_id)
        assert row is not None, f"{model_name}#{resource_id} 不存在"
        return getattr(row, field)


# ── flows ────────────────────────────────────────────────────────────────────


def test_create_flow_with_org_header_lands_org(client, org_world):
    w = org_world
    r = client.post(
        "/api/flows",
        json={"name": "组内流程", "dsl": {"nodes": [], "edges": []}},
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("Flow", r.json()["id"]) == w["org_id"]


def test_create_flow_without_header_stays_personal(client, org_world):
    w = org_world
    r = client.post(
        "/api/flows",
        json={"name": "个人流程", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(w["tokens"]["alice"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("Flow", r.json()["id"]) is None


def test_viewer_create_with_org_header_403(client, org_world):
    """viewer 带头建资源必须 403（00 文档 §9 越权测试硬门槛）。"""
    w = org_world
    r = client.post(
        "/api/flows",
        json={"name": "viewer越权", "dsl": {"nodes": [], "edges": []}},
        headers=_org_headers(w["tokens"]["bob"], w["org_id"]),
    )
    assert r.status_code == 403, r.text


def test_non_member_create_with_org_header_404(client, org_world):
    w = org_world
    r = client.post(
        "/api/flows",
        json={"name": "carol尝试", "dsl": {"nodes": [], "edges": []}},
        headers=_org_headers(w["tokens"]["carol"], w["org_id"]),
    )
    assert r.status_code == 404, r.text


def test_forged_header_create_404(client, admin_token):
    for forged in ("9999", "abc", "0", "-3", "01"):
        r = client.post(
            "/api/flows",
            json={"name": f"伪造头{forged}", "dsl": {"nodes": [], "edges": []}},
            headers={**_auth(admin_token), "X-Org-Id": forged},
        )
        assert r.status_code == 404, f"X-Org-Id={forged} → {r.status_code}"


# ── 其余五资源带头创建落库（datasources/forms/api_keys/schedules/testcases）──


def test_create_datasource_with_org_header(client, org_world):
    w = org_world
    r = client.post(
        "/api/datasources",
        json={"name": "组织数据源", "db_type": "sqlite"},
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("DataSource", r.json()["id"]) == w["org_id"]
    # 不带头对照：个人空间 NULL
    r = client.post(
        "/api/datasources",
        json={"name": "个人数据源", "db_type": "sqlite"},
        headers=_auth(w["tokens"]["alice"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("DataSource", r.json()["id"]) is None


def test_create_form_with_org_header(client, org_world):
    w = org_world
    body = {
        "name": "组织登记表",
        "title": "组织登记表",
        "definition": {"fields": [{"id": "f1", "type": "text", "label": "姓名", "required": True}]},
    }
    r = client.post("/api/forms", json=body, headers=_org_headers(w["tokens"]["alice"], w["org_id"]))
    assert r.status_code == 201, r.text
    assert _orm_field("Form", r.json()["id"]) == w["org_id"]
    # 不带头对照
    body["name"] = "个人登记表"
    r = client.post("/api/forms", json=body, headers=_auth(w["tokens"]["alice"]))
    assert r.status_code == 201, r.text
    assert _orm_field("Form", r.json()["id"]) is None


def test_create_api_key_with_org_header(client, org_world):
    w = org_world
    r = client.post(
        "/api/apikeys",
        json={"name": "组织Key"},
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("ApiKey", r.json()["id"]) == w["org_id"]
    # 不带头对照
    r = client.post("/api/apikeys", json={"name": "个人Key"}, headers=_auth(w["tokens"]["alice"]))
    assert r.status_code == 201, r.text
    assert _orm_field("ApiKey", r.json()["id"]) is None


def _published_flow(client, token: str, name: str, headers: dict | None = None) -> dict:
    """建流程并发布一版（调度前置条件），返回 flow json。

    headers 传组织头时流程落组织归属（复制继承语义的宿主准备）。
    """
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": {"nodes": [], "edges": []}},
        headers=headers or _auth(token),
    )
    assert r.status_code == 201, r.text
    flow = r.json()
    r = client.put(
        f"/api/flows/{flow['id']}",
        json={
            "name": name,
            "dsl": {"nodes": [{"id": "n1", "type": "start"}], "edges": []},
        },
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow['id']}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow


def test_create_schedule_with_org_header(client, org_world):
    w = org_world
    flow = _published_flow(client, w["tokens"]["alice"], "调度宿主流")
    sched_body = {
        "name": "组织定时",
        "flow_id": flow["id"],
        "version": flow.get("current_version") or "v1",
        "cron": "0 9 * * *",
    }
    r = client.post(
        "/api/schedules", json=sched_body,
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("FlowSchedule", r.json()["id"]) == w["org_id"]
    # 不带头对照
    sched_body["name"] = "个人定时"
    r = client.post("/api/schedules", json=sched_body, headers=_auth(w["tokens"]["alice"]))
    assert r.status_code == 201, r.text
    assert _orm_field("FlowSchedule", r.json()["id"]) is None


def test_create_testcase_with_org_header(client, org_world):
    w = org_world
    r = client.post(
        "/api/flows",
        json={"name": "用例宿主", "dsl": {"nodes": [], "edges": []}},
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": "组织用例", "params": {}},
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("FlowTestCase", r.json()["id"]) == w["org_id"]
    # 不带头对照：同流程下个人空间用例 NULL
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": "个人用例", "params": {}},
        headers=_auth(w["tokens"]["alice"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("FlowTestCase", r.json()["id"]) is None


# ── duplicate 副本继承源资源 org_id ──────────────────────────────────────────


def test_duplicate_flow_inherits_org(client, org_world):
    w = org_world
    h = _org_headers(w["tokens"]["alice"], w["org_id"])
    r = client.post(
        "/api/flows",
        json={"name": "复制源", "dsl": {"nodes": [], "edges": []}},
        headers=h,
    )
    src = r.json()
    r = client.post(f"/api/flows/{src['id']}/duplicate", headers=_auth(w["tokens"]["alice"]))
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["id"] != src["id"]
    assert _orm_field("Flow", copy["id"]) == w["org_id"]
    # 个人流程副本保持 NULL
    r = client.post(
        "/api/flows",
        json={"name": "个人复制源", "dsl": {"nodes": [], "edges": []}},
        headers=_auth(w["tokens"]["alice"]),
    )
    r = client.post(f"/api/flows/{r.json()['id']}/duplicate", headers=_auth(w["tokens"]["alice"]))
    assert _orm_field("Flow", r.json()["id"]) is None


def test_duplicate_flow_carries_assets_into_org(client, org_world):
    """include_schedules 副本资产同样继承归属——调度按组织直接过滤，
    NULL 归属的副本调度会对组织成员不可见（列表黑洞）。

    冻结语义：副本继承「源资源」org_id（与请求头无关）。组织流程即使
    不带头复制，副本与携带资产仍落原组织——防止组织资产经复制逃逸到
    个人空间；个人流程复制保持 NULL。
    """
    w = org_world
    h = _org_headers(w["tokens"]["alice"], w["org_id"])
    flow = _published_flow(client, w["tokens"]["alice"], "携带资产源", headers=h)
    # 给组织宿主流程挂一个组织调度 + 一个组织用例
    sched_body = {
        "name": "随行调度",
        "flow_id": flow["id"],
        "version": flow.get("current_version") or "v1",
        "cron": "30 9 * * *",
    }
    r = client.post("/api/schedules", json=sched_body, headers=h)
    assert r.status_code == 201, r.text
    r = client.post(
        f"/api/flows/{flow['id']}/testcases", json={"name": "随行用例", "params": {}}, headers=h
    )
    assert r.status_code == 201, r.text
    # 不带头复制该组织流程并携带配套资产：副本仍继承源组织归属
    r = client.post(
        f"/api/flows/{flow['id']}/duplicate",
        json={"include_testcases": True, "include_schedules": True},
        headers=_auth(w["tokens"]["alice"]),
    )
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    from app.db import SessionLocal
    from app.models import FlowSchedule, FlowTestCase

    with SessionLocal() as db:
        sched = (
            db.query(FlowSchedule)
            .filter(FlowSchedule.flow_id == copy_id)
            .order_by(FlowSchedule.id.desc())
            .first()
        )
        case = (
            db.query(FlowTestCase)
            .filter(FlowTestCase.flow_id == copy_id)
            .order_by(FlowTestCase.id.desc())
            .first()
        )
        assert sched is not None and case is not None
        assert sched.org_id == w["org_id"], "副本调度未随源流程继承组织归属"
        assert case.org_id == w["org_id"], "副本用例未随源流程继承组织归属"


def test_duplicate_datasource_inherits_org(client, org_world):
    w = org_world
    h = _org_headers(w["tokens"]["alice"], w["org_id"])
    r = client.post(
        "/api/datasources", json={"name": "复制源库", "db_type": "sqlite"}, headers=h
    )
    src_id = r.json()["id"]
    r = client.post(f"/api/datasources/{src_id}/duplicate", headers=_auth(w["tokens"]["alice"]))
    assert r.status_code == 201, r.text
    assert _orm_field("DataSource", r.json()["id"]) == w["org_id"]


def test_duplicate_schedule_inherits_org(client, org_world):
    w = org_world
    flow = _published_flow(client, w["tokens"]["alice"], "调度复制宿主")
    sched_body = {
        "name": "复制源定时",
        "flow_id": flow["id"],
        "version": flow.get("current_version") or "v1",
        "cron": "0 8 * * *",
    }
    r = client.post(
        "/api/schedules", json=sched_body,
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    src_id = r.json()["id"]
    r = client.post(f"/api/schedules/{src_id}/duplicate", headers=_auth(w["tokens"]["alice"]))
    assert r.status_code == 201, r.text
    assert _orm_field("FlowSchedule", r.json()["id"]) == w["org_id"]


def test_duplicate_testcase_inherits_org(client, org_world):
    w = org_world
    h = _org_headers(w["tokens"]["alice"], w["org_id"])
    r = client.post(
        "/api/flows",
        json={"name": "用例复制宿主", "dsl": {"nodes": [], "edges": []}},
        headers=h,
    )
    flow_id = r.json()["id"]
    r = client.post(
        f"/api/flows/{flow_id}/testcases", json={"name": "复制源用例", "params": {}}, headers=h
    )
    case_id = r.json()["id"]
    r = client.post(
        f"/api/flows/{flow_id}/testcases/{case_id}/duplicate",
        headers=_auth(w["tokens"]["alice"]),
    )
    assert r.status_code == 201, r.text
    assert _orm_field("FlowTestCase", r.json()["id"]) == w["org_id"]


# ── change_log 自动继承（组织账本纯 API 闭环）───────────────────────────────


def test_change_log_create_row_inherits_org(client, org_world):
    """带头建的流程，其 create 改动记录自动落组织账本（record_change 经实体继承）。"""
    w = org_world
    r = client.post(
        "/api/flows",
        json={"name": "账本流程", "dsl": {"nodes": [], "edges": []}},
        headers=_org_headers(w["tokens"]["alice"], w["org_id"]),
    )
    assert r.status_code == 201, r.text

    from app.db import SessionLocal
    from app.models import ChangeLog

    with SessionLocal() as db:
        row = (
            db.query(ChangeLog)
            .filter(ChangeLog.entity_type == "flow", ChangeLog.entity_id == r.json()["id"])
            .first()
        )
        assert row is not None
        assert row.action == "create"
        assert row.org_id == w["org_id"], "create 改动记录未继承组织归属"
