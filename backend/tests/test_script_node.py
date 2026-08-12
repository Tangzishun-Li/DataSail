"""Run40-A 受限脚本节点（Python 代码节点）：沙箱执行 + 校验 + 流程试运行。

覆盖验收清单：
- 合法脚本输出正确（含引用上游列）；无上游 data=[] 空帧
- 白名单函数可用（sorted/zip/enumerate/round/abs/min/max/sum/set…）
- import/exec/eval/open/文件/网络被拒且报错明确（带行号）
- 语法错误报行号；运行时异常报行号（CodeError line N: msg）
- 超时中止不卡死（2s 硬中断）
- 输出行数超限截断（10000 行 + truncated 标记）
- validator 非法 code → 422（保存接口）
- 含 script 节点流程试运行成功（引擎级 + API 级）
- 旧版 expressions 模式兼容（code 优先，未填 code 时回退）
"""
from __future__ import annotations

import time

import pytest

from app.engine.dsl import ComputeExpr, DataFrame, ScriptConfig
from app.engine.nodes import execute_script
from app.engine.nodes.scripts import CodeError, SCRIPT_MAX_ROWS, execute_script_code
from app.engine.validator import DslValidationError, validate
from app.engine.dsl import Flow, Node, Edge

DF = DataFrame.from_records


def _df(rows):
    return DataFrame.from_records(rows)


# ---------- 合法执行 ----------

def test_script_code_output_correct_with_upstream_columns():
    df = _df([{"price": 10, "qty": 3}, {"price": 5, "qty": 2}])
    code = (
        "result = []\n"
        "for r in data:\n"
        "    result.append({**r, 'gross': r['price'] * r['qty']})\n"
        "data = result"
    )
    out = execute_script_code(code, df)
    assert out.row_count == 2
    assert out.records[0]["gross"] == 30
    assert out.records[1]["gross"] == 10
    assert {c.name for c in out.schema} == {"price", "qty", "gross"}


def test_script_code_no_upstream_empty_frame():
    out = execute_script_code("data = [{'a': 1}]", DataFrame.empty())
    assert out.records == [{"a": 1}]


def test_script_code_whitelist_functions_usable():
    df = _df([{"v": 3}, {"v": 1}, {"v": 2}])
    code = (
        "vals = [r['v'] for r in data]\n"
        "data = [{'sorted': sorted(vals), 'total': sum(vals), 'mx': max(vals), "
        "'zipped': list(zip(vals, [1, 2, 3])), 'rounded': round(3.14159, 2), "
        "'unique': sorted(set(vals)), 'enumerated': list(enumerate(vals)), "
        "'mini': min(vals), 'absv': abs(-5)}]"
    )
    out = execute_script_code(code, df)
    r = out.records[0]
    assert r["sorted"] == [1, 2, 3]
    assert r["total"] == 6 and r["mx"] == 3 and r["mini"] == 1
    assert r["zipped"] == [[3, 1], [1, 2], [2, 3]]
    assert r["rounded"] == 3.14 and r["unique"] == [1, 2, 3]
    assert r["enumerated"] == [[0, 3], [1, 1], [2, 2]]
    assert r["absv"] == 5


def test_script_code_params_overlay_exposed():
    out = execute_script_code(
        "data = [{'threshold': params.get('min_amount', 0)}]",
        _df([{"v": 1}]),
        {"min_amount": 100},
    )
    assert out.records[0]["threshold"] == 100


def test_script_code_str_methods_available():
    out = execute_script_code(
        "data = [{'up': data[0]['name'].upper(), 'trimmed': '  x  '.strip()}]",
        _df([{"name": "alice"}]),
    )
    assert out.records[0] == {"up": "ALICE", "trimmed": "x"}


def test_script_code_exception_raise_and_catch():
    code = (
        "try:\n"
        "    x = 1 / 0\n"
        "except ZeroDivisionError:\n"
        "    x = -1\n"
        "data = [{'x': x}]"
    )
    out = execute_script_code(code, _df([{"v": 1}]))
    assert out.records[0]["x"] == -1


# ---------- 危险操作拒绝（报错明确 + 行号） ----------

@pytest.mark.parametrize(
    "bad_code, keyword",
    [
        ("import os\nx = 1", "import"),
        ("import sys", "import"),
        ("from os import path", "import"),
        ("open('/etc/passwd')", "open"),
        ("f = open('x')", "open"),
        ("exec('1+1')", "exec"),
        ("eval('1+1')", "eval"),
        ("compile('1', 'x', 'exec')", "compile"),
        ("__import__('os')", "__import__"),
        ("().__class__", "__class__"),
        ("data[0].__class__", "__class__"),
        ("getattr(data, '__class__')", "getattr"),
        ("vars()", "vars"),
        ("globals()", "globals"),
        ("__builtins__", "__builtins__"),
    ],
)
def test_script_code_dangerous_rejected(bad_code, keyword):
    with pytest.raises(CodeError) as ei:
        execute_script_code(bad_code, _df([{"v": 1}]))
    assert keyword in str(ei.value)


