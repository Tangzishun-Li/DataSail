"""Run57-A：流程导出/导入携带配套资产（测试用例/Webhook/调度）——备份迁移完整性。

覆盖验收逐条：
- 导出含 assets 段 → 导入恢复齐全：用例 params/expected 等价、webhook 重建
  （新 token/新签名 secret，旧 URL 语义失效）、调度配置整体恢复
  （cron/tz/params/重试/下游/备注）且 next_run_at=None 休眠（草稿无已发布版本）；
- Webhook 密文不随包泄露：导出包内无 token_hash/token_prefix/secret_enc/
  校验头值明文，仅 enabled/secret_configured/require_header_name/custom_headers；
- 导入后 owner 归导入者（库内 owner_id 断言，普通用户导入管理员包同理）；
- 用例名冲突加「（导入）」后缀（批内自撞场景，与流程导入同语义）；
- 旧包（无 assets 段）容错导入零报错，响应 assets 全零；
- 下游链重映射：目标流程有效 → 保留；不存在/已归档/不可见 → 清空 + 警告；
- include_assets=false 导出无 assets 段（旧版形状）；
- 审计：export/import 的 detail 记录资产计数，绝不落 token/secret 明文。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

UTC = timezone.utc


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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


def _base_dsl():
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_flow(client, token, name, dsl=None) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "desc", "dsl": dsl or _base_dsl(), "tags": ["prod"]},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _setup_published_flow(client, token, external_db) -> tuple[int, str]:
    """数据源 + 流程（城市过滤查询）+ 发布 v1。返回 (flow_id, version)。"""
    r = client.post(
        "/api/datasources",
        json={"name": "示例库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    flow_id = _create_flow(client, token, "城市客户查询")
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow_id, "v1"


def _make_testcase(client, token, flow_id, name="北京客", params=None, expected=None):
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": name, "params": params or {"city": "Beijing"}, "expected": expected},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _list_cases(client, token, flow_id) -> list[dict]:
    r = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _make_schedule(client, token, flow_id, *, cron="0 9 * * *", tz="Asia/Shanghai", name="每日汇总",
                   enabled=True, downstream_flow_id=None, max_retries=0, description=""):
    body = {
        "name": name,
        "flow_id": flow_id,
        "version": "v1",
        "cron": cron,
        "tz": tz,
        "params": {"city": "Beijing"},
        "enabled": enabled,
        "downstream_flow_id": downstream_flow_id,
        "max_retries": max_retries,
        "description": description,
    }
    return client.post("/api/schedules", json=body, headers=_auth(token))


def _make_webhook(client, token, flow_id, *, with_secret=True, require_header=None):
    body = {}
    if with_secret is False:
        body["with_secret"] = False
    if require_header:
        body.update(require_header)
    r = client.post(f"/api/flows/{flow_id}/webhook", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _webhook_status(client, token, flow_id) -> dict:
    r = client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _webhook_row(flow_id) -> dict:
    """直连测试库读 FlowWebhook 行（token_hash / secret_enc 仅库内可查）。"""
    from app import db as db_module
    from app.models import FlowWebhook
    from app.security import decrypt_secret

    with db_module.SessionLocal() as s:
        w = s.query(FlowWebhook).filter(FlowWebhook.flow_id == flow_id).first()
        assert w is not None, f"flow {flow_id} 无 webhook 行"
        return {
            "token_hash": w.token_hash,
            "token_prefix": w.token_prefix,
            "enabled": w.enabled,
            "secret_enc": w.secret_enc,
            "secret_plain": decrypt_secret(w.secret_enc) if w.secret_enc else None,
            "secret_prefix": w.secret_prefix,
            "require_header_name": w.require_header_name,
            "require_header_value_enc": w.require_header_value_enc,
            "custom_headers": w.custom_headers,
            "created_by": w.created_by,
        }


def _export(client, token, flow_id, *, include_assets=True) -> dict:
    url = f"/api/flows/{flow_id}/export"
    if not include_assets:
        url += "?include_assets=false"
    r = client.get(url, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _import(client, token, payload: dict) -> object:
    r = client.post(
        "/api/flows/import",
        files={"file": ("flow.json", json.dumps(payload, ensure_ascii=False).encode(), "application/json")},
        headers=_auth(token),
    )
    return r


def _schedules(client, token) -> list[dict]:
    return client.get("/api/schedules", headers=_auth(token)).json()


def test_export_import_roundtrip_restores_all_assets(client, external_db):
    """导出含资产 → 导入恢复齐全：用例等价、webhook 重建（新 token/secret）、
    调度配置整体恢复且休眠（next_run_at=None）、owner 归导入者。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    nested_params = {"city": "Beijing", "nested": {"arr": [1, 2, 3], "s": "值"}}
    expected = {"records": [{"name": "Alice", "amount": 1200.0}], "count": 1}
    _make_testcase(client, token, flow_id, "北京客", nested_params, expected)
    _make_testcase(client, token, flow_id, "上海客", {"city": "Shanghai"})
    src_wh = _make_webhook(client, token, flow_id)
    downstream_id = _create_flow(client, token, "下游汇总")
    r = _make_schedule(
        client, token, flow_id, name="每日汇总", cron="0 9 * * *", max_retries=3,
        description="每日清晨跑一遍", downstream_flow_id=downstream_id,
    )
    assert r.status_code == 201, r.text
    src_wh_row = _webhook_row(flow_id)

    # ---------- 导出 → 导入（默认 include_assets=true） ----------
    pkg = _export(client, token, flow_id)
    assets = pkg["assets"]
    assert len(assets["testcases"]) == 2
    assert assets["testcases"][0]["params"] == nested_params
    assert assets["testcases"][0]["expected"] == expected
    assert assets["webhook"]["enabled"] is True
    assert assets["webhook"]["secret_configured"] is True
    assert len(assets["schedules"]) == 1
    s0 = assets["schedules"][0]
    assert s0["name"] == "每日汇总" and s0["cron"] == "0 9 * * *"
    assert s0["max_retries"] == 3 and s0["description"] == "每日清晨跑一遍"
    assert s0["downstream_flow_id"] == downstream_id  # 源实例引用原样导出

    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    body = r.json()
    new_id = body["flow"]["id"]
    assert body["assets"] == {"testcases": 2, "webhook": True, "schedules": 1}

    # ---------- 用例：内容等价，owner 归导入者，结果重置 ----------
    cases = _list_cases(client, token, new_id)
    assert len(cases) == 2
    by_name = {c["name"]: c for c in cases}
    assert by_name["北京客"]["params"] == nested_params
    assert by_name["北京客"]["expected"] == expected
    assert by_name["北京客"]["last_pass"] is None
    assert by_name["北京客"]["last_run_at"] is None

    # ---------- Webhook：重建为新 token/新 secret，旧 URL 失效语义 ----------
    new_wh = _webhook_row(new_id)
    assert new_wh["token_hash"] != src_wh_row["token_hash"]
    assert new_wh["token_prefix"] != src_wh_row["token_prefix"]
    assert new_wh["secret_plain"] is not None
    assert new_wh["secret_plain"] != src_wh_row["secret_plain"]
    assert new_wh["secret_prefix"] != src_wh_row["secret_prefix"]
    assert new_wh["enabled"] is True
    status = _webhook_status(client, token, new_id)
    assert status["token_prefix"] == new_wh["token_prefix"]

    # ---------- 调度：配置整体恢复，next_run_at=None 休眠 ----------
    scheds = [s for s in _schedules(client, token) if s["flow_id"] == new_id]
    assert len(scheds) == 1
    s = scheds[0]
    assert s["cron"] == "0 9 * * *" and s["name"] == "每日汇总"
    assert s["max_retries"] == 3 and s["description"] == "每日清晨跑一遍"
    assert s["next_run_at"] is None  # 草稿流程无已发布版本：休眠不触发
    assert s["enabled"] is True

    # ---------- owner 归导入者（admin id=1，库内断言） ----------
    from app import db as db_module
    from app.models import FlowSchedule, FlowTestCase, FlowWebhook

    with db_module.SessionLocal() as s:
        assert all(c.owner_id == 1 for c in s.query(FlowTestCase).filter(FlowTestCase.flow_id == new_id).all())
        assert s.query(FlowWebhook).filter(FlowWebhook.flow_id == new_id).one().created_by == 1
        assert all(sch.owner_id == 1 for sch in s.query(FlowSchedule).filter(FlowSchedule.flow_id == new_id).all())


