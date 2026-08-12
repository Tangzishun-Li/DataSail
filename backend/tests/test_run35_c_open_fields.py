"""Run35-C 开放端口 JSON 响应字段投影（?fields=列1,列2）。

覆盖：GET/POST 投影正确（含未知列忽略）、不传 fields 行为不变、
fields 不进入流程参数（剥离断言）、CSV/chart 不受影响、分页 meta 正确、
stream 路径同样投影。
"""
from __future__ import annotations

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
    """sql_source → output，输出字段别名 customerName / total（北京 3 行）。"""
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


def _make_chart_flow_dsl() -> dict:
    """sql_source → chart（bar，按 city 分组 sum amount）。"""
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


def _setup(client, external_db, dsl: dict, flow_name: str) -> tuple[str, int, str]:
    """登录 + 数据源 + 流程 + 发布 v1 + 创建 Key。返回 (raw_key, flow_id, token)。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post("/api/flows", json={"name": flow_name, "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    return r.json()["key"], flow_id, token


def _setup_customers(client, external_db):
    return _setup(client, external_db, _make_flow_dsl(), "客户查询")


# ---------- 投影正确性 ----------

def test_post_fields_projection(client, external_db):
    """POST + ?fields=customerName：records 仅保留指定列，count 不变。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1?fields=customerName",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"]["count"] == 3
    for rec in body["result"]["records"]:
        assert set(rec.keys()) == {"customerName"}
    assert body["result"]["records"][0]["customerName"] == "Alice"


def test_get_fields_projection(client, external_db):
    """GET + ?fields=total：只保留 total 列。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=total",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    records = r.json()["result"]["records"]
    assert len(records) == 3
    for rec in records:
        assert set(rec.keys()) == {"total"}
    assert records[0]["total"] == 1200.0


def test_fields_unknown_ignored(client, external_db):
    """fields 含未知列名：忽略不报错，已知列正常投影。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=customerName,no_such_col",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    for rec in r.json()["result"]["records"]:
        assert set(rec.keys()) == {"customerName"}


def test_fields_all_unknown_returns_empty_rows(client, external_db):
    """fields 全部未知：记录投影为空 dict，仍 200 不报错。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=ghost",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"]["count"] == 3
    assert all(rec == {} for rec in body["result"]["records"])


def test_fields_whitespace_and_order(client, external_db):
    """逗号分隔去空白：' total , customerName ' 按声明顺序投影。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=%20total%20%2C%20customerName%20",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    rec = r.json()["result"]["records"][0]
    assert list(rec.keys()) == ["total", "customerName"]


def test_fields_empty_value_backward_compat(client, external_db):
    """fields= 空值：等同不传，返回全量列。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    rec = r.json()["result"]["records"][0]
    assert set(rec.keys()) == {"customerName", "total"}


def test_no_fields_backward_compat(client, external_db):
    """不带 fields：响应与旧版完全一致（全量列，无额外 meta 字段）。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"]["count"] == 3
    rec = body["result"]["records"][0]
    assert set(rec.keys()) == {"customerName", "total"}
    assert "fields" not in body["meta"]


# ---------- fields 不进入流程参数（剥离断言） ----------

def test_fields_not_in_flow_params_get(client, external_db):
    """GET：fields 从 query 剥离，不进入流程参数（params_keys 无 fields）。"""
    raw_key, flow_id, token = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=customerName",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    runs = client.get(
        f"/api/runs?source=open&flow_id={flow_id}&limit=1", headers=_auth(token)
    ).json()["items"]
    assert runs and runs[0]["params_keys"] == ["city", "min_amount"]


def test_fields_not_in_flow_params_post(client, external_db):
    """POST：query 上的 fields 不进请求体参数（params_keys 无 fields）。"""
    raw_key, flow_id, token = _setup_customers(client, external_db)
    r = client.post(
        f"/api/open/{flow_id}/v1?fields=customerName",
        json={"city": "Beijing", "min_amount": 100},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    runs = client.get(
        f"/api/runs?source=open&flow_id={flow_id}&limit=1", headers=_auth(token)
    ).json()["items"]
    assert runs and runs[0]["params_keys"] == ["city", "min_amount"]


# ---------- CSV / chart 不受影响 ----------

def test_fields_csv_unaffected(client, external_db):
    """fields + format=csv：CSV 仍按输出字段出全量列（列裁剪逻辑保持不变）。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=customerName&format=csv",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    lines = r.text.lstrip("\ufeff").strip().splitlines()
    assert lines[0] == "customerName,total"
    assert len(lines) == 4  # 表头 + 3 行
    assert "Alice" in lines[1] and "1200.0" in lines[1]


def test_fields_chart_unaffected(client, external_db):
    """fields + format=chart：chart 配置非记录形状，原样返回。"""
    raw_key, flow_id, _ = _setup(client, external_db, _make_chart_flow_dsl(), "城市图表")
    r = client.get(
        f"/api/open/{flow_id}/v1?format=chart&fields=type",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    chart = r.json()["result"]
    assert chart["type"] == "bar"
    assert chart["x_values"] == ["Beijing", "Shanghai"]
    assert chart["series"][0]["values"] == [2230.0, 300.0]


# ---------- 分页 meta ----------

def test_fields_pagination_meta(client, external_db):
    """fields + page/page_size：meta total 为全量行数（投影不改行数），records 已投影。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=customerName&page=1&page_size=1",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 3
    assert body["meta"]["page"] == 1
    assert body["meta"]["page_size"] == 1
    assert body["result"]["count"] == 1
    assert set(body["result"]["records"][0].keys()) == {"customerName"}

    r2 = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=customerName&page=2&page_size=2",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    body2 = r2.json()
    assert body2["meta"]["total"] == 3
    assert body2["result"]["count"] == 1  # 第 2 页剩 1 条
    assert set(body2["result"]["records"][0].keys()) == {"customerName"}


# ---------- stream 路径同样投影 ----------

def test_fields_stream_projection(client, external_db):
    """fields + stream=1：流式行同样裁剪列，meta total 保持全量。"""
    raw_key, flow_id, _ = _setup_customers(client, external_db)
    r = client.get(
        f"/api/open/{flow_id}/v1?city=Beijing&min_amount=100&fields=customerName&stream=1",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 3
    assert body["meta"]["truncated"] is False
    assert body["result"]["count"] == 3
    for rec in body["result"]["records"]:
        assert set(rec.keys()) == {"customerName"}
