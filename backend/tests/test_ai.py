"""E4 AI 辅助生成流程测试 + K2 试运行失败一键归因：mock httpx 响应（合法 DSL / 非法 SQL 被拒 / 未配置 501 / 回退重试）。

覆盖：
- 未配置 AI_API_KEY → 501 明确提示（explain-error 为 503）；
- 合法 DSL → 200，返回 flow_dsl / nodes_summary / edges_count / warnings；
- 非法 SQL（DELETE）→ 回退重试后仍非法 → 422 逐条可读；
- 首次非法、重试合法 → 200（证明回退重试生效）；
- markdown 围栏包裹的 JSON 也能解析；
- explain-error：正常返回结构（analysis/suggestions/node_id 回显）/ 无 Key 503 /
  非法 JSON 回退友好文案 / 上游 500 回退 / 结构不符回退 / 鉴权 401 / error 必填 422。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_api.py 同款隔离模式）。"""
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


# ---------- Fake httpx.Client（替换 app.routers.ai.Client） ----------

VALID_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {
            "id": "n2",
            "type": "sql_source",
            "label": "查订单",
            "config": {"datasource_id": 1, "sql": "SELECT product, amount FROM orders", "params": {}},
        },
        {
            "id": "n3",
            "type": "transform",
            "label": "聚合",
            "config": {
                "operation": "aggregate",
                "group_by": ["product"],
                "aggregations": [{"field": "amount", "func": "sum", "as": "total"}],
            },
        },
        {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
        {"id": "e3", "source": "n3", "target": "n4"},
    ],
}

BAD_SQL_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {
            "id": "n2",
            "type": "sql_source",
            "label": "危险查询",
            "config": {"datasource_id": 1, "sql": "DELETE FROM orders", "params": {}},
        },
        {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ],
}


class _FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def json(self):
        import json as _json

        return _json.loads(self.text)


class _FakeClient:
    """按顺序返回预设响应的假 Client；耗尽后重复最后一个。"""

    responses: list[_FakeResponse] = []
    calls: list[dict] = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url: str, **kwargs):
        _FakeClient.calls.append({"url": url, "headers": kwargs.get("headers"), "json": kwargs.get("json")})
        if len(_FakeClient.responses) <= 1:
            return _FakeClient.responses[0]
        return _FakeClient.responses.pop(0)


def _completion(content: str) -> str:
    import json as _json

    return _json.dumps({"choices": [{"message": {"content": content}}]})


@pytest.fixture(autouse=True)
def _fake_ai(monkeypatch):
    """默认注入假 httpx.Client，并启用 AI 配置（各测试按需改写 responses）。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "test-key")
    monkeypatch.setattr(settings, "ai_base_url", "http://fake-ai/v1")
    monkeypatch.setattr(settings, "ai_model", "fake-model")
    _FakeClient.responses = []
    _FakeClient.calls = []
    monkeypatch.setattr("app.routers.ai.Client", _FakeClient)


# ---------- 未配置 ----------

def test_generate_flow_unconfigured_501(client, monkeypatch):
    """未配置 AI_API_KEY → 501，detail 明确提示去 .env 配置。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "统计每个商品的月销量"}, headers=_auth(token))
    assert r.status_code == 501, r.text
    assert "AI 未配置" in r.json()["detail"]
    assert "AI_API_KEY" in r.json()["detail"]


