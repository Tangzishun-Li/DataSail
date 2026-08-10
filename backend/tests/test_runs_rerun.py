"""L5 运行历史一键重跑：POST /api/runs/{run_id}/rerun。

覆盖：成功重跑产生新运行（source=rerun / 版本为最新已发布版本 / params 与
原运行一致 / 快照一致）、流程未发布 400、越权 404、运行未关联流程 409、
历史数据（params 缺失）回退脱敏快照执行、运行不存在 404。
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


def _param_flow_dsl() -> dict:
    """开始节点声明 name（必填 string）+ count（integer 默认 1），直连输出节点。"""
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


def _create_flow(client, token, dsl) -> int:
    r = client.post(
        "/api/flows",
        json={"name": "重跑测试流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _publish(client, token, flow_id) -> str:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["version"]


def _debug_run(client, token, flow_id, dsl, params) -> dict:
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "重跑测试流程", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": params}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _latest_run_id(client, token) -> int:
    runs = client.get("/api/runs", headers=_auth(token)).json()["items"]
    assert runs, "应有运行记录"
    return runs[0]["id"]


def _insert_run(client, token, flow_id, **kw) -> int:
    """直接落一条 FlowRun（模拟限流记录 / 历史数据等无法通过执行产生的行）。"""
    from app import db as db_module
    from app.models import FlowRun

    with db_module.SessionLocal() as db:
        run = FlowRun(flow_id=flow_id, version="v1", source="open", **kw)
        db.add(run)
        db.commit()
        return run.id


# ---------- 成功路径 ----------


def test_rerun_success_params_consistent(client):
    """重跑成功：新运行 source=rerun、版本为最新已发布版本、params 与原运行一致。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _param_flow_dsl())
    version = _publish(client, token, flow_id)
    assert version == "v1"
    params = {"name": "张三", "count": 3}
    _debug_run(client, token, flow_id, _param_flow_dsl(), params)
    old_id = _latest_run_id(client, token)

    r = client.post(f"/api/runs/{old_id}/rerun", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] > old_id
    assert body["flow_id"] == flow_id
    assert body["flow_name"] == "重跑测试流程"
    assert body["source"] == "rerun"
    assert body["version"] == "v1"
    assert body["status"] == "ok"
    assert body["row_count"] == 1
    assert set(body["params_keys"]) == set(params.keys())
    assert body["has_snapshot"] is True

    # 新运行详情：params 与原始调用完全一致（含 request_params_masked 快照）
    detail = client.get(f"/api/runs/{body['id']}", headers=_auth(token)).json()
    assert detail["params"] == params
    assert detail["request_params_masked"] == params
    assert detail["output_preview"]["records"][0]["name"] == "张三"


def test_rerun_uses_latest_published_version(client):
    """重跑以「最新已发布版本」执行：发布 v1 → 改 DSL 发布 v2 → 重跑用 v2。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _param_flow_dsl())
    _publish(client, token, flow_id)  # v1
    dsl_v2 = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"rows": [{"v": 42}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    # 修改流程（换成 constant 输出）后再次发布 → v2；重跑必须落在 v2 上
    r = client.put(
        f"/api/flows/{flow_id}",
        json={"name": "重跑测试流程", "description": "", "dsl": dsl_v2},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert _publish(client, token, flow_id) == "v2"
    _debug_run(client, token, flow_id, dsl_v2, {"name": "李四"})
    old_id = _latest_run_id(client, token)

    r = client.post(f"/api/runs/{old_id}/rerun", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == "v2"
    detail = client.get(f"/api/runs/{body['id']}", headers=_auth(token)).json()
    # v2 是 constant 输出 42：参数透传不再生效，输出体现最新版本 DSL
    assert detail["params"] == {"name": "李四"}
    assert detail["output_preview"]["records"][0]["v"] == 42


# ---------- 失败路径 ----------


def test_rerun_unpublished_flow_400(client):
    """流程从未发布 → 400 + 中文提示（重跑只能以已发布版本执行）。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _param_flow_dsl())
    _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "王五"})
    run_id = _latest_run_id(client, token)

    r = client.post(f"/api/runs/{run_id}/rerun", headers=_auth(token))
    assert r.status_code == 400, r.text
    assert "尚未发布" in r.json()["detail"]


def test_rerun_permission_isolated_404(client):
    """普通用户重跑他人流程的运行 → 404（复用 _get_visible_run 可见性，不泄露存在性）。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _param_flow_dsl())
    _publish(client, token, flow_id)
    _debug_run(client, token, flow_id, _param_flow_dsl(), {"name": "张三"})
    run_id = _latest_run_id(client, token)

    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alice123", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"username": "alice", "password": "alice123"})
    at = r.json()["access_token"]

    r = client.post(f"/api/runs/{run_id}/rerun", headers=_auth(at))
    assert r.status_code == 404
    assert "运行记录不存在" in r.json()["detail"]
    # 且没有产生任何新运行（越权请求零副作用）
    runs = client.get("/api/runs", headers=_auth(token)).json()["items"]
    assert all(x["source"] != "rerun" for x in runs)


def test_rerun_without_flow_409(client):
    """运行未关联流程（限流等历史孤儿记录）→ 409 + 中文提示。"""
    token = _login(client)
    run_id = _insert_run(client, token, None, params_keys=[], params=None, status="rate_limited")

    r = client.post(f"/api/runs/{run_id}/rerun", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "未关联流程" in r.json()["detail"]


def test_rerun_fallback_masked_snapshot(client):
    """历史数据 params 缺失 → 回退脱敏快照 request_params_masked 执行。"""
    token = _login(client)
    flow_id = _create_flow(client, token, _param_flow_dsl())
    _publish(client, token, flow_id)
    run_id = _insert_run(
        client, token, flow_id,
        params_keys=["api_token"], params=None,
        request_params_masked={"api_token": "******"},
    )

    r = client.post(f"/api/runs/{run_id}/rerun", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "rerun"
    assert body["params_keys"] == ["api_token"]
    detail = client.get(f"/api/runs/{body['id']}", headers=_auth(token)).json()
    assert detail["params"] == {"api_token": "******"}


def test_rerun_missing_run_404(client):
    """运行不存在 → 404 + 中文提示。"""
    token = _login(client)
    r = client.post("/api/runs/99999/rerun", headers=_auth(token))
    assert r.status_code == 404
    assert "运行记录不存在" in r.json()["detail"]


def test_rerun_requires_auth(client):
    """未登录 → 401。"""
    r = client.post("/api/runs/1/rerun")
    assert r.status_code == 401