def test_export_package_contains_no_webhook_secrets(client, external_db):
    """导出包内无任何 token/secret/校验头值明文（验收：包里找不到密文与明文）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_webhook(
        client, token, flow_id,
        require_header={"require_header_name": "X-Hook-Token", "require_header_value": "s3cr3t-value"},
    )
    pkg = _export(client, token, flow_id)
    raw = json.dumps(pkg, ensure_ascii=False)
    for banned in ("token_hash", "token_prefix", "secret_enc", "secret_prefix",
                   "require_header_value", "s3cr3t-value", "secret_created_at"):
        assert banned not in raw, f"导出包泄露敏感字段/值: {banned}"
    wh = pkg["assets"]["webhook"]
    assert wh["enabled"] is True
    assert wh["secret_configured"] is True
    assert wh["require_header_name"] == "X-Hook-Token"  # 名称随包（非机密），值不随包
    assert "custom_headers" in wh


def test_export_without_assets_legacy_shape(client, external_db):
    """include_assets=false：无 assets 段（旧版形状），仅 DSL+标签+版本历史。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_testcase(client, token, flow_id)
    pkg = _export(client, token, flow_id, include_assets=False)
    assert "assets" not in pkg
    assert pkg["flow"]["name"] == "城市客户查询"
    assert pkg["flow"]["current_version"] == "v1"


