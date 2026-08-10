"""Run 13 功能测试：Excel 数据源 / 测试用例集 / 节点着色 / 多输出 / 重试 / Webhook / 字段提取。

覆盖：
- parse_excel_bytes：xlsx / csv 解析（表头、类型推断、日期、sheet 选择）
- 引擎 node_status / node_durations / note 跳过 / 多输出收集
- 文件上传 / 预览 API
- 测试用例 CRUD + run-all 回归对比
- 定时任务失败重试（max_retries / retry_delay）
- Webhook 生成 / 触发 / 撤销
- 字段字典自动提取（SQL 正则扫描）
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine


# ============ 引擎：Excel 解析 ============

def _make_xlsx_bytes() -> bytes:
    """内存生成一个简单 xlsx（两 sheet：销售 / 库存）。"""
    import openpyxl

    buf = io.BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "销售"
    ws.append(["商品", "数量", "单价", "日期"])
    ws.append(["苹果", 10, 5.5, "2026-01-01"])
    ws.append(["香蕉", 20, 2.0, "2026-01-02"])
    ws2 = wb.create_sheet("库存")
    ws2.append(["商品", "库存量"])
    ws2.append(["苹果", 100])
    wb.save(buf)
    return buf.getvalue()


def test_parse_excel_xlsx_first_sheet():
    from app.engine.nodes import parse_excel_bytes

    df = parse_excel_bytes(_make_xlsx_bytes(), "数据.xlsx")
    assert df.row_count == 2
    assert [c.name for c in df.schema] == ["商品", "数量", "单价", "日期"]
    assert df.records[0]["商品"] == "苹果"
    assert df.records[0]["数量"] == 10
    assert df.records[1]["单价"] == 2.0


def test_parse_excel_xlsx_sheet_select():
    from app.engine.nodes import parse_excel_bytes

    df = parse_excel_bytes(_make_xlsx_bytes(), "数据.xlsx", sheet="库存")
    assert df.row_count == 1
    assert df.records[0]["库存量"] == 100


def test_parse_excel_csv():
    from app.engine.nodes import parse_excel_bytes

    text = "name,amount\nAlice,100\nBob,200.5\n"
    df = parse_excel_bytes(text.encode("utf-8"), "data.csv")
    assert df.row_count == 2
    assert df.records[1]["amount"] == 200.5
    assert df.records[0]["name"] == "Alice"


def test_parse_excel_no_header():
    from app.engine.nodes import parse_excel_bytes

    text = "1,2\n3,4\n"
    df = parse_excel_bytes(text.encode("utf-8"), "data.csv", has_header=False)
    assert [c.name for c in df.schema] == ["col0", "col1"]
    assert df.records[0]["col0"] == 1


def test_parse_excel_invalid_file():
    from app.engine.nodes import parse_excel_bytes

    with pytest.raises(RuntimeError):
        parse_excel_bytes(b"not an excel file", "bad.xlsx")


def test_parse_excel_unsupported_extension():
    from app.engine.nodes import parse_excel_bytes

    with pytest.raises(RuntimeError):
        parse_excel_bytes(b"{}", "data.json")


# ============ 引擎：node_status / note / 多输出 ============

def _simple_flow_with_outputs():
    from app.engine.dsl import Edge, Flow, Node

    return Flow(
        id=1,
        name="multi-output",
        nodes=[
            Node(id="n1", type="constant", label="常量", config={"fields": ["a"], "rows": [{"a": 1}, {"a": 2}]}),
            Node(id="n2", type="output", label="输出1", config={"fields": []}),
            Node(id="n3", type="output", label="输出2", config={"fields": [{"field": "a", "as": "val"}]}),
            Node(id="n4", type="note", label="便签", config={"text": "说明"}),
        ],
        edges=[
            Edge(id="e1", source="n1", target="n2"),
            Edge(id="e2", source="n1", target="n3"),
        ],
    )


def test_engine_node_status_and_multi_output():
    engine = Engine(lambda ds_id: None)
    result = engine.run(_simple_flow_with_outputs())
    assert result.error is None
    # 所有节点都执行成功（含 note）
    assert result.node_status == {"n1": "ok", "n2": "ok", "n3": "ok", "n4": "ok"}
    assert all(isinstance(v, int) for v in result.node_durations.values())
    # 多输出：两个输出节点都被收集
    assert set(result.outputs.keys()) == {"n2", "n3"}
    assert result.outputs["n2"]["count"] == 2
    assert result.outputs["n3"]["records"][0] == {"val": 1}


def test_engine_node_error_status():
    from app.engine.dsl import Edge, Flow, Node

    flow = Flow(
        id=1,
        name="fail",
        nodes=[
            Node(id="n1", type="constant", label="常量", config={"fields": ["a"], "rows": [{"a": 1}]}),
            Node(id="n2", type="transform", label="坏转换", config={"operation": "compute", "expressions": [{"as": "x", "expr": "1/0"}]}),
            Node(id="n3", type="output", label="输出", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2"), Edge(id="e2", source="n2", target="n3")],
    )
    engine = Engine(lambda ds_id: None)
    result = engine.run(flow)
    assert result.error is not None
    # n1 成功、n2 失败、n3 未执行
    assert result.node_status["n1"] == "ok"
    assert result.node_status["n2"] == "error"
    assert "n3" not in result.node_status
    assert "ZeroDivisionError" in result.node_errors["n2"]


def test_engine_excel_source_flow():
    from app.engine.dsl import Edge, Flow, Node

    flow = Flow(
        id=1,
        name="excel",
        nodes=[
            Node(id="n1", type="excel_source", label="Excel", config={"file_id": 7, "filename": "数据.xlsx"}),
            Node(id="n2", type="output", label="输出", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )
    engine = Engine(lambda ds_id: None, file_provider=lambda file_id: _make_xlsx_bytes())
    result = engine.run(flow)
    assert result.error is None, result.error
    assert result.outputs["n2"]["count"] == 2


def test_engine_excel_source_missing_file():
    from app.engine.dsl import Edge, Flow, Node

    flow = Flow(
        id=1,
        name="excel",
        nodes=[
            Node(id="n1", type="excel_source", label="Excel", config={}),
            Node(id="n2", type="output", label="输出", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n2")],
    )
    engine = Engine(lambda ds_id: None, file_provider=lambda file_id: _make_xlsx_bytes())
    result = engine.run(flow)
    assert result.error is not None
    assert "未选择文件" in result.error


def test_note_node_skipped_in_flow():
    """note 节点不参与数据流：连到输出节点也不影响输出内容。"""
    from app.engine.dsl import Edge, Flow, Node

    flow = Flow(
        id=1,
        name="note",
        nodes=[
            Node(id="n1", type="constant", label="常量", config={"fields": ["a"], "rows": [{"a": 1}]}),
            Node(id="n2", type="note", label="便签", config={"text": "hello"}),
            Node(id="n3", type="output", label="输出", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n3"), Edge(id="e2", source="n2", target="n3")],
    )
    engine = Engine(lambda ds_id: None)
    result = engine.run(flow)
    assert result.error is None
    assert result.outputs["n3"]["count"] == 1


# ============ API：文件上传 / 预览 ============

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


def _csv_bytes(text: str = "name,amount\nAlice,100\nBob,200.5\n") -> bytes:
    return text.encode("utf-8")


def test_upload_file_and_preview(client):
    token = _login(client)
    r = client.post(
        "/api/files",
        files={"file": ("数据.csv", _csv_bytes(), "text/csv")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["filename"] == "数据.csv"

    r2 = client.get(f"/api/files/{data['id']}/preview", headers=_auth(token))
    assert r2.status_code == 200
    body = r2.json()
    assert body["total"] == 2
    assert body["records"][0]["name"] == "Alice"


def test_upload_file_rejects_bad_extension(client):
    token = _login(client)
    r = client.post(
        "/api/files",
        files={"file": ("bad.exe", b"MZ", "application/octet-stream")},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_upload_file_rejects_corrupt_xlsx(client):
    token = _login(client)
    r = client.post(
        "/api/files",
        files={"file": ("bad.xlsx", b"not excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=_auth(token),
    )
    assert r.status_code == 422


def test_upload_excel_and_flow_run(client):
    token = _login(client)
    r = client.post(
        "/api/files",
        files={"file": ("销售.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    file_id = r.json()["id"]

    # 建流程：excel_source → 输出
    dsl = {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "销售.xlsx"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": [{"field": "商品"}, {"field": "数量"}]}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "Excel 流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"]["count"] == 2
    assert body["output"]["records"][0]["商品"] == "苹果"
    assert body["node_status"]["n1"] == "ok"
    # 多输出 meta 也在
    assert "n2" in body["outputs"]


# ============ API：测试用例集 ============

def _make_flow(client, token) -> int:
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_testcase_crud_and_regression(client):
    token = _login(client)
    flow_id = _make_flow(client, token)

    # 创建用例（期望输出 = 当前常量数据）
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": "基准用例", "params": {}, "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    case_id = r.json()["id"]

    # 列表
    r = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()) == 1

    # run-all：应通过
    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1 and body["passed"] == 1, body

    # 单个 run：也通过
    r = client.post(f"/api/testcases/{case_id}/run", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["pass"] is True

    # 修改 DSL 破坏输出 → 回归应失败
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 99, "b": 2}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.put(f"/api/flows/{flow_id}", json={"name": "回归流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 200

    r = client.post(f"/api/flows/{flow_id}/testcases/run-all", headers=_auth(token))
    body = r.json()
    assert body["passed"] == 0 and body["failed"] == 1, body
    assert "行数不一致" in body["results"][0]["detail"]

    # 删除用例
    r = client.delete(f"/api/testcases/{case_id}", headers=_auth(token))
    assert r.status_code == 204


def test_testcase_name_required(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    r = client.post(
        f"/api/flows/{flow_id}/testcases",
        json={"name": "", "params": {}},
        headers=_auth(token),
    )
    assert r.status_code == 422


# ============ API：定时任务失败重试 ============

def test_schedule_retry_on_failure(client, tmp_path):
    """失败的定时任务：max_retries>0 时不推进到下一周期，而是延迟重试。"""
    token = _login(client)
    # 造一个必然失败的流程（SQL 引用不存在的数据源）
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "重试流程", "dsl": dsl}, headers=_auth(token))
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))

    r = client.post(
        "/api/schedules",
        json={"name": "带重试", "flow_id": flow_id, "version": "v1", "cron": "* * * * *", "params": {}, "max_retries": 2, "retry_delay_minutes": 3},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    sched_id = r.json()["id"]

    # 立即运行（失败）→ 触发重试逻辑：next_run_at 应落在 3 分钟后而非下一分钟
    r = client.post(f"/api/schedules/{sched_id}/run", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "error"
    assert body["retrying"] is True

    # 查询任务：retries_used=1，next_run_at ≈ now+3min
    r = client.get("/api/schedules", headers=_auth(token))
    sched = next(s for s in r.json() if s["id"] == sched_id)
    assert sched["retries_used"] == 1
    assert sched["max_retries"] == 2

    # 改配置重试次数 → 计数重置
    r = client.patch(f"/api/schedules/{sched_id}", json={"max_retries": 1}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["retries_used"] == 0


# ============ API：Webhook ============

def test_webhook_generate_trigger_revoke(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))

    # 生成 webhook
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"]
    assert body["url"].startswith("/api/webhook/")

    # 公开触发（无鉴权）
    r = client.post(body["url"], json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output"]["count"] == 2
    # M2：成功响应带 run_id，前端「测试触发」可直达调用记录
    assert isinstance(data["run_id"], int)
    assert data["duration_ms"] >= 0

    # 运行历史 source=webhook
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["total"] >= 1

    # 状态查询（仅前缀）
    r = client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["token_prefix"] == body["token"][:8]

    # 撤销后触发 → 404
    r = client.delete(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 204
    r = client.post(body["url"], json={})
    assert r.status_code == 404


def test_webhook_requires_publish(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    r = client.post(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 400


# ============ API：字段字典自动提取 ============

def test_extract_fields_from_dsl(client):
    token = _login(client)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查订单", "config": {
                "datasource_id": 1,
                "sql": "SELECT user_id, SUM(amount) AS total, COUNT(*) AS cnt, name FROM orders WHERE status='PAID' GROUP BY user_id, name",
                "params": {},
            }},
            {"id": "n2", "type": "transform", "label": "转换", "config": {
                "operation": "compute",
                "expressions": [{"as": "gross", "expr": "amount * 2"}],
            }},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": [{"field": "user_id", "as": "userId"}]}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    r = client.post("/api/flows", json={"name": "字段提取", "dsl": dsl}, headers=_auth(token))
    flow_id = r.json()["id"]

    r = client.post(f"/api/flows/{flow_id}/extract-fields", headers=_auth(token))
    assert r.status_code == 200, r.text
    names = {f["name"] for f in r.json()["fields"]}
    assert "user_id" in names  # sql 字段
    assert "total" in names  # sql 别名
    assert "cnt" in names  # sql 别名（count(*)... 别名优先）
    assert "gross" in names  # 计算输出
    assert "userId" in names  # 输出字段
    # 来源标注
    srcs = {f["source"] for f in r.json()["fields"]}
    assert "sql 别名" in srcs and "计算输出" in srcs


# ============ 运行详情：params / node_durations 落库 ============

def test_run_detail_stores_params_and_durations(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {"x": 1}}, headers=_auth(token))
    assert r.status_code == 200

    r = client.get("/api/runs", headers=_auth(token))
    run_id = r.json()["items"][0]["id"]
    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    body = r.json()
    assert body["params"] == {"x": 1}
    assert body["node_durations"]  # 非空
    assert body["output"]["count"] == 2
    assert "n1" in body["node_outputs"]
