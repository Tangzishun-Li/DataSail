"""S2 运行详情快照测试：入参脱敏 / 输出预览 / 64KB 上限 / 历史数据优雅降级。

覆盖：
- mask_params：敏感键（password/token/secret/authorization/api_key，大小写不敏感、子串匹配）
  打码，普通键原样，嵌套 dict/list 递归；
- request_params_snapshot：无参 → None；超 64KB → 键名摘要 + __truncated__；
- output_preview：记录型输出取前 10 行 + total；非记录型原样返回；
- 开放端口 / 试运行路径落库快照：敏感键不原文展示、普通键原样、无参运行兼容；
- 历史数据（无快照字段）GET /api/runs/{id} → null 字段 + has_detail=false。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.run_snapshot import mask_params, output_preview, request_params_snapshot


# ============ 单元：脱敏规则 ============

def test_mask_sensitive_keys():
    masked = mask_params(
        {
            "password": "p@ss",
            "user_token": "abc123",
            "SECRET_KEY": "s3cret",
            "Authorization": "Bearer xxx",
            "api_key": "k-1",
            "nested": {"sub_password": "pw", "ok": 1},
            "items": [{"token_value": "t", "name": "n"}],
        }
    )
    assert masked["password"] == "******"
    assert masked["user_token"] == "******"
    assert masked["SECRET_KEY"] == "******"
    assert masked["Authorization"] == "******"
    assert masked["api_key"] == "******"
    assert masked["nested"]["sub_password"] == "******"
    assert masked["nested"]["ok"] == 1
    assert masked["items"][0]["token_value"] == "******"
    assert masked["items"][0]["name"] == "n"


def test_mask_normal_keys_untouched():
    params = {"city": "east", "amount": 100, "note": "含 token 字样但键名不敏感"}
    assert mask_params(params) == params


def test_mask_non_dict_passthrough():
    assert mask_params(None) is None
    assert mask_params([1, "a"]) == [1, "a"]
    assert mask_params("str") == "str"


# ============ 单元：快照 / 预览 ============

def test_snapshot_none_for_empty_params():
    assert request_params_snapshot(None) is None
    assert request_params_snapshot({}) is None


def test_snapshot_returns_masked_dict():
    snap = request_params_snapshot({"username": "admin", "password": "x", "nested": {"api_key": "k"}})
    assert snap == {"username": "admin", "password": "******", "nested": {"api_key": "******"}}


def test_snapshot_truncated_over_64kb():
    big = {"big": "x" * (64 * 1024 + 100)}
    snap = request_params_snapshot(big)
    assert snap["__truncated__"] is True
    assert snap["keys"] == ["big"]
    assert "x" * 100 not in str(snap)  # 不落原文


def test_snapshot_under_64kb_full():
    params = {"data": "y" * 1000}
    snap = request_params_snapshot(params)
    assert "__truncated__" not in snap
    assert snap["data"] == "y" * 1000


def test_output_preview_list():
    rows = [{"a": i} for i in range(15)]
    preview = output_preview(rows)
    assert preview["total"] == 15
    assert len(preview["records"]) == 10
    assert preview["records"][0] == {"a": 0}
    assert "wrapped" not in preview


def test_output_preview_wrapped_records():
    preview = output_preview({"records": [{"a": 1}] * 12, "count": 12})
    assert preview["total"] == 12
    assert len(preview["records"]) == 10
    assert preview["wrapped"] is True


def test_output_preview_non_records_passthrough():
    assert output_preview({"chart": {"type": "bar"}}) == {"chart": {"type": "bar"}}
    assert output_preview("just a string") == "just a string"
    assert output_preview(None) is None


# ============ 集成：开放端口 / 试运行路径落库 ============

@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _open_call(client, flow_id, key, params):
    return client.post(
        f"/api/open/{flow_id}/v1",
        json=params,
        headers={"X-API-Key": key},
    )


def test_open_call_masks_sensitive_params(client, external_db, tmp_path, monkeypatch):
    """开放端口调用带敏感参数 → 详情快照脱敏、普通键原样、has_detail=true。"""
    token = _login(client)
    # 数据源指向 fixture 外部库
    r = client.post(
        "/api/datasources",
        json={"name": "外部库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    ds_id = r.json()["id"]
    dsl = _make_dsl()
    dsl["nodes"][0]["config"]["datasource_id"] = ds_id
    f = client.post("/api/flows", json={"name": "S2流程", "description": "", "dsl": dsl}, headers=_auth(token))
    flow_id = f.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    k = client.post(
        "/api/apikeys",
        json={"name": "S2Key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=_auth(token),
    ).json()["key"]

    r = _open_call(client, flow_id, k, {"city": "Beijing", "password": "hunter2", "nested": {"user_token": "t1"}})
    assert r.status_code == 200, r.text

    runs = client.get("/api/runs?limit=10", headers=_auth(token)).json()["items"]
    my = [x for x in runs if x["flow_id"] == flow_id]
    assert my, "开放调用应写入运行历史"
    rid = my[0]["id"]

    detail = client.get(f"/api/runs/{rid}", headers=_auth(token)).json()
    assert detail["has_detail"] is True
    assert detail["request_params_masked"]["city"] == "Beijing"
    assert detail["request_params_masked"]["password"] == "******"
    assert detail["request_params_masked"]["nested"]["user_token"] == "******"
    # 敏感键永不原文（响应体、历史 params 均不含原文）
    assert "hunter2" not in client.get("/api/runs", headers=_auth(token)).text
    assert "hunter2" not in detail["params"].get("nested", {}).get("user_token", "")
    # 响应预览：前 10 行 + total（city=Beijing 过滤后仅 1 行）
    assert detail["output_preview"]["total"] == 1
    assert len(detail["output_preview"]["records"]) == 1
    assert detail["started_at"] == detail["created_at"]


def test_debug_run_records_snapshot(client, external_db):
    """试运行路径同样记录脱敏快照与输出预览。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "外部库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    ds_id = r.json()["id"]
    dsl = _make_dsl()
    dsl["nodes"][0]["config"]["datasource_id"] = ds_id
    f = client.post("/api/flows", json={"name": "S2调试", "description": "", "dsl": dsl}, headers=_auth(token))
    flow_id = f.json()["id"]

    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"city": "Shanghai", "token": "secret-token"}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text

    runs = client.get("/api/runs?source=debug&limit=10", headers=_auth(token)).json()["items"]
    my = [x for x in runs if x["flow_id"] == flow_id]
    assert my
    detail = client.get(f"/api/runs/{my[0]['id']}", headers=_auth(token)).json()
    assert detail["has_detail"] is True
    assert detail["request_params_masked"]["city"] == "Shanghai"
    assert detail["request_params_masked"]["token"] == "******"
    assert detail["output_preview"]["total"] == 1