def test_import_old_package_without_assets_tolerated(client, external_db):
    """旧导出包（无 assets 段）容错导入零报错，响应 assets 全零。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    pkg = _export(client, token, flow_id, include_assets=False)
    assert "assets" not in pkg

    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["assets"] == {"testcases": 0, "webhook": False, "schedules": 0}
    new_id = body["flow"]["id"]
    assert _list_cases(client, token, new_id) == []
    assert client.get(f"/api/flows/{new_id}/webhook", headers=_auth(token)).status_code == 404


def test_import_webhook_require_header_value_not_restored(client, external_db):
    """校验头名称随包恢复，但值不随包（Fernet 密文跨实例无意义）——值留空并追加警告。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_webhook(
        client, token, flow_id,
        require_header={"require_header_name": "X-Hook-Token", "require_header_value": "abc123"},
    )
    pkg = _export(client, token, flow_id)

    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    body = r.json()
    new_id = body["flow"]["id"]
    wh = _webhook_row(new_id)
    assert wh["require_header_name"] == "X-Hook-Token"
    assert wh["require_header_value_enc"] is None  # 值不随包
    assert any("校验请求头值" in (w.get("message") or "") for w in body["warnings"])


def test_import_testcase_name_conflict_suffix(client, external_db):
    """批内同名用例：第二条加「（导入）」后缀（与流程导入同语义）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    pkg = _export(client, token, flow_id)
    pkg["assets"]["testcases"] = [
        {"name": "重复名", "params": {"city": "Beijing"}, "expected": None},
        {"name": "重复名", "params": {"city": "Shanghai"}, "expected": None},
    ]
    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    cases = _list_cases(client, token, r.json()["flow"]["id"])
    names = {c["name"] for c in cases}
    assert names == {"重复名", "重复名（导入）"}


def test_import_downstream_chain_remap(client, external_db):
    """下游链重映射：目标流程有效 → 保留；目标已删除/不可见 → 清空 + 警告。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    downstream_id = _create_flow(client, token, "下游流程")
    r = _make_schedule(client, token, flow_id, name="带链调度", downstream_flow_id=downstream_id)
    assert r.status_code == 201, r.text
    pkg = _export(client, token, flow_id)
    assert pkg["assets"]["schedules"][0]["downstream_flow_id"] == downstream_id

    # 目标仍存在且可见 → 保留
    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    scheds = [s for s in _schedules(client, token) if s["flow_id"] == r.json()["flow"]["id"]]
    assert len(scheds) == 1 and scheds[0]["downstream_flow_id"] == downstream_id
    assert not any("下游链" in (w.get("message") or "") for w in r.json()["warnings"])

    # 目标已删除（回收站）→ 清空 + 警告
    assert client.delete(f"/api/flows/{downstream_id}", headers=_auth(token)).status_code == 204
    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    scheds = [s for s in _schedules(client, token) if s["flow_id"] == r.json()["flow"]["id"]]
    assert len(scheds) == 1 and scheds[0]["downstream_flow_id"] is None
    assert any("下游链已清除" in (w.get("message") or "") for w in r.json()["warnings"])


