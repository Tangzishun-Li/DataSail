"""开放端口增强集成测试：GET 调用 / 分页 / CSV 导出 / 运行历史。

前置：登录 JWT → 建数据源(SQLite 模拟外部库) → 建流程 → 发布 v1 → 创建 Key → 调开放端口。
"""
from __future__ import annotations

import io
import sqlite3

import pytest
from fastapi.testclient import TestClient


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
        INSERT INTO customers VALUES (4, 'Dave', 150.0, 'Beijing');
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


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}",
                    "params": {"city": "input.city", "min_amount": "input.min_amount"},
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup(client, external_db) -> tuple[str, int, str]:
    """登录 + 数据源 + 流程 + 发布 v1 + 创建 Key。返回 (raw_key, flow_id, token)。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    return r.json()["key"], flow_id, token


# ---------- GET 调用 ----------

def test_get_open_with_query_params(client, external_db):
    """GET：query string 即流程参数；数字自动转 int。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=500",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["count"] == 2  # Alice 1200 / Carol 880
    assert result["records"][0]["customerName"] == "Alice"


def test_get_open_json_values(client, external_db):
    """GET：JSON 可解析的值自动转类型（数组/布尔）。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    # min_amount=1200 用 JSON 数字写法，city 用字符串
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=1200",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200
    assert r.json()["result"]["count"] == 1

    # 数组写法（虽然本流程不用，验证解析不炸）
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&ids=[\"1\",\"2\"]",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200


def test_get_open_missing_key(client, external_db):
    r = client.get("/api/open/1/v1?city=Beijing")
    assert r.status_code == 401


# ---------- 分页 ----------

def test_pagination_post(client, external_db):
    """POST + ?page=&page_size=：meta 返回 total/page/page_size，count 为当页条数。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1?page=1&page_size=1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 3  # Alice/Carol/Dave
    assert body["meta"]["page"] == 1
    assert body["meta"]["page_size"] == 1
    assert body["result"]["count"] == 1

    r2 = client.post(
        f"/api/open/{flow_id}/v1?page=2&page_size=2",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    body2 = r2.json()
    assert body2["result"]["count"] == 1  # 3 条中第 2 页剩 1 条
    assert body2["meta"]["total"] == 3


def test_pagination_get(client, external_db):
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&page=1&page_size=2",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["meta"]["total"] == 3
    assert body["result"]["count"] == 2


def test_pagination_absent_backward_compat(client, external_db):
    """不带分页参数时响应结构与旧版一致（无 total/page 字段）。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    body = r.json()
    assert body["result"]["count"] == 3
    assert "total" not in body["meta"]


# ---------- CSV 导出 ----------

def test_csv_via_accept_header(client, external_db):
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}", "Accept": "text/csv"},
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    # N4：CSV 体无法带 JSON meta，run_id 走响应头
    assert int(r.headers["x-datasail-run-id"]) > 0
    assert r.headers["x-datasail-recorded"] == "true"
    text = r.text
    assert text.startswith("\ufeff")  # BOM，Excel 打开中文不乱码
    lines = text.lstrip("\ufeff").strip().splitlines()
    assert lines[0] == "customerName,total"
    assert len(lines) == 4  # 表头 + 3 行


def test_csv_via_format_param(client, external_db):
    raw_key, flow_id, _ = _setup(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&format=csv",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "Alice" in r.text


def test_csv_escapes_comma_and_quotes(client, external_db):
    """CSV 特殊字符转义（逗号/引号字段）。"""
    raw_key, flow_id, token = _setup(client, external_db)
    headers = _auth(token)
    ds = client.get("/api/datasources", headers=headers).json()[0]

    conn = sqlite3.connect(ds["options"]["path"])
    conn.execute("INSERT INTO customers VALUES (9, 'Wei, \"Q\"', 77.0, 'Beijing')")
    conn.commit()
    conn.close()

    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=70&format=csv",
        headers=headers,
    )
    assert r.status_code == 200
    text = r.text.lstrip("\ufeff")
    assert '"Wei, ""Q"""' in text


# ---------- xlsx 导出（Run37-A） ----------


def test_xlsx_via_format_param(client, external_db):
    """?format=xlsx → 合法 xlsx 下载：单 sheet「结果」、表头加粗、中文数据、run_id 响应头。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    auth = {"Authorization": f"Bearer {raw_key}"}
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&format=xlsx",
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert (
        r.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert 'filename="flow_{}_v1.xlsx"'.format(flow_id) in r.headers["content-disposition"]
    # N4：与 csv 同一套响应头（二进制体无法带 JSON meta）
    assert int(r.headers["x-datasail-run-id"]) > 0
    assert r.headers["x-datasail-recorded"] == "true"

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["结果"]
    ws = wb["结果"]
    assert [c.value for c in ws[1]] == ["customerName", "total"]
    assert all(c.font.bold for c in ws[1])
    # Beijing & amount>=100：Alice/Carol/Dave 3 行，中文无关但金额为数值类型
    assert ws.max_row == 4
    assert ws["A2"].value == "Alice"
    assert ws["B2"].value == 1200.0


def test_xlsx_via_post(client, external_db):
    """POST + ?format=xlsx 同样生效（导出按钮走 POST 参数体更稳妥）。"""
    raw_key, flow_id, _ = _setup(client, external_db)
    auth = {"Authorization": f"Bearer {raw_key}"}
    r = client.post(
        f"/api/open/{flow_id}/v1?format=xlsx",
        json={"city": "Shanghai", "min_amount": 0},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(r.content))
    assert wb["结果"]["A2"].value == "Bob"


def test_xlsx_non_table_output_falls_back_json(client):
    """无输出节点（最终输出 None，非记录列表）→ format=xlsx 被忽略 → 标准 JSON 响应（与 csv 同语义）。"""
    token = _login(client)
    headers = _auth(token)
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["value"], "rows": [{"value": 42}]},
            },
        ],
        "edges": [],
    }
    r = client.post("/api/flows", json={"name": "无输出流程", "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "无输出key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    r = client.post(
        f"/api/open/{flow_id}/v1?format=xlsx",
        json={},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/json")


def test_xlsx_truncated_headers(client):
    """超 MAX_STREAM_ROWS 截断：xlsx 与 csv 同一组响应头提示（X-DataSail-Truncated）。"""
    token = _login(client)
    headers = _auth(token)
    # mock 1 万行常量输出（小于引擎 5 万行上限，超过开放端口 1 万导出上限）
    rows = [{"id": i, "v": f"行{i}"} for i in range(10_001)]
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["id", "v"], "rows": rows},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "大流程", "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "大key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    r = client.get(
        f"/api/open/{flow_id}/v1?format=xlsx",
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.headers["x-datasail-truncated"] == "true"
    assert r.headers["x-datasail-total"] == "10001"

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(r.content))
    assert wb["结果"].max_row == 10_001  # 表头 + 1 万行截断


# ---------- 运行历史 ----------

def test_runs_recorded_and_listed(client, external_db):
    raw_key, flow_id, token = _setup(client, external_db)
    # 一次成功 POST + 一次成功 GET
    client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    # 一次失败调用（缺参数 → 执行错误 400）
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 400, r.text

    runs = client.get("/api/runs", headers=_auth(token)).json()
    assert runs["total"] >= 3
    items = runs["items"]
    assert all(it["flow_id"] == flow_id for it in items)
    assert items[0]["source"] == "open"
    statuses = {it["status"] for it in items[:3]}
    assert "ok" in statuses and "error" in statuses

    # 按流程过滤
    r = client.get(f"/api/runs?flow_id={flow_id}&limit=5", headers=_auth(token))
    assert r.json()["total"] >= 3

    # 详情
    r = client.get(f"/api/runs/{items[0]['id']}", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] in ("ok", "error")


def test_runs_requires_login(client, external_db):
    r = client.get("/api/runs")
    assert r.status_code == 401


def test_open_response_run_id_matches_runs_list(client, external_db):
    """N4：成功响应 meta 回显 run_id/recorded，且与运行历史最新一条一致。

    POST 与 GET 各触发一次，取响应中的 run_id 到 /api/runs 按 source+flow 核对。
    """
    raw_key, flow_id, token = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}
    headers = _auth(token)

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers=h,
    )
    assert r.status_code == 200, r.text
    meta = r.json()["meta"]
    assert "run_id" in meta
    assert isinstance(meta["run_id"], int)
    assert meta["recorded"] is True

    r2 = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100",
        headers=h,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["meta"]["recorded"] is True

    runs = client.get(
        f"/api/runs?source=open&flow_id={flow_id}&limit=5", headers=headers
    ).json()["items"]
    assert runs[0]["id"] == r2.json()["meta"]["run_id"]  # 最新一条 = 最后一次触发
    assert runs[1]["id"] == meta["run_id"]


def test_open_error_response_carries_run_id_header(client, external_db):
    """N4：执行失败（引擎 error，记录已落）响应头带 run_id，body 形状不变。"""
    raw_key, flow_id, token = _setup(client, external_db)
    h = {"Authorization": f"Bearer {raw_key}"}

    r = client.post(f"/api/open/{flow_id}/v1", json={}, headers=h)  # 缺参数 → 400
    assert r.status_code == 400, r.text
    assert r.json()["detail"]  # {"detail": ...} 形状保持
    run_id = int(r.headers["X-DataSail-Run-Id"])
    assert run_id > 0

    runs = client.get(
        f"/api/runs?source=open&status=error&flow_id={flow_id}&limit=1",
        headers=_auth(token),
    ).json()["items"]
    assert runs and runs[0]["id"] == run_id


def test_rate_limited_run_recorded(client, external_db):
    """限流拒绝也进运行历史，status=rate_limited。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "限流", "flow_id": flow_id, "rate_limit_per_minute": 1},
        headers=headers,
    )
    raw_key = r.json()["key"]
    h = {"Authorization": f"Bearer {raw_key}"}

    client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100}, headers=h)
    r2 = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing", "min_amount": 100}, headers=h)
    assert r2.status_code == 429
    # N4：限流记录同样落库（status=rate_limited），响应头回显 run_id
    rl_run_id = int(r2.headers["X-DataSail-Run-Id"])
    assert rl_run_id > 0

    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()
    assert runs["total"] >= 2
    assert any(it["status"] == "rate_limited" and it["id"] == rl_run_id for it in runs["items"])


