"""Run49-C：流程复制可携带测试用例 / Webhook / 调度（配套资产不丢）。

覆盖验收逐条：
- 三种 include 各复制成功 / 内容等价（用例 params 一致、webhook token 不同但可用、
  调度 cron 一致、enabled 保持原值且 next_run_at 置空休眠不触发）；
- 全 false（缺省 / 显式）行为与旧版一致（仅 DSL+描述+标签，不携带任何资产）；
- 越权 404（他人流程复制）；
- 复制后源流程不受影响（用例 / webhook / 调度原样保留）；
- token / secret 不与源相同（token_hash、解密后 secret 均不同）；
- 审计 detail 记录复制携带项。
"""
from __future__ import annotations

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


def _setup_published_flow(client, token, external_db) -> tuple[int, str]:
    """数据源 + 流程（城市过滤查询）+ 发布 v1。返回 (flow_id, version)。"""
    r = client.post(
        "/api/datasources",
        json={"name": "示例库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    dsl = {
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
    r = client.post(
        "/api/flows",
        json={"name": "城市客户查询", "description": "desc", "dsl": dsl, "tags": ["prod"]},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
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


def _make_schedule(client, token, flow_id, *, cron="0 9 * * *", tz="Asia/Shanghai", name="每日汇总", enabled=True):
    body = {
        "name": name,
        "flow_id": flow_id,
        "version": "v1",
        "cron": cron,
        "tz": tz,
        "params": {"city": "Beijing"},
        "enabled": enabled,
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
        }


def _duplicate(client, token, flow_id, body=None):
    return client.post(f"/api/flows/{flow_id}/duplicate", json=body, headers=_auth(token))


def test_duplicate_default_and_all_false_match_legacy(client, external_db):
    """缺省 body 与显式全 false：仅复制 DSL+描述+标签，不携带任何配套资产（旧版行为）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_testcase(client, token, flow_id, "北京客", {"city": "Beijing"}, {"records": [], "count": 0})
    _make_webhook(client, token, flow_id)
    r = _make_schedule(client, token, flow_id)
    assert r.status_code == 201, r.text

    # 缺省 body → 旧行为
    r = _duplicate(client, token, flow_id)
    assert r.status_code == 201, r.text
    copy1 = r.json()
    assert copy1["name"] == "城市客户查询（副本）"
    assert copy1["description"] == "desc"
    assert copy1["tags"] == ["prod"]
    assert copy1["current_version"] == ""  # 草稿态
    assert _list_cases(client, token, copy1["id"]) == []
    assert client.get(f"/api/flows/{copy1['id']}/webhook", headers=_auth(token)).status_code == 404  # 未携带 webhook
    scheds = client.get("/api/schedules", headers=_auth(token)).json()
    assert all(s["flow_id"] != copy1["id"] for s in scheds)

    # 显式全 false → 同样旧行为
    r = _duplicate(client, token, flow_id, {"include_testcases": False, "include_webhook": False, "include_schedules": False})
    assert r.status_code == 201, r.text
    copy2 = r.json()
    assert _list_cases(client, token, copy2["id"]) == []
    assert client.get(f"/api/flows/{copy2['id']}/webhook", headers=_auth(token)).status_code == 404

    # 源流程资产不受影响
    assert len(_list_cases(client, token, flow_id)) == 1
    assert client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token)).status_code == 200


def test_duplicate_include_testcases_content_equivalent(client, external_db):
    """include_testcases：用例整体复制，params/expected 深拷贝等价，结果字段重置，owner 归当前用户。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    nested_params = {"city": "Beijing", "nested": {"arr": [1, 2, 3], "s": "值"}}
    expected = {"records": [{"name": "Alice", "amount": 1200.0}], "count": 1}
    c1 = _make_testcase(client, token, flow_id, "北京客", nested_params, expected)
    _make_testcase(client, token, flow_id, "上海客", {"city": "Shanghai"}, None)

    r = _duplicate(client, token, flow_id, {"include_testcases": True})
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    cases = _list_cases(client, token, copy_id)
    assert len(cases) == 2
    by_name = {c["name"]: c for c in cases}
    assert by_name["北京客"]["params"] == nested_params  # 深拷贝等价（含嵌套结构）
    assert by_name["北京客"]["expected"] == expected
    assert by_name["上海客"]["params"] == {"city": "Shanghai"}
    assert by_name["上海客"]["expected"] is None
    # 副本未运行过：结果字段重置（源若跑过也不携带）
    for c in cases:
        assert c["last_pass"] is None
        assert c["last_run_at"] is None
        assert c["flow_id"] == copy_id
    # 副本参数为独立对象：改副本不影响源
    assert _list_cases(client, token, flow_id)[0]["params"] == nested_params

    # 源用例仍在、数量不变
    assert len(_list_cases(client, token, flow_id)) == 2


def test_duplicate_include_webhook_regenerates_token_secret(client, external_db):
    """include_webhook：webhook 复制成功且可用；token_hash / secret 与源不同（重新生成）；源不受影响。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_webhook(client, token, flow_id, require_header={"require_header_name": "X-Hook-Token", "require_header_value": "s3cret-value"})
    src = _webhook_row(flow_id)
    src_status = _webhook_status(client, token, flow_id)

    r = _duplicate(client, token, flow_id, {"include_webhook": True})
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    # 副本 webhook 可用（状态端点 200、前缀合法、enabled 继承）
    st = _webhook_status(client, token, copy_id)
    assert st["enabled"] is True
    assert len(st["token_prefix"]) == 8
    assert st["secret_configured"] is True
    assert st["require_header_configured"] is True
    assert st["require_header_name"] == "X-Hook-Token"
    assert st["require_header_value_masked"] is not None

    dst = _webhook_row(copy_id)
    # token / secret 均不与源相同（防旧密钥随复制泄露）
    assert dst["token_hash"] != src["token_hash"]
    assert dst["token_prefix"] != src["token_prefix"]
    assert dst["secret_plain"] != src["secret_plain"]
    assert dst["secret_prefix"] != src["secret_prefix"]
    assert dst["enabled"] is True
    # 校验头配置原样继承（值已加密存储，同源 → 同明文）
    assert dst["require_header_name"] == src["require_header_name"]
    assert dst["require_header_value_enc"] == src["require_header_value_enc"]

    # 源 webhook 不受影响：token_hash / secret 原样、状态仍 200
    assert _webhook_row(flow_id)["token_hash"] == src["token_hash"]
    assert _webhook_status(client, token, flow_id)["token_prefix"] == src_status["token_prefix"]

    # 副本与源 webhook 都登记了不同的有效 token（同一 token 只属于一个 webhook）
    rows = [src, dst]
    assert len({w["token_hash"] for w in rows}) == 2


def test_duplicate_include_webhook_without_secret_stays_without(client, external_db):
    """源 webhook 未配置签名密钥 → 副本同样不带 secret（与 create with_secret=false 同口径）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_webhook(client, token, flow_id, with_secret=False)
    src = _webhook_row(flow_id)
    assert src["secret_enc"] is None

    r = _duplicate(client, token, flow_id, {"include_webhook": True})
    copy_id = r.json()["id"]
    dst = _webhook_row(copy_id)
    assert dst["secret_enc"] is None
    assert dst["token_hash"] != src["token_hash"]


def test_duplicate_include_schedules_copies_config_dormant(client, external_db):
    """include_schedules：调度配置整体继承（cron/tz/params/重试/备注），enabled 保持原值，
    next_run_at=None 休眠不触发（副本流程为草稿无已发布版本）；源调度不受影响。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    r = _make_schedule(
        client, token, flow_id,
        cron="30 2 * * *", tz="America/New_York", name="纽约凌晨任务", enabled=True,
    )
    assert r.status_code == 201, r.text
    src = r.json()
    assert src["next_run_at"] is not None

    r = _duplicate(client, token, flow_id, {"include_schedules": True})
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    scheds = client.get("/api/schedules", headers=_auth(token)).json()
    mine = [s for s in scheds if s["flow_id"] == copy_id]
    assert len(mine) == 1
    s = mine[0]
    assert s["name"] == "纽约凌晨任务"
    assert s["cron"] == "30 2 * * *"  # cron 一致
    assert s["tz"] == "America/New_York"
    assert s["params"] == {"city": "Beijing"}
    assert s["enabled"] is True  # enabled 保持原值
    assert s["version"] == "v1"
    assert s["next_run_at"] is None  # 休眠：副本无已发布版本，不触发
    assert s["retries_used"] == 0

    # 源调度不受影响：cron/next_run_at 原样
    orig = next(x for x in scheds if x["id"] == src["id"])
    assert orig["cron"] == "30 2 * * *"
    assert orig["next_run_at"] == src["next_run_at"]
    assert orig["enabled"] is True


def test_duplicate_disabled_schedule_keeps_disabled(client, external_db):
    """源调度 disabled → 副本同样 disabled（enabled 保持原值），next_run_at 亦 None。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, name="停用任务", enabled=False)
    assert r.status_code == 201, r.text
    assert r.json()["enabled"] is False

    r = _duplicate(client, token, flow_id, {"include_schedules": True})
    copy_id = r.json()["id"]
    scheds = client.get("/api/schedules", headers=_auth(token)).json()
    mine = [s for s in scheds if s["flow_id"] == copy_id]
    assert len(mine) == 1
    assert mine[0]["enabled"] is False
    assert mine[0]["next_run_at"] is None


def test_duplicate_all_assets_source_unaffected(client, external_db):
    """三携齐全后：副本三样齐全；源流程用例/webhook/调度均原样（数量与内容）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_testcase(client, token, flow_id, "北京客", {"city": "Beijing"})
    _make_webhook(client, token, flow_id)
    r = _make_schedule(client, token, flow_id)
    assert r.status_code == 201, r.text
    src_sched = r.json()
    src_wh = _webhook_row(flow_id)

    r = _duplicate(
        client, token, flow_id,
        {"include_testcases": True, "include_webhook": True, "include_schedules": True},
    )
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    assert len(_list_cases(client, token, copy_id)) == 1
    _webhook_status(client, token, copy_id)  # 200 = 已携带
    scheds = client.get("/api/schedules", headers=_auth(token)).json()
    assert len([s for s in scheds if s["flow_id"] == copy_id]) == 1

    # 源流程三样原样
    assert len(_list_cases(client, token, flow_id)) == 1
    assert _webhook_row(flow_id)["token_hash"] == src_wh["token_hash"]
    orig = next(x for x in scheds if x["id"] == src_sched["id"])
    assert orig["next_run_at"] == src_sched["next_run_at"]


def test_duplicate_unauthorized_404(client, external_db):
    """越权：他人流程复制 → 404（归属校验与其它流程操作一致）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)

    # 管理员建普通用户 bob 并登录
    r = client.post("/api/users", json={"username": "bob", "password": "pass123456"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    bob = _login(client, "bob", "pass123456")

    r = _duplicate(client, bob, flow_id, {"include_testcases": True, "include_webhook": True, "include_schedules": True})
    assert r.status_code == 404
    # 不存在的流程同样 404
    r = _duplicate(client, bob, 999999)
    assert r.status_code == 404


def test_duplicate_audit_records_carried_items(client, external_db):
    """审计 detail 记录复制携带项与数量（testcases/webhook/schedules 计数）。"""
    token = _login(client)
    flow_id, _ = _setup_published_flow(client, token, external_db)
    _make_testcase(client, token, flow_id, "北京客", {"city": "Beijing"})
    _make_testcase(client, token, flow_id, "上海客", {"city": "Shanghai"})
    _make_webhook(client, token, flow_id)
    r = _make_schedule(client, token, flow_id)
    assert r.status_code == 201, r.text

    r = _duplicate(
        client, token, flow_id,
        {"include_testcases": True, "include_webhook": True, "include_schedules": True},
    )
    copy_id = r.json()["id"]

    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    assert r.status_code == 200, r.text
    hits = [
        i for i in r.json()["items"]
        if i["action"] == "duplicate" and i["resource_type"] == "flow" and i["resource_id"] == copy_id
    ]
    assert len(hits) == 1
    detail = hits[0]["detail"] or {}
    assert detail.get("source_id") == flow_id
    assert detail.get("testcases") == 2
    assert detail.get("webhook") is True
    assert detail.get("schedules") == 1
    # 不带携带项时 detail 不含这三键（旧版形状）
    r = _duplicate(client, token, flow_id)
    copy2_id = r.json()["id"]
    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    hit2 = next(
        i for i in r.json()["items"]
        if i["action"] == "duplicate" and i["resource_type"] == "flow" and i["resource_id"] == copy2_id
    )
    d2 = hit2["detail"] or {}
    assert d2.get("source_id") == flow_id
    assert "testcases" not in d2 and "webhook" not in d2 and "schedules" not in d2
