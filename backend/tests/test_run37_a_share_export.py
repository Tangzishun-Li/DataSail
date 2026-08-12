"""Run37-A 分享运行导出：POST /share/{token}/run?format=csv|xlsx。

覆盖验收点：
- ?format=csv → utf-8-sig BOM + 表头 + 数据行，Content-Disposition flow_{flow_id}_{run_id}.csv，
  X-DataSail-Run-Id 响应头；参数照常渲染进 SQL
- ?format=xlsx → openpyxl 读回：单 sheet「结果」、表头加粗、中文/数值正常
- 访问码：不带/带错 → 401，带对 → 200（与 JSON 运行同权限语义）
- 非法 format → 422；无效 token → 404（执行前拦截）
- 导出调用同样落运行历史（source=share）+ 审计 success
- 非表格输出（图表节点）→ format 忽略，回退标准 JSON 响应
- 不带 format 时行为与 Run35-B 完全一致（JSON 结果）
"""
from __future__ import annotations

import io
import sqlite3

import pytest
from fastapi.testclient import TestClient

RESPONSE_KEYS = {"output", "count", "duration_ms", "warnings", "error"}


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


def _flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "s1",
                "type": "start",
                "label": "开始",
                "config": {
                    "params": [
                        {"name": "city", "type": "string", "required": True, "default": None, "description": "城市"},
                        {"name": "min_amount", "type": "float", "required": False, "default": 0, "description": "最低金额"},
                    ]
                },
            },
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
        "edges": [
            {"id": "e1", "source": "s1", "target": "n1"},
            {"id": "e2", "source": "n1", "target": "n2"},
        ],
    }


def _no_output_flow_dsl() -> dict:
    """无输出节点的流程：最终输出 None（非记录列表），验证 format 忽略回退 JSON。"""
    return {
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


def _setup(client, external_db, dsl=None) -> tuple[str, int]:
    """登录 + 数据源 + 流程 + 发布 + 分享。返回 (share_token, flow_id)。"""
    token = _login(client)
    headers = _auth(token)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=headers,
    )
    r = client.post(
        "/api/flows",
        json={"name": "分享导出流程", "dsl": dsl if dsl is not None else _flow_dsl()},
        headers=headers,
    )
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    r = client.post(f"/api/flows/{flow_id}/share", headers=headers)
    return r.json()["token"], flow_id


def _export(client, token: str, fmt: str, body: dict | None = None):
    return client.post(f"/share/{token}/run?format={fmt}", json=body if body is not None else {})


# ---------- CSV 导出 ----------


def test_export_csv(client, external_db):
    share_token, flow_id = _setup(client, external_db)
    r = _export(
        client, share_token, "csv", {"params": {"city": "Beijing", "min_amount": 500}}
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    cd = r.headers["content-disposition"]
    assert f'filename="flow_{flow_id}_' in cd and cd.endswith('.csv"')
    assert int(r.headers["x-datasail-run-id"]) > 0

    raw = r.content
    assert raw.startswith(b"\xef\xbb\xbf")  # utf-8-sig BOM（Excel 中文兼容）
    lines = [ln for ln in raw.decode("utf-8-sig").split("\r\n") if ln]
    assert lines[0] == "customerName,total"
    assert lines[1] == "Alice,1200.0"
    assert lines[2] == "Carol,880.0"


# ---------- xlsx 导出 ----------


def test_export_xlsx(client, external_db):
    share_token, flow_id = _setup(client, external_db)
    r = _export(
        client, share_token, "xlsx", {"params": {"city": "Shanghai", "min_amount": 0}}
    )
    assert r.status_code == 200, r.text
    assert (
        r.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    cd = r.headers["content-disposition"]
    assert f'filename="flow_{flow_id}_' in cd and cd.endswith('.xlsx"')
    assert int(r.headers["x-datasail-run-id"]) > 0

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["结果"]
    ws = wb["结果"]
    assert [c.value for c in ws[1]] == ["customerName", "total"]
    assert all(c.font.bold for c in ws[1])  # 表头加粗
    assert ws.max_row == 2  # 表头 + Bob 1 行
    assert ws["A2"].value == "Bob"
    assert ws["B2"].value == 300.0


# ---------- 权限语义：访问码 / token / format 校验 ----------


def test_export_access_code_gate(client, external_db):
    """设了访问码的分享：不带/带错 code → 401；带对 → 200（与 JSON 运行同一闸门）。"""
    _, flow_id = _setup(client, external_db)
    token = _login(client)
    r = client.post(f"/api/flows/{flow_id}/share", json={"access_code": "s3cret"}, headers=_auth(token))
    share_token = r.json()["token"]

    assert _export(client, share_token, "csv", {"params": {"city": "Beijing", "min_amount": 0}}).status_code == 401
    assert _export(client, share_token, "xlsx", {"params": {"city": "Beijing", "min_amount": 0}, "code": "wrong"}).status_code == 401
    r = _export(client, share_token, "csv", {"params": {"city": "Beijing", "min_amount": 0}, "code": "s3cret"})
    assert r.status_code == 200, r.text
    assert r.content.startswith(b"\xef\xbb\xbf")


def test_export_invalid_token_404(client, external_db):
    r = _export(client, "not-a-real-token", "csv", {"params": {}})
    assert r.status_code == 404


def test_export_invalid_format_422(client, external_db):
    share_token, _ = _setup(client, external_db)
    r = _export(client, share_token, "pdf", {"params": {"city": "Beijing", "min_amount": 0}})
    assert r.status_code == 422
    assert "csv / xlsx" in r.json()["detail"]


# ---------- 运行历史 / 审计 / 语义保持 ----------


def test_export_recorded_and_audited(client, external_db):
    """导出调用同样落运行历史（source=share）+ 审计 share_run success。"""
    share_token, flow_id = _setup(client, external_db)
    r = _export(client, share_token, "xlsx", {"params": {"city": "Beijing", "min_amount": 100}})
    assert r.status_code == 200, r.text

    from app import db as db_module
    from app.models import AuditLog, FlowRun

    with db_module.SessionLocal() as db:
        runs = db.query(FlowRun).filter(FlowRun.flow_id == flow_id, FlowRun.source == "share").all()
        assert len(runs) == 1
        assert runs[0].status == "ok"
        assert runs[0].row_count == 3  # Alice/Carol/Dave
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "share_run")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert audit is not None
        assert audit.detail.get("status") == "success"
        assert audit.detail.get("flow_id") == flow_id


def test_export_non_table_output_falls_back_json(client, external_db):
    """无输出节点（最终输出 None，非记录列表）→ format 忽略，回退标准 JSON 响应（与开放端口同语义）。"""
    share_token, _ = _setup(client, external_db, dsl=_no_output_flow_dsl())
    r = _export(client, share_token, "csv", {"params": {}})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["output"] is None


def test_export_without_format_keeps_json(client, external_db):
    """不带 format → 行为与 Run35-B 完全一致（JSON 结果，无下载响应头）。"""
    share_token, _ = _setup(client, external_db)
    r = client.post(f"/share/{share_token}/run", json={"params": {"city": "Beijing", "min_amount": 500}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == RESPONSE_KEYS
    assert body["count"] == 2
    assert "content-disposition" not in r.headers