def test_status_unconfigured(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    token = _login(client)
    r = client.get("/api/ai/status", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["enabled"] is False
    assert "AI_API_KEY" in r.json()["reason"]


# ---------- 合法 DSL ----------

def test_generate_flow_valid_dsl(client):
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(VALID_DSL)))]
    token = _login(client)
    r = client.post(
        "/api/ai/generate-flow",
        json={"prompt": "统计每个商品的月销量并排序", "flow_name": "商品月销量"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["flow_dsl"]["nodes"][0]["id"] == "n1"
    assert len(data["nodes_summary"]) == 4
    assert data["nodes_summary"][1] == {"name": "n2", "type": "sql_source", "label": "查订单"}
    assert data["edges_count"] == 3
    # 请求正确携带了 OpenAI 兼容载荷
    call = _FakeClient.calls[-1]
    assert call["url"] == "http://fake-ai/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "fake-model"
    assert call["json"]["messages"][0]["role"] == "system"
    assert "只允许单条只读 SELECT" in call["json"]["messages"][0]["content"]
    assert "流程名称：商品月销量" in call["json"]["messages"][1]["content"]


def test_generate_flow_fenced_json(client):
    """模型输出 markdown 围栏包裹的 JSON 也能解析。"""
    _FakeClient.responses = [_FakeResponse(200, _completion("```json\n" + _json_dumps(VALID_DSL) + "\n```"))]
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "统计商品销量"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["edges_count"] == 3


def test_generate_flow_warnings(client):
    """数据源未配置 / 缺输出节点 → warnings 提示，不阻塞。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        ],
        "edges": [],
    }
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(dsl)))]
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "常量数据"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    warnings = r.json()["warnings"]
    assert any("输出" in w for w in warnings)
    assert any("开始" in w for w in warnings)


# ---------- 非法 SQL 被拒 ----------

def test_generate_flow_invalid_sql_rejected_422(client):
    """非法 SQL（DELETE）→ 重试 1 次仍非法 → 422 逐条列出，且两次都调用了 AI。"""
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_json_dumps(BAD_SQL_DSL))),
        _FakeResponse(200, _completion(_json_dumps(BAD_SQL_DSL))),
    ]
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "删除订单"}, headers=_auth(token))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "SQL 非法" in detail
    assert "只允许 SELECT" in detail
    # 回退重试时把错误反馈给了模型
    assert len(_FakeClient.calls) == 2
    assert "只允许 SELECT" in _FakeClient.calls[1]["json"]["messages"][1]["content"]


def test_generate_flow_retry_then_valid(client):
    """首次非法、回退重试合法 → 200（回退重试生效）。"""
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_json_dumps(BAD_SQL_DSL))),
        _FakeResponse(200, _completion(_json_dumps(VALID_DSL))),
    ]
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "统计商品销量"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert len(_FakeClient.calls) == 2
    assert r.json()["edges_count"] == 3


def test_generate_flow_invalid_json_422(client):
    """AI 返回非 JSON → 422 逐条可读。"""
    _FakeClient.responses = [_FakeResponse(200, _completion("很抱歉，我不能生成"))]
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "随便"}, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "不是有效 JSON" in r.json()["detail"]


def test_generate_flow_ai_upstream_error_502(client):
    """AI 服务 500 → 502 且 detail 带状态码。"""
    _FakeClient.responses = [_FakeResponse(500, "boom")]
    token = _login(client)
    r = client.post("/api/ai/generate-flow", json={"prompt": "统计销量"}, headers=_auth(token))
    assert r.status_code == 502, r.text
    assert "500" in r.json()["detail"]


# ---------- K2：试运行失败一键归因（explain-error） ----------

EXPLAIN_OK = {
    "analysis": "SQL 中引用了不存在的字段 amount，聚合前字段已丢失。",
    "suggestions": ["检查 orders 表的实际字段名", "改用 SELECT * 先看表结构"],
}


def test_explain_error_valid(client):
    """正常路径：返回 {analysis, suggestions, node_id}，prompt 带 DSL 摘要 + 错误原文 + JSON 约束。"""
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(EXPLAIN_OK)))]
    token = _login(client)
    r = client.post(
        "/api/ai/explain-error",
        json={"flow_dsl": VALID_DSL, "error": "no such column: amount", "node_id": "n2"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["analysis"] == EXPLAIN_OK["analysis"]
    assert data["suggestions"] == EXPLAIN_OK["suggestions"]
    assert data["node_id"] == "n2"
    # prompt 组装：system 带 JSON 输出约束，user 带 DSL 摘要（含 SQL 与节点）+ 错误原文 + 节点提示
    call = _FakeClient.calls[-1]
    assert call["url"] == "http://fake-ai/v1/chat/completions"
    sys_msg = call["json"]["messages"][0]["content"]
    user_msg = call["json"]["messages"][1]["content"]
    assert '"analysis"' in sys_msg and "suggestions" in sys_msg
    assert "no such column: amount" in user_msg
    assert "（出错节点：n2）" in user_msg
    assert '"sql": "SELECT product, amount FROM orders"' in user_msg
    assert "查订单" in user_msg  # 节点 label 进摘要


def test_explain_error_no_node_id(client):
    """node_id 缺省：正常返回且 node_id 回显为 None，prompt 无节点提示。"""
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(EXPLAIN_OK)))]
    token = _login(client)
    r = client.post(
        "/api/ai/explain-error",
        json={"flow_dsl": VALID_DSL, "error": "boom"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["node_id"] is None
    assert "（出错节点" not in _FakeClient.calls[-1]["json"]["messages"][1]["content"]


def test_explain_error_unconfigured_503(client, monkeypatch):
    """未配置 AI_API_KEY → 503（本卡验收固定 503），detail 提示去 .env 配置。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    token = _login(client)
    r = client.post(
        "/api/ai/explain-error",
        json={"flow_dsl": VALID_DSL, "error": "boom"},
        headers=_auth(token),
    )
    assert r.status_code == 503, r.text
    assert "AI 未配置" in r.json()["detail"]
    assert "AI_API_KEY" in r.json()["detail"]


def test_explain_error_invalid_json_fallback(client):
    """LLM 返回非 JSON → 200 回退友好文案「AI 分析暂不可用」，不抛错。"""
    _FakeClient.responses = [_FakeResponse(200, _completion("抱歉，我无法分析这条错误"))]
    token = _login(client)
    r = client.post(
        "/api/ai/explain-error",
        json={"flow_dsl": VALID_DSL, "error": "boom", "node_id": "n2"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert "AI 分析暂不可用" in data["analysis"]
    assert data["suggestions"] == []
    assert data["node_id"] == "n2"


def test_explain_error_bad_shape_fallback(client):
    """LLM 返回合法 JSON 但结构不符：analysis 非字符串 → 回退；仅缺 suggestions 仍可用。"""
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_json_dumps({"analysis": 42, "suggestions": ["x"]}))),
        _FakeResponse(200, _completion(_json_dumps({"analysis": "只有分析没有建议"}))),
    ]
    token = _login(client)
    # analysis 非字符串 → 回退友好文案
    r1 = client.post("/api/ai/explain-error", json={"flow_dsl": VALID_DSL, "error": "e1"}, headers=_auth(token))
    assert r1.status_code == 200
    assert "AI 分析暂不可用" in r1.json()["analysis"]
    # 仅缺 suggestions → 分析仍可用，建议为空数组
    r2 = client.post("/api/ai/explain-error", json={"flow_dsl": VALID_DSL, "error": "e2"}, headers=_auth(token))
    assert r2.status_code == 200
    assert r2.json()["analysis"] == "只有分析没有建议"
    assert r2.json()["suggestions"] == []


def test_explain_error_upstream_error_fallback(client):
    """AI 服务 500 → 502 被拦截 → 200 回退友好文案（不把 502 抛给用户）。"""
    _FakeClient.responses = [_FakeResponse(500, "boom")]
    token = _login(client)
    r = client.post(
        "/api/ai/explain-error",
        json={"flow_dsl": VALID_DSL, "error": "boom"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert "AI 分析暂不可用" in r.json()["analysis"]


def test_explain_error_fenced_json(client):
    """模型输出 markdown 围栏包裹的 JSON 也能解析（复用 _strip_code_fence）。"""
    _FakeClient.responses = [_FakeResponse(200, _completion("```json\n" + _json_dumps(EXPLAIN_OK) + "\n```"))]
    token = _login(client)
    r = client.post(
        "/api/ai/explain-error",
        json={"flow_dsl": VALID_DSL, "error": "boom"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["analysis"] == EXPLAIN_OK["analysis"]


def test_explain_error_unauthorized_401(client):
    """未登录 → 401（鉴权沿用 get_current_user）。"""
    r = client.post("/api/ai/explain-error", json={"flow_dsl": VALID_DSL, "error": "boom"})
    assert r.status_code == 401, r.text


def test_explain_error_missing_error_422(client):
    """error 字段必填（min_length=1）→ 422。"""
    token = _login(client)
    r = client.post("/api/ai/explain-error", json={"flow_dsl": VALID_DSL, "error": ""}, headers=_auth(token))
    assert r.status_code == 422, r.text


# ---------- Run40-B：运行调优建议（optimize-suggest） ----------

OPTIMIZE_OK = {
    "analysis": "近 10 次运行成功率 80%，平均耗时 1.2s；瓶颈在 n2 聚合节点（占 75% 耗时）。",
    "suggestions": [
        {"text": "给 n2 的 SQL 加 (product, amount) 复合索引，可显著降低扫描耗时。", "node_id": "n2"},
        {"text": "输出节点只保留 product/total 两列，减少传输与序列化开销。", "node_id": "n4"},
        {"text": "流程较稳定，可考虑开启结果缓存（相同参数 TTL 内复用）。", "node_id": None},
    ],
}


def _seed_optimize_flow(db_module, runs=None):
    """直插 DB 造「调优流程」：已发布 v1.0（VALID_DSL）+ 若干运行记录，返回 flow_id。"""
    from datetime import datetime, timedelta, timezone

    from app.models import Flow, FlowRun, FlowVersion

    with db_module.SessionLocal() as db:
        flow = Flow(name="调优流程", dsl=VALID_DSL, current_version="1.0")
        db.add(flow)
        db.flush()
        db.add(FlowVersion(flow_id=flow.id, version="1.0", dsl=VALID_DSL))
        db.flush()
        runs = [
            FlowRun(flow_id=flow.id, version="1.0", source="open", status="ok", duration_ms=1200, row_count=500),
            FlowRun(
                flow_id=flow.id, version="1.0", source="open", status="error", duration_ms=300,
                row_count=0, error="no such column: amount",
                node_durations={"n1": 10, "n2": 900, "n3": 250},
            ),
        ] if runs is None else runs
        now = datetime.now(timezone.utc)
        for i, r in enumerate(runs):
            r.created_at = now - timedelta(minutes=i + 1)
        db.add_all(runs)
        db.commit()
        return flow.id


def test_optimize_suggest_valid(client):
    """正常路径：200，返回 analysis / suggestions[{text,node_id}] / node_ids 去重 / runs_analyzed；
    prompt 带流程名 + DSL 摘要 + 最近运行记录（含状态/耗时/行数/节点耗时）。"""
    import app.db as db_module

    flow_id = _seed_optimize_flow(db_module)
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(OPTIMIZE_OK)))]
    token = _login(client)
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["analysis"] == OPTIMIZE_OK["analysis"]
    assert data["suggestions"] == OPTIMIZE_OK["suggestions"]
    assert data["node_ids"] == ["n2", "n4"]  # 引用去重保序，无 node_id 的建议不产生 id
    assert data["runs_analyzed"] == 2
    # prompt 组装：system 带 JSON 输出约束；user 带流程名 + DSL 摘要 + 运行记录
    call = _FakeClient.calls[-1]
    assert call["url"] == "http://fake-ai/v1/chat/completions"
    sys_msg = call["json"]["messages"][0]["content"]
    user_msg = call["json"]["messages"][1]["content"]
    assert '"suggestions"' in sys_msg and '"node_id"' in sys_msg
    assert "流程名称：调优流程" in user_msg
    assert '"sql": "SELECT product, amount FROM orders"' in user_msg  # DSL 摘要
    assert '"status": "error"' in user_msg and '"duration_ms"' in user_msg
    assert "no such column: amount" in user_msg  # 错误摘要进 prompt
    assert '"node_durations"' in user_msg


def test_optimize_suggest_version_filter(client):
    """version 过滤：只取该版本的运行进 prompt；无该版本运行 → 可解释空结果。"""
    import app.db as db_module

    flow_id = _seed_optimize_flow(db_module)  # 2 条 v1.0 运行
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(OPTIMIZE_OK)))]
    token = _login(client)
    # 存在的版本：runs_analyzed=2
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id, "version": "1.0"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["runs_analyzed"] == 2
    # 不存在的版本：无运行 → 200 空结果，不调 LLM
    calls_before = len(_FakeClient.calls)
    r2 = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id, "version": "9.9"}, headers=_auth(token))
    assert r2.status_code == 200, r2.text
    data2 = r2.json()
    assert "暂无运行历史" in data2["analysis"]
    assert data2["suggestions"] == [] and data2["node_ids"] == [] and data2["runs_analyzed"] == 0
    assert len(_FakeClient.calls) == calls_before  # 未调用 LLM


