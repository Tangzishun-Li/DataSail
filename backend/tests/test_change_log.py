"""改动记录集成测试（orgspace P2-E）。

验收硬门槛（卡面）：建/改/删流程后 changes 端点能查出对应记录含 summary/diff；
个人动作 org_id=NULL 也记录（全量化）；六路由挂钩不改变原响应形状；
pytest 全绿。契约依据 00 文档 §5/§6 与 01-轨道文本 action 字面量冻结。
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


_MIN_DSL = {"nodes": [], "edges": []}
# 单开始节点：可发布（发布要求至少一个节点），无外部依赖
_START_DSL = {
    "nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}],
    "edges": [],
}


def _create_flow(client, token: str, name: str = "日报", dsl: dict | None = None) -> dict:
    r = client.post(
        "/api/flows",
        json={"name": name, "dsl": dsl if dsl is not None else _MIN_DSL},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _set_resource_org(table: str, resource_id: int, org_id: int | None) -> None:
    """直接把资源划入组织（模拟 P2-D 归属接线后的状态；本卡只验证挂钩归属判定）。"""
    import sqlalchemy as sa

    from app.db import SessionLocal

    db = SessionLocal()
    try:
        db.execute(
            sa.text(f"UPDATE {table} SET org_id = :o WHERE id = :i"),
            {"o": org_id, "i": resource_id},
        )
        db.commit()
    finally:
        db.close()


def _org_changes(client, token: str, org_id: int | None = None, **params) -> list[dict]:
    """changes 端点便捷调用；org_id=None 时用 /api/orgs 建组路径不可行——
    个人动作无组织端点，这里只查组织端点，个人断言直接查库（见 _all_changes）。"""
    if org_id is None:
        raise ValueError("org_id required")
    r = client.get(f"/api/orgs/{org_id}/changes", headers=_auth(token), params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _all_changes_from_db() -> list[dict]:
    """直查 change_log 全表（个人动作 org_id=NULL 无组织端点可查，验收走库）。"""
    from app.db import SessionLocal
    from app.models import ChangeLog

    db = SessionLocal()
    try:
        rows = db.query(ChangeLog).order_by(ChangeLog.id).all()
        return [
            {
                "id": x.id,
                "org_id": x.org_id,
                "actor_id": x.actor_id,
                "entity_type": x.entity_type,
                "entity_id": x.entity_id,
                "action": x.action,
                "summary": x.summary,
                "diff": x.diff,
            }
            for x in rows
        ]
    finally:
        db.close()


# ── diff 辅助函数单测 ──


def test_diff_dicts_basic():
    from app.services.change_log import diff_dicts

    assert diff_dicts({"a": 1, "b": "x"}, {"a": 1, "b": "y"}) == {"b": ["x", "y"]}
    assert diff_dicts(None, {"a": 1}) == {"a": [None, 1]}
    assert diff_dicts({"a": 1}, None) == {"a": [1, None]}
    # 无变化 → 空 dict
    assert diff_dicts({"a": 1}, {"a": 1}) == {}
    # 新增键
    assert diff_dicts({"a": 1}, {"a": 1, "c": True}) == {"c": [None, True]}


def test_record_change_summary_truncated():
    from app.services.change_log import record_change
    from app.db import SessionLocal
    from app.models import ChangeLog

    class _FakeUser:
        id = 1
        username = "u"
        nickname = None

    db = SessionLocal()
    try:
        long = record_change(
            db, actor=None, entity=None, action="update", entity_type="flow",
            entity_id=9, summary="长" * 400,
        )
        assert len(long.summary) == 256
        db.rollback()
    finally:
        db.close()


# ── 验收主链路：建/改/删 流程 → changes 端点可查 ──


def test_flow_create_update_delete_visible_in_changes_endpoint(client, admin_token):
    """卡面验收：建/改/删流程后 changes 端点能查出对应记录含 summary/diff。"""
    org_r = client.post("/api/orgs", json={"name": "研发组"}, headers=_auth(admin_token))
    org_id = org_r.json()["id"]

    # 建（个人空间动作；随后把流程划入组织，模拟归属已接线的状态）
    flow = _create_flow(client, admin_token, name="日报")
    fid = flow["id"]
    _set_resource_org("flows", fid, org_id)

    # 改：改名 + 改描述（产生字段级 diff）
    r = client.put(
        f"/api/flows/{fid}",
        json={"name": "周报", "description": "每周汇总", "dsl": _MIN_DSL},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    # 删（软删除进回收站）
    r = client.delete(f"/api/flows/{fid}", headers=_auth(admin_token))
    assert r.status_code == 204, r.text

    # changes 端点（组织成员视角）能查出归属后的记录：改/删两条
    items = _org_changes(client, admin_token, org_id, entity_type="flow")
    by_action = {i["action"]: i for i in items}
    # 划入组织前的 create 属个人空间动作（P2-D 接线后新建即落组织）——
    # 组织时间线只含归属之后的动作，这是正确的隔离语义
    assert set(by_action) == {"update", "delete"}

    update_row = by_action["update"]
    assert update_row["entity_type"] == "flow"
    assert update_row["entity_id"] == fid
    assert update_row["diff"], "update 必须携带字段级 diff"
    assert update_row["diff"]["name"] == ["日报", "周报"]
    assert update_row["diff"]["description"][1] == "每周汇总"
    assert "周报" in update_row["summary"]
    assert update_row["actor_username"] == "admin"

    delete_row = by_action["delete"]
    assert delete_row["diff"] is None
    assert "回收站" in delete_row["summary"] or "删除" in delete_row["summary"]

    # 建档时的 create 记录存在且 org_id=NULL（个人空间动作全量化）
    db_rows = [
        r for r in _all_changes_from_db()
        if r["entity_type"] == "flow" and r["entity_id"] == fid
    ]
    assert [r["action"] for r in db_rows] == ["create", "update", "delete"]
    assert db_rows[0]["org_id"] is None
    assert "日报" in db_rows[0]["summary"]


def test_personal_actions_recorded_with_null_org(client, admin_token):
    """验收断言：个人动作 org_id=NULL 也记录（改动记录全量化）。"""
    _create_flow(client, admin_token, name="个人流程")
    rows = [
        r for r in _all_changes_from_db()
        if r["entity_type"] == "flow" and r["action"] == "create"
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row["org_id"] is None
    assert row["actor_id"] == 1  # admin
    assert "个人流程" in row["summary"]


def test_org_scoped_action_lands_in_org_changes(client, admin_token):
    """组织归属的流程，其改动记录落该组织名下（org_id 取 resource.org_id）。"""
    org_r = client.post("/api/orgs", json={"name": "组织A"}, headers=_auth(admin_token))
    org_id = org_r.json()["id"]
    flow = _create_flow(client, admin_token, name="组织内流程")
    # 归属接线属 P2-D：这里直接划入组织再触发一次动作，验证挂钩的归属判定
    _set_resource_org("flows", flow["id"], org_id)
    r = client.put(
        f"/api/flows/{flow['id']}",
        json={"name": "改名后", "dsl": _MIN_DSL},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    items = _org_changes(client, admin_token, org_id, entity_type="flow")
    updates = [i for i in items if i["action"] == "update"]
    assert len(updates) == 1
    assert "改名后" in updates[0]["summary"]
    # 个人空间建的另一条流程不出现在该组织时间线（org 隔离）
    _create_flow(client, admin_token, name="个人另一条")
    still = [i for i in _org_changes(client, admin_token, org_id, entity_type="flow") if i["action"] == "update"]
    assert len(still) == 1


def test_changes_endpoint_filters_and_limit(client, admin_token):
    """?entity_type= / ?actor_id= / ?limit= 过滤语义（§6 契约）。"""
    org_r = client.post("/api/orgs", json={"name": "过滤组"}, headers=_auth(admin_token))
    org_id = org_r.json()["id"]
    bob = _make_user(client, admin_token, "bob_filter")
    # bob 入组（viewer），产生 member permission_change 记录
    inv = client.post(f"/api/orgs/{org_id}/invites", json={"role": "editor"}, headers=_auth(admin_token))
    token = inv.json()["invite_url"].rsplit("/", 1)[1]
    r = client.post(f"/api/invites/{token}/accept", headers=_auth(bob))
    assert r.status_code == 200, r.text

    # 组织内建两个流程（先划入组织再改一次，产生 org 名下的 create 记录）
    for n in ("甲", "乙"):
        f = _create_flow(client, admin_token, name=n)
        _set_resource_org("flows", f["id"], org_id)
        client.put(
            f"/api/flows/{f['id']}",
            json={"name": n, "dsl": _MIN_DSL},
            headers=_auth(admin_token),
        )

    items = _org_changes(client, admin_token, org_id)
    assert all(i["entity_type"] != "datasource" for i in items)

    only_flows = _org_changes(client, admin_token, org_id, entity_type="flow")
    assert {i["action"] for i in only_flows} == {"update"}

    only_member = _org_changes(client, admin_token, org_id, entity_type="member")
    assert len(only_member) == 1
    assert only_member[0]["action"] == "permission_change"

    bob_id_rows = _org_changes(client, admin_token, org_id, actor_id=int(bob and _uid(client, bob)))
    assert len(bob_id_rows) == 1
    assert bob_id_rows[0]["actor_username"] == "bob_filter"

    limited = _org_changes(client, admin_token, org_id, limit=1)
    assert len(limited) == 1


def _uid(client: TestClient, token: str) -> int:
    """当前 token 的用户 id（GET /api/auth/me，auth 路由挂 /api/auth 前缀）。"""
    r = client.get("/api/auth/me", headers=_auth(token))
    assert r.status_code == 200, r.text
    return int(r.json()["id"])


def test_datasource_crud_hooked(client, admin_token):
    """数据源 建/改/删 挂钩（六路由之 datasources）。"""
    org_r = client.post("/api/orgs", json={"name": "数源组"}, headers=_auth(admin_token))
    org_id = org_r.json()["id"]
    headers = {**_auth(admin_token), "X-Org-Id": str(org_id)}

    r = client.post(
        "/api/datasources",
        json={"name": "订单库", "db_type": "sqlite", "database": ":memory:"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    ds = r.json()
    _set_resource_org("datasources", ds["id"], org_id)

    r = client.patch(f"/api/datasources/{ds['id']}", json={"host": "10.0.0.8"}, headers=headers)
    assert r.status_code == 200, r.text

    r = client.delete(f"/api/datasources/{ds['id']}", headers=headers)
    assert r.status_code == 204, r.text

    items = _org_changes(client, admin_token, org_id, entity_type="datasource")
    by_action = {i["action"]: i for i in items}
    # 划入组织前 create 属个人动作；归属后的 update/delete 落组织时间线
    assert set(by_action) == {"update", "delete"}
    assert by_action["update"]["diff"]["host"] == ["", "10.0.0.8"]


def test_api_key_create_update_delete_hooked(client, admin_token):
    """API Key 建/改/删 挂钩（六路由之 api_keys）；Key 明文绝不入 summary/diff。"""
    flow = _create_flow(client, admin_token)
    r = client.post("/api/apikeys", json={"name": "脚本Key"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    key_body = r.json()

    r = client.patch(
        f"/api/apikeys/{key_body['id']}", json={"rate_limit_per_minute": 30},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    r = client.delete(f"/api/apikeys/{key_body['id']}", headers=_auth(admin_token))
    assert r.status_code == 204, r.text

    rows = [x for x in _all_changes_from_db() if x["entity_type"] == "api_key"]
    actions = [x["action"] for x in rows]
    assert actions.count("create") == 1 and actions.count("update") == 1 and actions.count("delete") == 1
    upd = next(x for x in rows if x["action"] == "update")
    assert upd["diff"]["rate_limit_per_minute"] == [60, 30]
    blob = repr(rows)
    assert key_body.get("key", "") not in blob, "Key 明文不得落入任何记录字段"


def test_schedule_create_delete_hooked(client, admin_token):
    """定时任务 建/删 挂钩（六路由之 schedules）。"""
    flow = _create_flow(client, admin_token, dsl=_START_DSL)
    r = client.post(f"/api/flows/{flow['id']}/publish", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    r = client.post(
        "/api/schedules",
        json={"name": "每日跑", "flow_id": flow["id"], "version": "v1", "cron": "0 7 * * *"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    sched = r.json()
    r = client.delete(f"/api/schedules/{sched['id']}", headers=_auth(admin_token))
    assert r.status_code == 204, r.text
    rows = [x for x in _all_changes_from_db() if x["entity_type"] == "schedule"]
    assert [x["action"] for x in rows] == ["create", "delete"]
    assert "每日跑" in rows[0]["summary"]


def test_testcase_create_update_delete_hooked(client, admin_token):
    """用例 建/改/删 挂钩（六路由之 testcases）。"""
    flow = _create_flow(client, admin_token)
    r = client.post(
        f"/api/flows/{flow['id']}/testcases",
        json={"name": "冒烟用例", "params": {}},
        headers=_auth(admin_token),
    )
    assert r.status_code == 201, r.text
    case = r.json()

    r = client.patch(
        f"/api/testcases/{case['id']}", json={"name": "回归用例"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    r = client.delete(f"/api/testcases/{case['id']}", headers=_auth(admin_token))
    assert r.status_code == 204, r.text

    rows = [x for x in _all_changes_from_db() if x["entity_type"] == "testcase"]
    assert [x["action"] for x in rows] == ["create", "update", "delete"]
    assert "冒烟用例" in rows[0]["summary"] and "回归用例" in rows[1]["summary"]


def test_form_create_update_delete_hooked(client, admin_token):
    """表单 建/改/删 挂钩（六路由之 forms）。"""
    org_r = client.post("/api/orgs", json={"name": "表单组"}, headers=_auth(admin_token))
    org_id = org_r.json()["id"]
    headers = {**_auth(admin_token), "X-Org-Id": str(org_id)}

    definition = {"fields": [{"id": "f1", "type": "text", "label": "姓名", "config": {}}]}
    r = client.post(
        "/api/forms",
        json={
            "name": "满意度调查",
            "title": "满意度调查",
            "definition": {
                "fields": definition["fields"],
            },
            "settings": {},
            "theme": "default",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    form = r.json()
    _set_resource_org("forms", form["id"], org_id)

    r = client.put(
        f"/api/forms/{form['id']}",
        json={"title": "客户满意度调查"},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    r = client.delete(f"/api/forms/{form['id']}", headers=headers)
    assert r.status_code == 204, r.text

    items = _org_changes(client, admin_token, org_id, entity_type="form")
    by_action = {i["action"]: i for i in items}
    # 划入组织前 create 属个人动作；归属后的 update/delete 落组织时间线
    assert set(by_action) == {"update", "delete"}
    upd = by_action["update"]
    assert upd["diff"]["title"] == ["满意度调查", "客户满意度调查"]


def test_share_run_anonymous_actor_sentinel(client, admin_token):
    """分享链接匿名运行 → actor_id=0 哨兵、摘要「有人」、不改原响应形状。"""
    flow = _create_flow(client, admin_token, dsl=_START_DSL)
    client.post(f"/api/flows/{flow['id']}/publish", headers=_auth(admin_token))
    r = client.post(f"/api/flows/{flow['id']}/share", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    share_token = r.json()["token"]
    # 分享链接匿名运行（无登录头）——start 节点流程零数据源依赖，成功路径
    r = client.post(f"/share/{share_token}/run", json={"params": {}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("error") is None  # 原响应形状不变

    runs = [x for x in _all_changes_from_db() if x["action"] == "run"]
    share_runs = [x for x in runs if "分享" in (x["summary"] or "")]
    assert len(share_runs) == 1
    assert share_runs[0]["actor_id"] == 0
    assert share_runs[0]["summary"].startswith("有人")


def test_debug_run_records_run_action(client, admin_token):
    """试运行也是 run 动作（status=error 同记，不改变原响应形状）。"""
    flow = _create_flow(client, admin_token, name="调试流")
    dsl = {
        "nodes": [{
            "id": "n1", "type": "start", "label": "开始",
            "config": {"params": [{"name": "p1", "type": "text"}]},
        }],
        "edges": [],
    }
    r = client.put(
        f"/api/flows/{flow['id']}",
        json={"name": "调试流", "dsl": dsl},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/flows/{flow['id']}/debug-run",
        json={"params": {}},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    assert r.json().get("run_id"), "原响应形状不变"

    runs = [
        x for x in _all_changes_from_db()
        if x["action"] == "run" and x["entity_id"] == flow["id"]
    ]
    assert len(runs) == 1
    assert "试运行" in runs[0]["summary"]


def test_non_member_cannot_read_changes_404(client, admin_token):
    """越权硬门槛：非成员调他人组织的 changes 端点统一 404。"""
    org_r = client.post("/api/orgs", json={"name": "私有组"}, headers=_auth(admin_token))
    org_id = org_r.json()["id"]
    outsider = _make_user(client, admin_token, "outsider")
    r = client.get(f"/api/orgs/{org_id}/changes", headers=_auth(outsider))
    assert r.status_code == 404


def test_hooks_do_not_break_response_shapes(client, admin_token):
    """挂钩红线：create/update/delete 返回体形状与状态码不变（抽查三域）。"""
    flow = _create_flow(client, admin_token)
    assert {"id", "name", "owner_id"} <= set(flow)

    r = client.patch(f"/api/flows/{flow['id']}", json={"archived": True}, headers=_auth(admin_token))
    assert r.status_code == 200 and r.json()["archived"] is True

    ds = client.post(
        "/api/datasources",
        json={"name": "形状检查库", "db_type": "sqlite", "database": ":memory:"},
        headers=_auth(admin_token),
    ).json()
    assert {"id", "name", "db_type"} <= set(ds)
