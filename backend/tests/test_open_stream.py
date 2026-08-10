"""I5 开放端口流式输出（stream=1）+ 行数上限截断：集成测试。

覆盖：
- stream 响应结构（Transfer-Encoding: chunked、result/meta 形状、total/truncated/truncated_at）
- truncated 边界：正好 / 超过 MAX_STREAM_ROWS
- stream 与 page/page_size 互斥（同时传 400，POST/GET 双路径）
- 默认行为回归：不带 stream 响应与旧版一致
- CSV 导出同受行数上限截断保护（响应头 meta 提示）
- 大结果冒烟：>1 万行（默认上限）调用 stream 验证截断

流程用 W8 示例数据（mock）模式构造，无需外部数据库。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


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


def _make_mock_dsl(n: int) -> dict:
    """sql_source（mock 模式，生成 n 行确定性假数据，不连库）→ 输出。"""
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "大结果",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT 1",
                    "mock_rows": n,
                    "mock_columns": [
                        {"name": "id", "type": "number"},
                        {"name": "name", "type": "string"},
                    ],
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup(client, n: int) -> tuple[int, str]:
    """建流程（mock n 行）+ 发布 v1。返回 (flow_id, token)。"""
    token = _login(client)
    headers = _auth(token)
    r = client.post(
        "/api/flows", json={"name": f"大结果{n}", "dsl": _make_mock_dsl(n)}, headers=headers
    )
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    return flow_id, token


# ---------- stream 响应结构 ----------

def test_stream_basic_structure(client):
    """stream=1：Transfer-Encoding: chunked，result/meta 形状与默认一致，meta 含 total/truncated。"""
    flow_id, token = _setup(client, 50)
    h = _auth(token)
    r = client.post(f"/api/open/{flow_id}/v1?stream=1", json={}, headers=h)
    assert r.status_code == 200, r.text
    # 流式响应：httpx/TestClient 解码时会吞掉 hop-by-hop 的 transfer-encoding 头，
    # 以「无 Content-Length」为流式信号（真实 wire 上的 Transfer-Encoding: chunked
    # 由 uvicorn 设置，冒烟脚本 curl -i 已验证）
    assert "content-length" not in r.headers
    assert r.headers.get("x-ratelimit-remaining") is not None

    body = r.json()
    assert body["meta"]["flow_id"] == flow_id
    assert body["meta"]["version"] == "v1"
    assert body["meta"]["duration_ms"] >= 0
    assert body["meta"]["total"] == 50
    assert body["meta"]["truncated"] is False
    assert "truncated_at" not in body["meta"]
    # N4：流式路径同样回显 run_id/recorded
    assert isinstance(body["meta"]["run_id"], int)
    assert body["meta"]["recorded"] is True
    assert body["result"]["count"] == 50
    assert len(body["result"]["records"]) == 50
    assert body["result"]["records"][0]["name"].startswith("name_")

    # GET 同样支持 stream=1
    r2 = client.get(f"/api/open/{flow_id}/v1?stream=1", headers=h)
    assert r2.status_code == 200, r2.text
    assert "content-length" not in r2.headers
    assert r2.json()["meta"]["total"] == 50
    assert r2.json()["result"]["count"] == 50


def test_stream_non_list_output(client):
    """stream=1 但输出不是列表（chart 等）：退化为单块 JSON，仍 chunked，形状不变。"""
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["k"], "rows": [{"k": "v"}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    token = _login(client)
    headers = _auth(token)
    r = client.post("/api/flows", json={"name": "常量流", "dsl": dsl}, headers=headers)
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)

    r = client.get(f"/api/open/{flow_id}/v1?stream=1", headers=headers)
    assert r.status_code == 200, r.text
    assert "content-length" not in r.headers
    assert r.json()["result"]["count"] == 1


# ---------- truncated 边界 ----------

def test_stream_exact_boundary(client, monkeypatch):
    """正好 MAX_STREAM_ROWS 行：不截断，全量返回。"""
    import app.routers.open as open_router

    monkeypatch.setattr(open_router, "_MAX_STREAM_ROWS", 50)
    flow_id, token = _setup(client, 50)
    r = client.get(f"/api/open/{flow_id}/v1?stream=1", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 50
    assert body["meta"]["truncated"] is False
    assert "truncated_at" not in body["meta"]
    assert body["result"]["count"] == 50


def test_stream_over_limit(client, monkeypatch):
    """超过 MAX_STREAM_ROWS：只回前 N 行，meta truncated=true + truncated_at 行数。"""
    import app.routers.open as open_router

    monkeypatch.setattr(open_router, "_MAX_STREAM_ROWS", 50)
    flow_id, token = _setup(client, 120)
    r = client.post(f"/api/open/{flow_id}/v1?stream=1", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 120
    assert body["meta"]["truncated"] is True
    assert body["meta"]["truncated_at"] == 50
    assert body["result"]["count"] == 50
    assert len(body["result"]["records"]) == 50


def test_stream_big_default_limit_smoke(client):
    """冒烟：默认上限（1 万行）下构造 >1 万行结果，stream 调用验证截断。"""
    flow_id, token = _setup(client, 10005)
    r = client.get(f"/api/open/{flow_id}/v1?stream=1", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 10005
    assert body["meta"]["truncated"] is True
    assert body["meta"]["truncated_at"] == 10000
    assert body["result"]["count"] == 10000
    assert len(body["result"]["records"]) == 10000
    # 截断后仍可 JSON 解析（流式拼接完整）


# ---------- stream 与分页互斥 ----------

@pytest.mark.parametrize("qs", ["stream=1&page=1", "stream=1&page_size=10", "stream=1&page=2&page_size=5"])
def test_stream_page_mutually_exclusive_post(client, qs):
    flow_id, token = _setup(client, 10)
    r = client.post(f"/api/open/{flow_id}/v1?{qs}", json={}, headers=_auth(token))
    assert r.status_code == 400, r.text
    assert "互斥" in r.json()["detail"]


@pytest.mark.parametrize("qs", ["stream=1&page=1", "stream=1&page_size=10"])
def test_stream_page_mutually_exclusive_get(client, qs):
    flow_id, token = _setup(client, 10)
    r = client.get(f"/api/open/{flow_id}/v1?{qs}", headers=_auth(token))
    assert r.status_code == 400, r.text
    assert "互斥" in r.json()["detail"]


def test_pagination_still_works_without_stream(client):
    """不带 stream 时分页行为不变（互斥检查只拦 stream+page 组合）。"""
    flow_id, token = _setup(client, 10)
    r = client.get(f"/api/open/{flow_id}/v1?page=2&page_size=4", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["total"] == 10
    assert body["meta"]["page"] == 2
    assert body["result"]["count"] == 4


# ---------- 默认行为回归 ----------

def test_default_behavior_unchanged(client):
    """不带 stream：响应与旧版一致（无 total/truncated 字段，全量返回）。"""
    flow_id, token = _setup(client, 30)
    r = client.get(f"/api/open/{flow_id}/v1", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.headers.get("content-type", "").startswith("application/json")
    body = r.json()
    assert body["result"]["count"] == 30
    assert "total" not in body["meta"]
    assert "truncated" not in body["meta"]


# ---------- CSV 导出截断保护 ----------

def test_csv_truncation_headers(client, monkeypatch):
    """format=csv 超限：只导出前 N 行，响应头透出 total/truncated/truncated_at 提示。"""
    import app.routers.open as open_router

    monkeypatch.setattr(open_router, "_MAX_STREAM_ROWS", 50)
    flow_id, token = _setup(client, 120)
    r = client.get(f"/api/open/{flow_id}/v1?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers.get("x-datasail-truncated") == "true"
    assert r.headers.get("x-datasail-total") == "120"
    assert r.headers.get("x-datasail-truncated-at") == "50"
    lines = r.text.lstrip("\ufeff").strip().splitlines()
    assert len(lines) == 51  # 表头 + 50 行


def test_csv_small_not_truncated(client):
    """小结果 CSV：不截断、不带截断提示头（行为与旧版一致）。"""
    flow_id, token = _setup(client, 5)
    r = client.get(f"/api/open/{flow_id}/v1?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert "x-datasail-truncated" not in r.headers
    lines = r.text.lstrip("\ufeff").strip().splitlines()
    assert len(lines) == 6  # 表头 + 5 行


# ---------- OpenAPI 文档 ----------

def test_openapi_doc_has_stream_param(client):
    """openapi.json 文档声明 stream 查询参数（调试台表单/Postman 可见）。"""
    flow_id, token = _setup(client, 5)
    r = client.get(f"/api/open/{flow_id}/v1/openapi.json", headers=_auth(token))
    assert r.status_code == 200, r.text
    names = {p["name"] for p in r.json()["paths"][f"/api/open/{flow_id}/v1"]["get"]["parameters"]}
    assert "stream" in names
    meta_props = r.json()["components"]["schemas"]["OpenResponse"]["properties"]["meta"]["properties"]
    assert {"total", "truncated", "truncated_at"} <= set(meta_props)