def test_optimize_suggest_no_runs_empty_result(client):
    """流程无运行历史 → 200 可解释空结果（不调 LLM、不报错）。"""
    import app.db as db_module

    flow_id = _seed_optimize_flow(db_module, runs=[])
    token = _login(client)
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert "暂无运行历史" in data["analysis"]
    assert data["suggestions"] == [] and data["node_ids"] == [] and data["runs_analyzed"] == 0
    assert _FakeClient.calls == []  # 短路，未调 LLM


def test_optimize_suggest_flow_not_found_404(client):
    """流程不存在 → 404（不泄露存在性）。"""
    token = _login(client)
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": 99999}, headers=_auth(token))
    assert r.status_code == 404, r.text


def test_optimize_suggest_unconfigured_503(client, monkeypatch):
    """未配置 AI_API_KEY → 503（同 explain-error 口径）。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    token = _login(client)
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": 1}, headers=_auth(token))
    assert r.status_code == 503, r.text
    assert "AI 未配置" in r.json()["detail"]
    assert "AI_API_KEY" in r.json()["detail"]


def test_optimize_suggest_invalid_json_fallback(client):
    """LLM 返回非 JSON → 200 回退友好文案「AI 调优建议暂不可用」。"""
    import app.db as db_module

    flow_id = _seed_optimize_flow(db_module)
    _FakeClient.responses = [_FakeResponse(200, _completion("抱歉，我无法分析"))]
    token = _login(client)
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert "AI 调优建议暂不可用" in data["analysis"]
    assert data["suggestions"] == [] and data["node_ids"] == [] and data["runs_analyzed"] == 2


def test_optimize_suggest_bad_shape_fallback(client):
    """合法 JSON 但结构不符：analysis 非字符串 → 回退；字符串数组建议兼容为 {text, node_id: null}。"""
    import app.db as db_module

    flow_id = _seed_optimize_flow(db_module)
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_json_dumps({"analysis": 42, "suggestions": [{"text": "x"}]}))),
        _FakeResponse(200, _completion(_json_dumps({"analysis": "仅字符串建议", "suggestions": ["建议一", "建议二"]}))),
    ]
    token = _login(client)
    r1 = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id}, headers=_auth(token))
    assert r1.status_code == 200
    assert "AI 调优建议暂不可用" in r1.json()["analysis"]
    # 旧式字符串数组 → 转换为对象数组，node_id 为 null
    r2 = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id}, headers=_auth(token))
    assert r2.status_code == 200
    data2 = r2.json()
    assert data2["analysis"] == "仅字符串建议"
    assert data2["suggestions"] == [{"text": "建议一", "node_id": None}, {"text": "建议二", "node_id": None}]
    assert data2["node_ids"] == []


def test_optimize_suggest_upstream_error_fallback(client):
    """AI 服务 500 → 502 被拦截 → 200 回退友好文案（不把 502 抛给用户）。"""
    import app.db as db_module

    flow_id = _seed_optimize_flow(db_module)
    _FakeClient.responses = [_FakeResponse(500, "boom")]
    token = _login(client)
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": flow_id}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert "AI 调优建议暂不可用" in r.json()["analysis"]


def test_optimize_suggest_unauthorized_401(client):
    """未登录 → 401。"""
    r = client.post("/api/ai/optimize-suggest", json={"flow_id": 1})
    assert r.status_code == 401, r.text


# ---------- 辅助 ----------

def _json_dumps(obj) -> str:
    import json as _json

    return _json.dumps(obj, ensure_ascii=False)