def test_script_code_import_blocked_message_has_line():
    with pytest.raises(CodeError) as ei:
        execute_script_code("x = 1\nimport os", _df([]))
    msg = str(ei.value)
    assert "line 2" in msg and "import" in msg


# ---------- 行号定位 ----------

def test_script_code_syntax_error_reports_line():
    with pytest.raises(CodeError) as ei:
        execute_script_code("x = 1\ndef f(:\n    pass", _df([]))
    assert "line 2" in str(ei.value)


def test_script_code_runtime_error_reports_line():
    with pytest.raises(CodeError) as ei:
        execute_script_code("x = 1\nraise ValueError('boom')", _df([]))
    msg = str(ei.value)
    assert "line 2" in msg and "ValueError" in msg and "boom" in msg


def test_script_code_output_must_be_list():
    with pytest.raises(CodeError) as ei:
        execute_script_code("data = 42", _df([]))
    assert "list" in str(ei.value)


def test_script_code_debug_print_does_not_pollute_error():
    with pytest.raises(CodeError) as ei:
        execute_script_code("print('noise')\nraise KeyError('k')", _df([]))
    msg = str(ei.value)
    assert "noise" not in msg
    assert "line 2" in msg and "KeyError" in msg


# ---------- 超时与行数上限 ----------

def test_script_code_timeout_does_not_hang():
    t0 = time.time()
    with pytest.raises(CodeError) as ei:
        execute_script_code("while True:\n    pass", _df([]))
    elapsed = time.time() - t0
    assert "超时" in str(ei.value)
    # 2s 硬中断 + 进程回收余量（CI 慢机放宽到 15s，重点是「不卡死」）
    assert elapsed < 15


def test_script_code_row_limit_truncated():
    out = execute_script_code("data = [{'i': i} for i in range(10005)]", _df([]))
    assert out.row_count == SCRIPT_MAX_ROWS
    assert out.truncated is True
    assert "截断" in out.warning


def test_script_code_within_limit_not_truncated():
    out = execute_script_code("data = [{'i': i} for i in range(5)]", _df([]))
    assert out.row_count == 5 and out.truncated is False


# ---------- 旧版 expressions 兼容 ----------

def test_script_legacy_expressions_still_work():
    cfg = ScriptConfig(
        expressions=[
            ComputeExpr(as_="gross", expr="price * qty"),
            ComputeExpr(as_="tax", expr="gross * 0.06"),
        ]
    )
    out = execute_script(cfg, _df([{"price": 10, "qty": 3}]))
    assert out.records[0]["gross"] == 30
    assert abs(out.records[0]["tax"] - 1.8) < 1e-9


def test_script_code_precedence_over_expressions():
    cfg = ScriptConfig(
        code="data = [{'mode': 'code'}]",
        expressions=[ComputeExpr(as_="mode", expr="'expr'")],
    )
    out = execute_script(cfg, _df([{"price": 1}]))
    assert out.records[0]["mode"] == "code"


def test_script_config_rejects_oversize_code():
    with pytest.raises(ValueError):
        ScriptConfig(code="x" * (20 * 1024 + 1))


# ---------- validator：非法 code 422 前置拦截 ----------

def _flow_with_script(config: dict) -> Flow:
    return Flow(
        name="脚本流程",
        nodes=[
            Node(id="s", type="script", label="脚本", config=config),
            Node(id="o", type="output", label="输出", config={}),
        ],
        edges=[Edge(id="e1", source="s", target="o")],
    )


def test_validator_rejects_empty_code():
    with pytest.raises(DslValidationError) as ei:
        validate(_flow_with_script({"code": "", "expressions": []}))
    assert "code" in str(ei.value)


def test_validator_rejects_oversize_code():
    with pytest.raises(DslValidationError) as ei:
        validate(_flow_with_script({"code": "x" * (20 * 1024 + 1)}))
    assert "长度上限" in str(ei.value)


def test_validator_rejects_non_string_code():
    with pytest.raises(DslValidationError):
        validate(_flow_with_script({"code": 123}))


def test_validator_accepts_code_and_legacy_expressions():
    order = validate(_flow_with_script({"code": "data = [{'a': 1}]"}))
    assert [n.id for n in order] == ["s", "o"]
    order2 = validate(
        _flow_with_script({"expressions": [{"as": "g", "expr": "1 + 1"}]})
    )
    assert [n.id for n in order2] == ["s", "o"]


# ---------- 引擎级：含 script 节点流程试运行 ----------