def test_no_params_run_compatible(client, external_db):
    """无参运行：request_params_masked=null，但输出预览存在 → has_detail=true，前端可正常展示。"""
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "外部库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    ds_id = r.json()["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"rows": [{"a": 1}, {"a": 2}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    f = client.post("/api/flows", json={"name": "S2无参", "description": "", "dsl": dsl}, headers=_auth(token))
    flow_id = f.json()["id"]

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text

    runs = client.get("/api/runs?source=debug&limit=10", headers=_auth(token)).json()["items"]
    my = [x for x in runs if x["flow_id"] == flow_id]
    assert my
    detail = client.get(f"/api/runs/{my[0]['id']}", headers=_auth(token)).json()
    assert detail["request_params_masked"] is None
    assert detail["has_detail"] is True
    assert detail["output_preview"]["total"] == 2


def test_historical_run_has_detail_false(client, external_db, tmp_path):
    """历史数据（无快照字段）→ 快照字段 null + has_detail=false（前端显示「该版本未记录详情」）。"""
    token = _login(client)
    # 直接用 ORM 插入一条旧式 FlowRun（模拟快照字段上线前落库的数据）
    from app.db import SessionLocal
    from app.models import Flow, FlowRun

    with SessionLocal() as db:
        flow = Flow(name="旧流程", dsl={"nodes": [], "edges": []})
        db.add(flow)
        db.flush()
        old = FlowRun(
            flow_id=flow.id,
            version="v1",
            source="open",
            status="ok",
            duration_ms=12,
            params_keys=["city"],
            # 无 params / output / 快照字段 → 老数据
        )
        db.add(old)
        db.commit()
        old_id = old.id

    detail = client.get(f"/api/runs/{old_id}", headers=_auth(token)).json()
    assert detail["has_detail"] is False
    assert detail["request_params_masked"] is None
    assert detail["output_preview"] is None
    assert detail["duration_ms"] == 12
    assert detail["status"] == "ok"
    assert detail["started_at"] == detail["created_at"]
    # 列表接口兼容：flow_name 附加字段（老流程同样返回）
    runs = client.get("/api/runs?limit=10", headers=_auth(token)).json()["items"]
    my = [x for x in runs if x["id"] == old_id]
    assert my and "flow_name" in my[0]


def test_list_runs_flow_name(client):
    """列表行附带 flow_name，供监控页最近运行列表展示。"""
    token = _login(client)
    runs = client.get("/api/runs?limit=10", headers=_auth(token)).json()["items"]
    assert isinstance(runs, list)
    for r_ in runs:
        assert "flow_name" in r_