def test_import_assets_owner_is_importer_for_normal_user(client, external_db):
    """普通用户导入管理员包的资产：owner 归导入者（bob），且不可见的下游链被清空。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    downstream_id = _create_flow(client, token, "管理员下游")
    _make_testcase(client, token, flow_id, "北京客", {"city": "Beijing"})
    _make_webhook(client, token, flow_id)
    r = _make_schedule(client, token, flow_id, name="管理员调度", downstream_flow_id=downstream_id)
    assert r.status_code == 201, r.text
    pkg = _export(client, token, flow_id)

    # 管理员建普通用户 bob 并登录
    r = client.post("/api/users", json={"username": "bob", "password": "pass123456"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    bob = _login(client, "bob", "pass123456")

    r = _import(client, bob, pkg)
    assert r.status_code == 201, r.text
    new_id = r.json()["flow"]["id"]
    assert r.json()["assets"] == {"testcases": 1, "webhook": True, "schedules": 1}
    assert any("下游链已清除" in (w.get("message") or "") for w in r.json()["warnings"])

    from app import db as db_module
    from app.models import FlowSchedule, FlowTestCase, FlowWebhook

    bob_id = next(
        u["id"] for u in client.get("/api/users", headers=_auth(token)).json()
        if u["username"] == "bob"
    )
    with db_module.SessionLocal() as s:
        assert all(c.owner_id == bob_id for c in s.query(FlowTestCase).filter(FlowTestCase.flow_id == new_id).all())
        assert s.query(FlowWebhook).filter(FlowWebhook.flow_id == new_id).one().created_by == bob_id
        sch = s.query(FlowSchedule).filter(FlowSchedule.flow_id == new_id).one()
        assert sch.owner_id == bob_id
        assert sch.downstream_flow_id is None  # 管理员流程对 bob 不可见 → 链清空


def test_export_import_audit_records_asset_counts(client, external_db):
    """审计：export/import 的 detail 记录资产计数（testcases/webhook/schedules），
    且不含任何 token/secret 字段。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_testcase(client, token, flow_id, "北京客", {"city": "Beijing"})
    _make_testcase(client, token, flow_id, "上海客", {"city": "Shanghai"})
    _make_webhook(client, token, flow_id)
    r = _make_schedule(client, token, flow_id)
    assert r.status_code == 201, r.text

    pkg = _export(client, token, flow_id)
    r = _import(client, token, pkg)
    assert r.status_code == 201, r.text
    new_id = r.json()["flow"]["id"]

    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    exp = next(i for i in items if i["action"] == "export" and i["resource_type"] == "flow" and i["resource_id"] == flow_id)
    imp = next(i for i in items if i["action"] == "import" and i["resource_type"] == "flow" and i["resource_id"] == new_id)
    assert exp["detail"]["testcases"] == 2
    assert exp["detail"]["webhook"] is True
    assert exp["detail"]["schedules"] == 1
    assert exp["detail"]["include_assets"] is True
    assert imp["detail"]["testcases"] == 2
    assert imp["detail"]["webhook"] is True
    assert imp["detail"]["schedules"] == 1
    # 不落任何 token/secret 明文
    for rec in (exp, imp):
        raw = json.dumps(rec["detail"], ensure_ascii=False)
        for banned in ("token", "secret"):
            assert banned not in raw
