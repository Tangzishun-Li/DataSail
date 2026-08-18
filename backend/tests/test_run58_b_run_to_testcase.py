"""Run58-B 运行详情「存为测试用例」：POST /api/runs/{run_id}/testcase。

成功运行一键沉淀回归用例——params 取运行真实入参快照、expected 生成
「行数期望」{"row_count": N}、name 默认「从运行 #id 生成」可自定义；
同运行重复生成幂等返回已有用例（created=false，不重复建行）；
仅 status=ok 的运行可生成；归属隔离统一 404；审计 action=create。

覆盖（验收口径 ≥6，实 8 例）：
- 成功运行生成：201 created=true；name 默认「从运行 #id 生成」；
  params 与运行真实入参一致（字段名对齐用例 params 形状）；expected
  = {"row_count": 运行行数}
- 自定义 name 生效；空串 / 纯空白 422（中文 detail）
- 失败 / 运行中运行 → 422；不存在的运行 / 他人流程运行 → 404；
  未登录 → 401
- 幂等：同运行重复生成 → 200 + created=false + 同一用例 id，列表仅
  一条，审计仅一条 create
- 流程已删除（孤儿 flow_id）→ 409
- 审计：action=create / resource=testcase，detail 含 case_name + run_id
  + flow_id（参数/期望值不落审计）
- 闭环：生成的用例用 /run 跑一次 → 按行数期望 PASS（row_count 判定生效）
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine  # noqa: F401  # 与 test_run13 保持一致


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


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _param_flow_dsl() -> dict:
    """开始节点声明 name（必填 string）+ count（integer 默认 1），直连输出节点。

    与 test_runs_rerun 同款基准流程：debug-run 后 row_count=1、
    params 完整落库（request_params_masked 同步记录）。
    """
    return {
        "nodes": [
            {
                "id": "n1", "type": "start", "label": "开始",
                "config": {
                    "params": [
                        {"name": "name", "type": "string", "required": True},
                        {"name": "count", "type": "integer", "required": False, "default": 1},
                    ]
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _create_flow(client, token, dsl=None, name: str = "Run58B 流程") -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "", "dsl": dsl or _param_flow_dsl()},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _debug_run(client, token, flow_id, dsl, params) -> int:
    """PUT 保存草稿 + debug-run → 返回运行 id（debug-run 响应仅带 run_id）。"""
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "Run58B 流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": params}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def _run_detail(client, token, run_id: int) -> dict:
    r = client.get(f"/api/runs/{run_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _insert_run(client, token, flow_id, **kw) -> int:
    """直接落一条 FlowRun（模拟失败/运行中等无法通过执行产生的状态行）。"""
    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        run = FlowRun(flow_id=flow_id, version="v1", source="open", **kw)
        db.add(run)
        db.commit()
        return run.id


def _make_testcase(client, token, run_id: int, name: str | None = None):
    body = {"name": name} if name is not None else None
    return client.post(f"/api/runs/{run_id}/testcase", json=body, headers=_auth(token))


def _audit_rows(client, token: str, action: str, resource: str) -> list[dict]:
    r = client.get(f"/api/admin/audit-logs?action={action}&resource={resource}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------- 成功路径 ----------


def test_success_default_name_params_expected(client):
    """成功运行生成：201 created=true；name 默认「从运行 #id 生成」；
    params 取运行真实入参；expected={"row_count": N}。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "张三", "count": 3})
    detail = _run_detail(client, token, run_id)
    assert detail["status"] == "ok"

    r = _make_testcase(client, token, run_id)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["created"] is True
    assert body["flow_id"] == flow_id
    assert body["name"] == f"从运行 #{run_id} 生成"
    assert body["params"] == {"name": "张三", "count": 3}  # 真实入参快照，非脱敏
    assert body["expected"] == {"row_count": detail["row_count"]}


