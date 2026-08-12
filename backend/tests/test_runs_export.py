"""I4 运行结果导出：GET /api/runs/{run_id}/export?format=csv|json。

覆盖：CSV（utf-8-sig BOM / 表头 / 中文 / 对象单元格 JSON 化 / meta 响应头）与
JSON（{records, meta}）两种格式、快照 complete 导全量、超 1 万行 truncated 只导预览
+ meta 截断标记与列统计、鉴权 401、可见性隔离 404、无快照 404、非法 format 422。
"""
from __future__ import annotations

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from app.runlog import DIFF_LIMIT, PREVIEW_ROWS, build_snapshot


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


def _constant_flow_dsl(rows: list[dict]) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"rows": rows}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_flow(client, token, dsl) -> int:
    r = client.post(
        "/api/flows",
        json={"name": "导出测试流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _debug_run(client, token, flow_id, dsl) -> dict:
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "导出测试流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _latest_run_id(client, token) -> int:
    runs = client.get("/api/runs", headers=_auth(token)).json()["items"]
    assert runs, "应有运行记录"
    return runs[0]["id"]


# ---------- CSV ----------


def test_export_csv_complete(client):
    """完整快照：BOM + 表头 + 全部数据行；meta 响应头 truncated=false。"""
    token = _login(client)
    rows = [{"id": 1, "name": "张三", "city": "杭州"}, {"id": 2, "name": "李四", "city": "上海"}]
    flow_id = _create_flow(client, token, _constant_flow_dsl(rows))
    _debug_run(client, token, flow_id, _constant_flow_dsl(rows))
    run_id = _latest_run_id(client, token)

    r = client.get(f"/api/runs/{run_id}/export?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert f'filename="run_{run_id}.csv"' in r.headers["content-disposition"]
    raw = r.content
    assert raw.startswith(b"\xef\xbb\xbf")  # utf-8-sig BOM（Excel 中文兼容）
    text = raw.decode("utf-8-sig")
    lines = [ln for ln in text.split("\r\n") if ln]
    assert lines[0] == "id,name,city"
    assert lines[1] == '1,张三,杭州'
    assert lines[2] == '2,李四,上海'

    meta = json.loads(r.headers["x-datasail-export-meta"])
    assert meta["truncated"] is False
    assert meta["row_count"] == 2
    assert meta["exported_rows"] == 2
    assert meta["columns"] == ["id", "name", "city"]
    assert meta["col_stats"]["id"]["max"] == 2


def test_export_csv_cell_types(client):
    """单元格编码：None → 空串；dict/list → JSON 文本（与开放端口导出同口径）。"""
    token = _login(client)
    rows = [{"id": 1, "tags": ["a", "b"], "extra": {"k": 1}, "note": None}]
    flow_id = _create_flow(client, token, _constant_flow_dsl(rows))
    _debug_run(client, token, flow_id, _constant_flow_dsl(rows))
    run_id = _latest_run_id(client, token)

    r = client.get(f"/api/runs/{run_id}/export?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    text = r.content.decode("utf-8-sig")
    lines = [ln for ln in text.split("\r\n") if ln]
    assert lines[0] == "id,tags,extra,note"
    # 用 csv 解析器回读数据行：dict/list 单元格是 JSON 文本，None 是空串
    parsed = next(csv.reader(io.StringIO(lines[1])))
    assert parsed[0] == "1"
    assert json.loads(parsed[1]) == ["a", "b"]
    assert json.loads(parsed[2]) == {"k": 1}
    assert parsed[3] == ""


# ---------- JSON ----------


def test_export_json_complete(client):
    """JSON：{records, meta} 结构，meta 含行数 / 列 / 统计，truncated=false。"""
    token = _login(client)
    rows = [{"id": 1, "name": "张三"}, {"id": 2, "name": "李四"}]
    flow_id = _create_flow(client, token, _constant_flow_dsl(rows))
    _debug_run(client, token, flow_id, _constant_flow_dsl(rows))
    run_id = _latest_run_id(client, token)

    r = client.get(f"/api/runs/{run_id}/export?format=json", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == {"records", "meta"}
    assert body["records"] == rows
    meta = body["meta"]
    assert meta["truncated"] is False
    assert meta["row_count"] == 2
    assert meta["exported_rows"] == 2
    assert meta["columns"] == ["id", "name"]
    assert meta["col_stats"]["name"]["min"] == "张三"
    assert meta["flow_id"] == flow_id
    assert meta["run_id"] == run_id
    assert meta["status"] == "ok"


# ---------- truncated（超 1 万行，仅预览行） ----------


def _insert_big_snapshot_run(client, token, flow_id) -> int:
    from app import db as db_module
    from app.models import FlowRun

    big = build_snapshot([{"id": i, "v": i * 2} for i in range(DIFF_LIMIT + 5)])
    assert big["complete"] is False
    with db_module.SessionLocal() as db:
        run = FlowRun(
            flow_id=flow_id, version="draft", source="debug", status="ok",
            row_count=DIFF_LIMIT + 5, result_snapshot=big,
        )
        db.add(run)
        db.commit()
        return run.id


def test_export_truncated_preview_only(client):
    """超 1 万行：只导出预览行，meta 附 truncated=true + 统计信息（UI 提示用）。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    run_id = _insert_big_snapshot_run(client, token, flow_id)

    r = client.get(f"/api/runs/{run_id}/export?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    text = r.content.decode("utf-8-sig")
    lines = [ln for ln in text.split("\r\n") if ln]
    assert len(lines) == PREVIEW_ROWS + 1  # 表头 + 预览行数
    meta = json.loads(r.headers["x-datasail-export-meta"])
    assert meta["truncated"] is True
    assert meta["row_count"] == DIFF_LIMIT + 5
    assert meta["exported_rows"] == PREVIEW_ROWS
    assert meta["col_stats"]["v"]["max"] == (DIFF_LIMIT + 4) * 2  # 统计覆盖全量

    r = client.get(f"/api/runs/{run_id}/export?format=json", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["records"]) == PREVIEW_ROWS
    jmeta = body["meta"]
    assert jmeta["truncated"] is True
    assert jmeta["row_count"] == DIFF_LIMIT + 5
    assert jmeta["col_stats"]["v"]["max"] == (DIFF_LIMIT + 4) * 2


# ---------- xlsx（Run37-A：openpyxl 单 sheet、表头加粗、单元格口径与 CSV 一致） ----------


def _read_xlsx(content: bytes):
    from openpyxl import load_workbook

    return load_workbook(io.BytesIO(content))


def test_export_xlsx_complete(client):
    """完整快照：单 sheet「结果」、表头加粗、中文正常、None→空、dict/list→JSON 文本；meta 响应头保留。"""
    token = _login(client)
    rows = [
        {"id": 1, "name": "张三", "tags": ["a", "b"], "extra": {"k": 1}, "note": None},
        {"id": 2, "name": "李四", "tags": [], "extra": None, "note": "有备注"},
    ]
    flow_id = _create_flow(client, token, _constant_flow_dsl(rows))
    _debug_run(client, token, flow_id, _constant_flow_dsl(rows))
    run_id = _latest_run_id(client, token)

    r = client.get(f"/api/runs/{run_id}/export?format=xlsx", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert (
        r.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert f'filename="flow_{flow_id}_{run_id}.xlsx"' in r.headers["content-disposition"]

    wb = _read_xlsx(r.content)
    assert wb.sheetnames == ["结果"]
    ws = wb["结果"]
    assert [c.value for c in ws[1]] == ["id", "name", "tags", "extra", "note"]
    assert all(c.font.bold for c in ws[1])  # 表头行加粗
    assert ws["A2"].value == 1
    assert ws["B2"].value == "张三"
    assert ws["C2"].value == json.dumps(["a", "b"], ensure_ascii=False)
    assert ws["D2"].value == json.dumps({"k": 1}, ensure_ascii=False)
    assert ws["E2"].value in (None, "")  # None → 空单元格（openpyxl 空串读回为 None）
    assert ws["B3"].value == "李四"
    assert ws["E3"].value == "有备注"

    meta = json.loads(r.headers["x-datasail-export-meta"])
    assert meta["truncated"] is False
    assert meta["row_count"] == 2
    assert meta["exported_rows"] == 2
    assert meta["columns"] == ["id", "name", "tags", "extra", "note"]


def test_export_xlsx_truncated_preview_only(client):
    """超 1 万行：xlsx 只导预览行，meta 响应头 truncated=true（与 csv 同口径）。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    run_id = _insert_big_snapshot_run(client, token, flow_id)

    r = client.get(f"/api/runs/{run_id}/export?format=xlsx", headers=_auth(token))
    assert r.status_code == 200, r.text
    wb = _read_xlsx(r.content)
    ws = wb["结果"]
    assert ws.max_row == PREVIEW_ROWS + 1  # 表头 + 预览行数
    meta = json.loads(r.headers["x-datasail-export-meta"])
    assert meta["truncated"] is True
    assert meta["row_count"] == DIFF_LIMIT + 5
    assert meta["exported_rows"] == PREVIEW_ROWS


def test_export_xlsx_invalid_format(client):
    """format 白名单：pdf 仍 422；xlsx 不再被拒。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}]))
    run_id = _latest_run_id(client, token)

    r = client.get(f"/api/runs/{run_id}/export?format=pdf", headers=_auth(token))
    assert r.status_code == 422


# ---------- 鉴权 / 可见性 / 边界 ----------


def test_export_requires_auth(client):
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}]))
    run_id = _latest_run_id(client, token)

    r = client.get(f"/api/runs/{run_id}/export?format=csv")
    assert r.status_code == 401


def test_export_permission_isolated(client):
    """普通用户导出他人流程的运行 → 404（与 diff 同口径的可见性校验）。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}]))

    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alice123", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "alice", "password": "alice123"})
    at = r.json()["access_token"]

    admin_runs = client.get("/api/runs", headers=_auth(token)).json()["items"]
    run_id = admin_runs[0]["id"]
    for fmt in ("csv", "json", "xlsx"):
        r = client.get(f"/api/runs/{run_id}/export?format={fmt}", headers=_auth(at))
        assert r.status_code == 404


def test_export_no_snapshot_404(client):
    """失败运行无快照 → 404 + 中文提示。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    bad_dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "查库",
                "config": {"datasource_id": 999, "sql": "SELECT 1"},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "导出测试流程", "description": "", "dsl": bad_dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    # K2：执行失败不再抛 400——200 返回 error 原文 + 节点级状态；无结果快照语义不变
    assert r.status_code == 200, r.text
    assert "数据源 #999 不存在" in r.json()["error"]

    runs = client.get("/api/runs", headers=_auth(token)).json()["items"]
    assert runs[0]["has_snapshot"] is False
    r = client.get(f"/api/runs/{runs[0]['id']}/export?format=csv", headers=_auth(token))
    assert r.status_code == 404
    assert "无结果快照" in r.json()["detail"]


def test_export_invalid_format_and_missing_run(client):
    token = _login(client)
    flow_id = _create_flow(client, token, _constant_flow_dsl([{"id": 1}]))
    _debug_run(client, token, flow_id, _constant_flow_dsl([{"id": 1}]))

    r = client.get(f"/api/runs/{_latest_run_id(client, token)}/export?format=pdf", headers=_auth(token))
    assert r.status_code == 422

    r = client.get("/api/runs/99999/export?format=csv", headers=_auth(token))
    assert r.status_code == 404