def test_engine_flow_with_script_node():
    from app.engine.engine import Engine

    flow = Flow(
        name="脚本流程",
        nodes=[
            Node(id="c", type="constant", label="常量", config={
                "fields": ["name", "amount"],
                "rows": [{"name": "A", "amount": 100}, {"name": "B", "amount": 250}],
            }),
            Node(id="s", type="script", label="脚本", config={
                "code": (
                    "result = []\n"
                    "for r in data:\n"
                    "    if r['amount'] >= 150:\n"
                    "        result.append({**r, 'level': 'high'})\n"
                    "data = result"
                ),
            }),
            Node(id="o", type="output", label="输出", config={}),
        ],
        edges=[
            Edge(id="e1", source="c", target="s"),
            Edge(id="e2", source="s", target="o"),
        ],
    )
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(flow)
    assert result.error is None
    assert result.node_status["s"] == "ok"
    assert result.node_outputs["s"].records == [
        {"name": "B", "amount": 250, "level": "high"}
    ]
    assert result.output["count"] == 1


def test_engine_flow_script_node_failure_marks_error():
    from app.engine.engine import Engine

    flow = Flow(
        name="脚本报错流程",
        nodes=[
            Node(id="c", type="constant", label="常量", config={
                "fields": ["v"], "rows": [{"v": 1}],
            }),
            Node(id="s", type="script", label="脚本", config={"code": "raise ValueError('x')"}),
            Node(id="o", type="output", label="输出", config={}),
        ],
        edges=[
            Edge(id="e1", source="c", target="s"),
            Edge(id="e2", source="s", target="o"),
        ],
    )
    engine = Engine(connection_provider=lambda ds_id: None)
    result = engine.run(flow)
    assert result.node_status["s"] == "error"
    assert "line 1" in result.node_errors["s"]
    assert "ValueError" in result.node_errors["s"]


def test_engine_flow_script_timeout_marks_error_not_hang():
    from app.engine.engine import Engine

    flow = Flow(
        name="脚本超时流程",
        nodes=[
            Node(id="s", type="script", label="脚本", config={"code": "while True:\n    pass"}),
            Node(id="o", type="output", label="输出", config={}),
        ],
        edges=[Edge(id="e1", source="s", target="o")],
    )
    engine = Engine(connection_provider=lambda ds_id: None)
    t0 = time.time()
    result = engine.run(flow)
    assert time.time() - t0 < 15
    assert result.node_status["s"] == "error"
    assert "超时" in result.node_errors["s"]


# ---------- API 级：保存校验 422 + 试运行成功 ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")
    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()
    from app.main import app
    from fastapi.testclient import TestClient

    return TestClient(app)


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _script_dsl(code: str) -> dict:
    return {
        "nodes": [
            {
                "id": "c",
                "type": "constant",
                "label": "常量",
                "config": {
                    "fields": ["name", "amount"],
                    "rows": [{"name": "A", "amount": 100}, {"name": "B", "amount": 250}],
                },
            },
            {"id": "s", "type": "script", "label": "脚本", "config": {"code": code}},
            {"id": "o", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "c", "target": "s"},
            {"id": "e2", "source": "s", "target": "o"},
        ],
    }


def test_api_save_script_invalid_code_422(client):
    token = _login(client)
    # 空 code → 422（validator 前置拦截）
    r = client.post(
        "/api/flows",
        json={"name": "非法脚本", "dsl": _script_dsl("")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 422, r.text
    assert "code" in r.text
    # 超长 code → 422
    r2 = client.post(
        "/api/flows",
        json={"name": "超长脚本", "dsl": _script_dsl("x" * (20 * 1024 + 1))},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r2.status_code == 422, r2.text


def test_api_debug_run_flow_with_script_node(client):
    token = _login(client)
    r = client.post(
        "/api/flows",
        json={"name": "脚本流程", "dsl": _script_dsl(
            "result = []\n"
            "for r in data:\n"
            "    if r['amount'] >= 150:\n"
            "        result.append({**r, 'level': 'high'})\n"
            "data = result"
        )},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    dr = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert dr.status_code == 200, dr.text
    body = dr.json()
    assert body.get("error") is None
    assert body["node_status"]["s"] == "ok"
    recs = body["node_outputs"]["s"]["records"]
    assert recs == [{"name": "B", "amount": 250, "level": "high"}]
    assert body["output"]["count"] == 1


def test_api_debug_run_script_error_reports_line(client):
    token = _login(client)
    r = client.post(
        "/api/flows",
        json={"name": "脚本报错", "dsl": _script_dsl("x = 1\nraise ValueError('boom')")},
        headers={"Authorization": f"Bearer {token}"},
    )
    flow_id = r.json()["id"]
    dr = client.post(
        f"/api/flows/{flow_id}/debug-run",
        json={"params": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert dr.status_code == 200, dr.text
    body = dr.json()
    assert body["node_status"]["s"] == "error"
    err = body["node_errors"]["s"]
    assert "CodeError" in err and "line 2" in err
    # 前端据此红框提示（CodeError line N 原文透传）
    assert "ValueError" in err