def test_custom_name_accept_and_blank_422(client):
    """自定义 name 生效且带 strip；空串 / 纯空白 → 422 中文 detail。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "李四"})

    r = _make_testcase(client, token, run_id, name="  回归：name=李四  ")
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "回归：name=李四"

    # 同运行幂等已占用，换一条运行测空名
    run_id2 = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "王五"})
    for bad in ("", "   "):
        r = _make_testcase(client, token, run_id2, name=bad)
        assert r.status_code == 422, r.text
        assert "不能为空" in str(r.json()["detail"])


def test_failed_and_running_run_422(client):
    """仅成功运行可沉淀：失败 / 运行中 → 422 中文 detail。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _insert_run(client, token, flow_id, status="error", params={}, row_count=0)
    r = _make_testcase(client, token, run_id)
    assert r.status_code == 422, r.text
    assert "仅成功运行" in str(r.json()["detail"])

    run_id2 = _insert_run(client, token, flow_id, status="running", params={}, row_count=None)
    r = _make_testcase(client, token, run_id2)
    assert r.status_code == 422, r.text


def test_idempotent_duplicate_returns_existing(client):
    """幂等：重复生成 → 200 created=false + 同一用例 id，列表仅一条，审计仅一条。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "幂等"})

    first = _make_testcase(client, token, run_id)
    assert first.status_code == 201, first.text
    cid = first.json()["id"]

    second = _make_testcase(client, token, run_id)
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["created"] is False
    assert body["id"] == cid

    lst = client.get(f"/api/flows/{flow_id}/testcases", headers=_auth(token)).json()
    assert len(lst) == 1, "幂等不得重复建行"
    rows = _audit_rows(client, token, "create", "testcase")
    assert len(rows) == 1, "重复点击不得重复落审计"


def test_permission_404_and_anon_401(client):
    """归属隔离：他人流程的运行 / 不存在运行 → 统一 404；未登录 → 401。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "归属"})

    # 非管理员用户 B：看不到 A 的运行 → 404（不泄露存在性）
    other = _create_user(client, token, "bob")
    token_b = _login(client, "bob", "pass123456")
    r = _make_testcase(client, token_b, run_id)
    assert r.status_code == 404, r.text

    # 不存在运行 → 404
    r = _make_testcase(client, token, 999999)
    assert r.status_code == 404, r.text

    # 未登录 → 401
    r = client.post(f"/api/runs/{run_id}/testcase")
    assert r.status_code == 401, r.text


def test_flow_deleted_409(client):
    """流程已删除（孤儿 flow_id）→ 409 中文 detail。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "孤儿"})

    from sqlalchemy import text

    from app import db as db_module

    # 硬删流程行（绕过 ORM cascade 删运行，模拟历史遗留的孤儿运行——真实场景源于
    # 库级清理/迁移；db 级 FK 未强制故 DELETE 成功、运行行残留 dangling flow_id）
    with db_module.SessionLocal() as db:
        db.execute(text("DELETE FROM flows WHERE id = :id"), {"id": flow_id})
        db.commit()

    r = _make_testcase(client, token, run_id)
    assert r.status_code == 409, r.text
    assert "流程已删除" in str(r.json()["detail"])


def test_audit_records_source_run_id(client):
    """审计：action=create / resource=testcase，detail 含 case_name + run_id + flow_id，
    不落参数/期望值。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    params = {"name": "审计", "count": 2}
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), params)

    r = _make_testcase(client, token, run_id, name="审计用例")
    assert r.status_code == 201, r.text

    rows = _audit_rows(client, token, "create", "testcase")
    assert len(rows) == 1
    row = rows[0]
    assert row["resource_type"] == "testcase"
    assert row["resource_id"] == r.json()["id"]
    assert row["detail"]["case_name"] == "审计用例"
    assert row["detail"]["run_id"] == run_id
    assert row["detail"]["flow_id"] == flow_id
    # 敏感值不落审计：detail 中不得出现参数值或期望行数
    assert "审计" in str(row["detail"])  # 仅 case_name 允许出现
    assert "count" not in row["detail"] and str(params.get("count")) not in str(row["detail"])


def test_generated_case_regression_pass(client):
    """闭环：生成的用例（行数期望）直接 run → PASS，row_count 判定生效。"""
    token = _login(client)
    flow_id = _create_flow(client, token)
    run_id = _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "闭环", "count": 1})
    detail = _run_detail(client, token, run_id)

    r = _make_testcase(client, token, run_id)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]

    rr = client.post(f"/api/testcases/{cid}/run", headers=_auth(token))
    assert rr.status_code == 200, rr.text
    body = rr.json()
    assert body["pass"] is True, body
    assert body["row_count"] == detail["row_count"]