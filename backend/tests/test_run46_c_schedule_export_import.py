"""Run46-C 调度配置导出 / 导入——跨实例迁移与备份。

覆盖：
- GET  /api/schedules/export：形状（schema_version=1 / exported_at /
  schedules 仅业务字段 {name, flow_id, cron, timezone, enabled, params,
  description}，无 id/version/owner_id/next_run_at 等实例态字段）、
  Content-Disposition 文件名 schedules_export.json、可见范围与列表一致
  （管理员全部 / 普通用户本人）、未登录 401
- roundtrip：导出 → 导入全新隔离库（同 flow_id 流程）→ 业务字段一致
- POST /api/schedules/import：同 flow_id+name 判重（默认 skipped /
  overwrite=true 覆盖更新，版本/重试/通知/下游保持原样）；缺流程 /
  无权 / 未发布版本 / 非法 cron / 非法时区 / params 非对象 / 描述超长
  → failed 并报告原因，不阻断整批；裸数组形状兼容
- 隔离：普通用户导入引用他人流程的调度 → failed（不泄露存在性）；401
- 审计：action=schedule_import / resource=schedule，detail 三档计数，
  params 值不落审计
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine  # noqa: F401  # 与 test_run13 保持一致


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


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


DSL = {
    "nodes": [
        {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def _make_flow(client, token, name: str = "Run46C 流程", publish: bool = True) -> int:
    r = client.post("/api/flows", json={"name": name, "dsl": DSL}, headers=_auth(token))
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    if publish:
        r = client.post(f"/api/flows/{fid}/publish", json={"note": "v1"}, headers=_auth(token))
        assert r.status_code == 200, r.text
    return fid


def _make_schedule(client, token, flow_id: int, name: str = "每日同步", **overrides) -> dict:
    body = {
        "name": name,
        "flow_id": flow_id,
        "version": "v1",
        "cron": "0 9 * * *",
        "tz": "Asia/Shanghai",
        "params": {"city": "北京"},
        "enabled": True,
        "description": "订单汇总",
        **overrides,
    }
    r = client.post("/api/schedules", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _list_schedules(client, token: str) -> list[dict]:
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _audit_rows(client, token: str, action: str, resource: str = "schedule") -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource={resource}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 导出：形状 / 实例态字段剥离 / Content-Disposition ----------

def test_export_shape_strips_instance_fields(client):
    """导出形状：schema_version=1 + 业务字段全量；timezone 字段名；无实例态字段。"""
    token = _login(client)
    fid = _make_flow(client, token, "导出流程A")
    _make_schedule(client, token, fid, "每日同步", description="备注A", enabled=False)
    _make_schedule(client, token, fid, "每周汇总", cron="0 9 * * 1", tz="UTC", params={"p": 1})

    r = client.get("/api/schedules/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.headers.get("content-disposition") == 'attachment; filename="schedules_export.json"'
    body = r.json()
    assert body["schema_version"] == 1
    assert body["exported_at"]
    scheds = body["schedules"]
    assert len(scheds) == 2

    by_name = {s["name"]: s for s in scheds}
    s0 = by_name["每日同步"]
    assert s0 == {
        "name": "每日同步",
        "flow_id": fid,
        "cron": "0 9 * * *",
        "timezone": "Asia/Shanghai",
        "enabled": False,
        "params": {"city": "北京"},
        "description": "备注A",
    }
    assert by_name["每周汇总"]["timezone"] == "UTC"
    # 实例态字段一个都不能出现
    for key in ("id", "version", "owner_id", "next_run_at", "created_at", "updated_at",
                "notify_on_failure", "max_retries", "consecutive_failures", "run_count"):
        assert key not in s0, f"导出不应包含实例态字段 {key}"


def test_export_empty_returns_empty_schedules(client):
    """无调度：导出返回 schedules: []，不 404。"""
    token = _login(client)
    r = client.get("/api/schedules/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["schedules"] == []


def test_export_scope_and_401(client):
    """可见范围：管理员全部 / 普通用户仅本人；未登录 401。"""
    token = _login(client)
    fid = _make_flow(client, token, "管理员流程")
    _make_schedule(client, token, fid, "管理员调度")
    alice = _create_user(client, token, "alice46c")
    alice_token = _login(client, "alice46c", "pass123456")
    fid2 = _make_flow(client, alice_token, "爱丽丝流程")
    _make_schedule(client, alice_token, fid2, "爱丽丝调度")

    mine = client.get("/api/schedules/export", headers=_auth(alice_token)).json()["schedules"]
    assert [s["name"] for s in mine] == ["爱丽丝调度"]  # 看不到管理员的
    assert mine[0]["flow_id"] == fid2

    all_s = client.get("/api/schedules/export", headers=_auth(token)).json()["schedules"]
    assert {s["name"] for s in all_s} == {"管理员调度", "爱丽丝调度"}  # 管理员全部

    assert client.get("/api/schedules/export").status_code == 401


# ---------- roundtrip：导出 → 全新隔离库导入 → 业务字段一致 ----------

def test_roundtrip_export_import_new_instance(client, tmp_path):
    """跨实例 roundtrip：库 A 导出 → 库 B（全新隔离库，同 flow_id 流程）导入 → 业务字段一致。

    库 B 为空库时第一个流程 id 同样是 1，模拟「先迁流程、再迁调度」的实例迁移顺序；
    版本由导入方绑定流程当前已发布版本（跨实例版本号不可移植），业务字段全等。
    """
    token = _login(client)
    fid = _make_flow(client, token, "迁移流程")
    _make_schedule(client, token, fid, "每日同步",
                   cron="*/15 * * * *", tz="Asia/Tokyo", params={"k": "v"}, description="带备注", enabled=True)
    _make_schedule(client, token, fid, "夜间备份", cron="0 2 * * *", enabled=False, params={})

    r = client.get("/api/schedules/export", headers=_auth(token))
    assert r.status_code == 200
    exported = r.json()

    # 全新隔离库 B（同一进程内切换 db engine，与 fixture 同款初始化）
    from app import db as db_module

    db_b = tmp_path / "instance_b.db"
    db_module.configure(f"sqlite:///{db_b}")
    db_module.init_db()
    token_b = _login(client)
    fid_b = _make_flow(client, token_b, "迁移流程")  # 新库第一个流程 id 同为 1
    assert fid_b == fid

    r = client.post("/api/schedules/import", json=exported, headers=_auth(token_b))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 2
    assert r.json()["failed"] == 0

    rows = {s["name"]: s for s in _list_schedules(client, token_b)}
    assert set(rows) == {"每日同步", "夜间备份"}
    for name in ("每日同步", "夜间备份"):
        src = next(s for s in exported["schedules"] if s["name"] == name)
        dst = rows[name]
        # 导出字段 timezone ↔ 列表字段 tz（同一语义：IANA 名）
        assert dst["tz"] == src["timezone"], f"{name}.timezone: {dst['tz']} != {src['timezone']}"
        for field in ("name", "flow_id", "cron", "enabled", "params", "description"):
            assert dst[field] == src[field], f"{name}.{field}: {dst[field]} != {src[field]}"
    # 导入方版本绑定流程当前已发布版本
    assert rows["每日同步"]["version"] == "v1"
    assert rows["每日同步"]["next_run_at"] is not None  # enabled → 已排程
    assert rows["夜间备份"]["next_run_at"] is None  # disabled → 不排程


def test_roundtrip_same_user_after_delete(client):
    """同用户 roundtrip：导出 → 删除 → 导入 → 恢复一致（备份/回滚语义）。"""
    token = _login(client)
    fid = _make_flow(client, token)
    _make_schedule(client, token, fid, "A", description="备注A")
    exported = client.get("/api/schedules/export", headers=_auth(token)).json()

    sid = _list_schedules(client, token)[0]["id"]
    assert client.delete(f"/api/schedules/{sid}", headers=_auth(token)).status_code == 204
    assert _list_schedules(client, token) == []

    r = client.post("/api/schedules/import", json=exported, headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {
        "imported": 1, "skipped": 0, "failed": 0,
        "details": [{"name": "A", "status": "imported", "reason": ""}],
    }
    rows = _list_schedules(client, token)
    assert len(rows) == 1 and rows[0]["description"] == "备注A"


# ---------- 导入：判重跳过 / overwrite 更新 ----------

def test_import_duplicate_skipped_by_default(client):
    """同 flow_id+name 已存在 → 默认 skipped 并报告原因，不重复插入。"""
    token = _login(client)
    fid = _make_flow(client, token)
    _make_schedule(client, token, fid, "每日同步", cron="0 9 * * *")

    payload = {"schedules": [
        {"name": "每日同步", "flow_id": fid, "cron": "0 9 * * *", "timezone": "Asia/Shanghai",
         "enabled": True, "params": {}, "description": ""},  # 同名同流程 → skipped
        {"name": "新任务", "flow_id": fid, "cron": "0 9 * * *", "timezone": "Asia/Shanghai",
         "enabled": True, "params": {"p": 1}, "description": ""},  # 新名 → imported
    ]}
    r = client.post("/api/schedules/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1 and body["skipped"] == 1 and body["failed"] == 0
    assert body["details"][0]["status"] == "skipped"
    assert "同名同流程已存在" in body["details"][0]["reason"]

    rows = _list_schedules(client, token)
    assert len(rows) == 2  # 只有 1 条新建 + 1 条原有
    # 原「每日同步」未被改动（保留原 cron/params）
    orig = next(s for s in rows if s["name"] == "每日同步")
    assert orig["cron"] == "0 9 * * *" and orig["params"] == {"city": "北京"}


def test_import_overwrite_updates_business_fields(client):
    """overwrite=true → 覆盖更新 cron/timezone/params/enabled/description；
    版本/重试/通知/下游链等未携带字段保持原样；next_run_at 重算。"""
    token = _login(client)
    fid = _make_flow(client, token)
    _make_schedule(client, token, fid, "每日同步", cron="0 9 * * *", max_retries=3, notify_on_failure=False)

    payload = {
        "overwrite": True,
        "schedules": [
            {"name": "每日同步", "flow_id": fid, "cron": "*/30 * * * *", "timezone": "UTC",
             "enabled": False, "params": {"p": 99}, "description": "新备注"},
        ],
    }
    r = client.post("/api/schedules/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1 and r.json()["skipped"] == 0

    rows = _list_schedules(client, token)
    assert len(rows) == 1  # 覆盖而非新增
    s = rows[0]
    assert s["cron"] == "*/30 * * * *"
    assert s["tz"] == "UTC"
    assert s["enabled"] is False
    assert s["params"] == {"p": 99}
    assert s["description"] == "新备注"
    assert s["next_run_at"] is None  # 禁用 → 不排程
    # 未携带字段保持原样（版本/重试/通知开关）
    assert s["version"] == "v1"
    assert s["max_retries"] == 3
    assert s["notify_on_failure"] is False


# ---------- 导入：缺流程 / 未发布 / 非法条目 → failed 不阻断整批 ----------

def test_import_missing_or_unpublished_flow_failed(client):
    """flow_id 不存在 / 流程未发布版本 → 该条 failed 并报告，其余照常导入。"""
    token = _login(client)
    fid = _make_flow(client, token, "已发布流程")
    unpublished = _make_flow(client, token, "未发布流程", publish=False)

    payload = {"schedules": [
        {"name": "缺流程", "flow_id": 99999, "cron": "0 9 * * *", "enabled": True},
        {"name": "未发布", "flow_id": unpublished, "cron": "0 9 * * *", "enabled": True},
        {"name": "好调度", "flow_id": fid, "cron": "0 9 * * *", "timezone": "Asia/Shanghai",
         "enabled": True, "params": {}, "description": ""},
    ]}
    r = client.post("/api/schedules/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1 and body["skipped"] == 0 and body["failed"] == 2
    by_name = {d["name"]: d for d in body["details"]}
    assert by_name["缺流程"]["status"] == "failed"
    assert "流程不存在或无权访问" in by_name["缺流程"]["reason"]
    assert by_name["未发布"]["status"] == "failed"
    assert "未发布版本" in by_name["未发布"]["reason"]

    names = [s["name"] for s in _list_schedules(client, token)]
    assert names == ["好调度"]  # 非法条目不落库


def test_import_invalid_rows_failed_not_breaking_batch(client):
    """非法单条（非对象 / name 空 / cron 坏 / 时区坏 / params 非对象 / 描述超长）→ failed 各记原因。"""
    token = _login(client)
    fid = _make_flow(client, token)

    payload = {"schedules": [
        "not-a-dict",
        {"name": "", "flow_id": fid, "cron": "0 9 * * *"},
        {"name": "坏cron", "flow_id": fid, "cron": "99 99 99 99 99"},
        {"name": "坏时区", "flow_id": fid, "cron": "0 9 * * *", "timezone": "Mars/Olympus"},
        {"name": "坏参数", "flow_id": fid, "cron": "0 9 * * *", "params": "nope"},
        {"name": "长描述", "flow_id": fid, "cron": "0 9 * * *", "description": "x" * 513},
        {"name": " 好调度 ", "flow_id": fid, "cron": "0 9 * * *", "timezone": "Asia/Shanghai",
         "enabled": True, "params": {"p": 1}, "description": "ok"},
    ]}
    r = client.post("/api/schedules/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1 and body["failed"] == 6, body
    failed_details = [d for d in body["details"] if d["status"] == "failed"]
    reasons = {d["name"]: d["reason"] for d in failed_details}
    # 空 name 条目有两条（非对象 / name 空）：按 reason 集合断言
    empty_reasons = {d["reason"] for d in failed_details if d["name"] == ""}
    assert "条目必须是 JSON 对象" in empty_reasons
    assert "名称不能为空" in empty_reasons
    assert reasons["坏cron"] and "cron 无效" in reasons["坏cron"]
    assert "时区无效" in reasons["坏时区"]
    assert reasons["坏参数"] == "params 必须是 JSON 对象"
    assert "描述过长" in reasons["长描述"]

    rows = _list_schedules(client, token)
    assert len(rows) == 1 and rows[0]["name"] == "好调度"  # name strip 后入库


def test_import_bare_array_shape(client):
    """裸数组形状兼容（需求 JSON 包也可直接是数组）；空数组是无害空操作。"""
    token = _login(client)
    fid = _make_flow(client, token)
    payload = [
        {"name": "S1", "flow_id": fid, "cron": "0 9 * * *", "timezone": "UTC",
         "enabled": False, "params": {}, "description": ""},
    ]
    r = client.post("/api/schedules/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1
    assert _list_schedules(client, token)[0]["tz"] == "UTC"

    r = client.post("/api/schedules/import", json=[], headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"imported": 0, "skipped": 0, "failed": 0, "details": []}


def test_import_bad_shape_422(client):
    """缺 schedules / schedules 非数组 / 请求体非对象数组 → 422。"""
    token = _login(client)
    assert client.post("/api/schedules/import", json={}, headers=_auth(token)).status_code == 422
    assert client.post("/api/schedules/import", json={"schedules": {"a": 1}}, headers=_auth(token)).status_code == 422
    assert client.post("/api/schedules/import", json="plain", headers=_auth(token)).status_code == 422


# ---------- 隔离：他人流程 / 401 ----------

def test_import_isolation_other_users_flow(client):
    """普通用户导入引用他人流程的调度 → failed 并报告（不泄露存在性）；未登录 401。"""
    token = _login(client)
    fid = _make_flow(client, token, "管理员流程")
    _make_schedule(client, token, fid, "管理员调度")

    alice = _create_user(client, token, "alice46b")
    alice_token = _login(client, "alice46b", "pass123456")

    payload = {"schedules": [
        {"name": "偷管理员调度", "flow_id": fid, "cron": "0 9 * * *", "enabled": True},
    ]}
    r = client.post("/api/schedules/import", json=payload, headers=_auth(alice_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 0 and body["failed"] == 1
    assert "流程不存在或无权访问" in body["details"][0]["reason"]
    # alice 的调度列表里没有东西（没有越权写入）
    assert _list_schedules(client, alice_token) == []

    # 未登录
    assert client.get("/api/schedules/export").status_code == 401
    assert client.post("/api/schedules/import", json={"schedules": []}).status_code == 401


# ---------- 审计落库 ----------

def test_import_audit_written(client):
    """导入成功落审计 action=schedule_import / resource=schedule，detail 三档计数，params 值不落。"""
    token = _login(client)
    fid = _make_flow(client, token)
    _make_schedule(client, token, fid, "已存在")
    payload = {"schedules": [
        {"name": "已存在", "flow_id": fid, "cron": "0 9 * * *", "enabled": True},  # skipped
        {"name": "新调度", "flow_id": fid, "cron": "0 9 * * *", "timezone": "Asia/Shanghai",
         "enabled": True, "params": {"secret": "x"}, "description": ""},  # imported
        {"name": "坏流程", "flow_id": 99999, "cron": "0 9 * * *", "enabled": True},  # failed
    ]}
    r = client.post("/api/schedules/import", json=payload, headers=_auth(token))
    assert r.status_code == 200, r.text

    rows = _audit_rows(client, token, "schedule_import")
    assert len(rows) == 1
    detail = rows[0]["detail"]
    assert detail["imported"] == 1
    assert detail["skipped"] == 1
    assert detail["failed"] == 1
    # 参数值不落审计（含 params 键本身）
    import json as _json

    assert "secret" not in _json.dumps(detail)
    assert "params" not in _json.dumps(detail)