def test_debug_run_recorded(client, external_db):
    """试运行写入历史（source=debug，含 node_outputs）。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "F", "dsl": _make_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]

    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"city": "Beijing", "min_amount": 100}},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    runs = client.get(f"/api/runs?flow_id={flow_id}&source=debug", headers=headers).json()
    assert runs["total"] >= 1
    detail = client.get(f"/api/runs/{runs['items'][0]['id']}", headers=headers).json()
    assert detail["source"] == "debug"
    assert detail["version"] == "draft"
    assert "n1" in detail["node_outputs"]
    assert detail["row_count"] == 3


def test_open_port_output_clean_of_float_noise(client):
    """P1-3：开放端口 /api/open 的 records 输出无浮点噪声（常量节点带噪声直构）。"""
    token = _login(client)
    headers = _auth(token)
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {
                    "fields": ["order_cnt", "amount"],
                    "rows": [
                        {"order_cnt": 10, "amount": 12779.609999999999},
                        {"order_cnt": 20, "amount": 28992.749999999996},
                    ],
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "噪声流程", "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "噪声key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    raw_key = r.json()["key"]

    r = client.get(f"/api/open/{flow_id}/v1", headers={"Authorization": f"Bearer {raw_key}"})
    assert r.status_code == 200, r.text
    records = r.json()["result"]["records"]
    assert records[0]["amount"] == 12779.61
    assert records[1]["amount"] == 28992.75
    assert all(str(v).find("999999") < 0 and str(v).find("999996") < 0 for rec in records for v in rec.values())


def test_delete_flow_with_runs_and_keys(client, external_db):
    """删除带运行历史 + 绑定 Key 的流程必须成功（级联清理，不能 500）。"""
    raw_key, flow_id, token = _setup(client, external_db)
    headers = _auth(token)
    # 制造运行历史：一次开放调用 + 一次试运行
    client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {"city": "Beijing", "min_amount": 100}},
        headers=headers,
    )
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()
    assert runs["total"] >= 2

    r = client.delete(f"/api/flows/{flow_id}", headers=headers)
    assert r.status_code == 204, r.text
    # H6 软删除：流程按 404 处理，运行历史与 Key 保留（可恢复，不级联清理）
    assert client.get(f"/api/flows/{flow_id}", headers=headers).status_code == 404
    assert client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()["total"] >= 2
    keys = client.get("/api/apikeys", headers=headers).json()
    assert any(k["flow_id"] == flow_id for k in keys)
    # 回收站可见；Key 调用开放端口 → 404（引用语义）
    trash = client.get("/api/flows?trash=1", headers=headers).json()
    assert any(f["id"] == flow_id for f in trash)
    assert client.get(f"/api/open/{flow_id}/v1", headers={"Authorization": f"Bearer {raw_key}"}).status_code == 404

    # 彻底删除：级联清理运行历史 + 绑定 Key（不可恢复）
    assert client.delete(f"/api/flows/{flow_id}/permanent", headers=headers).status_code == 204
    assert client.get(f"/api/runs?flow_id={flow_id}", headers=headers).json()["total"] == 0
    keys = client.get("/api/apikeys", headers=headers).json()
    assert all(k["flow_id"] != flow_id for k in keys)


# ---------- format=chart（B2：图表配置 JSON 导出） ----------

def _make_chart_flow_dsl() -> dict:
    """sql_source → 图表节点（按 city 分组 sum 金额）。"""
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers",
                    "params": {},
                },
            },
            {
                "id": "n2",
                "type": "chart",
                "label": "城市销售额",
                "config": {
                    "chart_type": "bar",
                    "x_field": "city",
                    "series": [{"field": "amount", "as": "total", "label": "销售额"}],
                    "aggregate": "sum",
                },
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup_chart_flow(client, external_db) -> tuple[str, int, str]:
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": "城市图表", "dsl": _make_chart_flow_dsl()}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "图表key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    return r.json()["key"], flow_id, token


def test_open_format_chart(client, external_db):
    """?format=chart：返回可直接渲染的 chart 配置 JSON（含聚合后的数值）。"""
    raw_key, flow_id, _ = _setup_chart_flow(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?format=chart",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    chart = body["result"]
    assert chart["type"] == "bar"
    assert chart["x"] == "city"
    assert chart["x_values"] == ["Beijing", "Shanghai"]
    assert chart["series"][0]["label"] == "销售额"
    assert chart["series"][0]["values"] == [2230.0, 300.0]  # 1200+880+150 / 300
    assert body["meta"]["format"] == "chart"
    assert body["meta"]["flow_id"] == flow_id
    assert body["meta"]["run_id"] > 0  # N4：chart 路径同样回显 run_id
    assert body["meta"]["recorded"] is True


def test_open_format_chart_debug_run_same_shape(client, external_db):
    """试运行 debug-run 与开放端口 format=chart 的聚合结果一致。"""
    raw_key, flow_id, token = _setup_chart_flow(client, external_db)
    headers = _auth(token)
    r = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    debug = r.json()
    assert debug["output"]["chart"]["type"] == "bar"
    assert debug["output"]["chart"]["series"][0]["values"] == [2230.0, 300.0]
    assert debug["node_outputs"]["n2"]["records"] == debug["output"]["records"]


def test_open_format_chart_on_plain_flow_422(client, external_db):
    """流程最终输出不是图表节点时，format=chart 返回 422 提示。"""
    raw_key, flow_id, _ = _setup(client, external_db)  # 普通 output 流程
    r = client.get(
        f"/api/open/{flow_id}/v1?format=chart&city=Beijing&min_amount=100",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 422
    assert "图表" in r.json()["detail"]


def test_open_format_chart_post(client, external_db):
    """POST 请求同样支持 format=chart query 参数。"""
    raw_key, flow_id, _ = _setup_chart_flow(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1?format=chart",
        json={},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["type"] == "bar"
