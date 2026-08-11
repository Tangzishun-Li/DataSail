"""N3 流程列表最近运行聚合：flows list 返回 last_run_id/status/at 且值正确。

覆盖：新流程无运行为 null；成功试运行后 status=ok 且时间为该次运行；
失败试运行（引擎错误，HTTP 400 但已记录 error 运行）后 status=error；
多次运行取最近一次（max id）；多流程互不串扰；归档流程同样带出。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（init_db 自动建默认管理员）。"""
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


def _make_flow_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _make_bad_dsl() -> dict:
    """引擎执行必失败：常量 → 1/0 转换 → 输出（试运行 400 但运行历史记录 error）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
            {
                "id": "n2",
                "type": "transform",
                "label": "坏转换",
                "config": {"operation": "compute", "expressions": [{"as": "x", "expr": "1/0"}]},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }


def _create_flow(client, token: str, name: str, dsl: dict | None = None) -> int:
    r = client.post("/api/flows", json={"name": name, "dsl": dsl or _make_flow_dsl()}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _list_items(client, token: str, archived: bool = False) -> list[dict]:
    r = client.get(f"/api/flows{'?archived=true' if archived else ''}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _item(items: list[dict], flow_id: int) -> dict:
    return next(x for x in items if x["id"] == flow_id)


def test_flow_without_runs_last_run_null(client):
    token = _login(client)
    fid = _create_flow(client, token, "无运行流程")
    item = _item(_list_items(client, token), fid)
    assert item["last_run_id"] is None
    assert item["last_run_status"] is None
    assert item["last_run_at"] is None


def test_last_run_after_ok_debug_run(client):
    token = _login(client)
    fid = _create_flow(client, token, "好流程")
    r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200, r.text

    item = _item(_list_items(client, token), fid)
    assert item["last_run_status"] == "ok"
    assert item["last_run_id"] is not None
    assert item["last_run_at"] is not None
    # 时间与运行历史一致（ISO 字符串）
    runs = client.get(f"/api/runs?flow_id={fid}&limit=1", headers=_auth(token)).json()["items"]
    assert runs and runs[0]["id"] == item["last_run_id"]
    assert runs[0]["created_at"] == item["last_run_at"]


def test_last_run_after_error_debug_run(client):
    token = _login(client)
    fid = _create_flow(client, token, "坏流程", _make_bad_dsl())
    r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token))
# 引擎错误 → 200 响应带 error 原文（K2 契约），运行历史已记录 status=error
    assert r.status_code == 200, r.text
    assert r.json().get("error")

    item = _item(_list_items(client, token), fid)
    assert item["last_run_status"] == "error"
    assert item["last_run_at"] is not None


def test_last_run_takes_most_recent_run(client):
    token = _login(client)
    fid = _create_flow(client, token, "先坏后好", _make_bad_dsl())
# 第一次运行失败 → 记录 error（K2：200 响应带 error 原文）
    r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200 and r.json().get("error")
    # 修好 DSL 再跑一次成功 → 最近一次应为 ok（以 max(id) 判定，不受同秒 created_at 影响）
    r = client.put(f"/api/flows/{fid}", json={"name": "先坏后好", "dsl": _make_flow_dsl()}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token)).status_code == 200

    item = _item(_list_items(client, token), fid)
    assert item["last_run_status"] == "ok"
    runs = client.get(f"/api/runs?flow_id={fid}&limit=5", headers=_auth(token)).json()["items"]
    assert item["last_run_id"] == runs[0]["id"]
    assert runs[0]["status"] == "ok"


def test_multi_flow_no_cross_talk(client):
    token = _login(client)
    ran = _create_flow(client, token, "跑过")
    idle = _create_flow(client, token, "没跑过")
    assert client.post(f"/api/flows/{ran}/debug-run", json={"params": {}}, headers=_auth(token)).status_code == 200

    items = _list_items(client, token)
    ran_item = _item(items, ran)
    idle_item = _item(items, idle)
    assert ran_item["last_run_status"] == "ok"
    assert ran_item["last_run_at"] is not None
    assert idle_item["last_run_id"] is None
    assert idle_item["last_run_status"] is None
    assert idle_item["last_run_at"] is None


def test_archived_flow_keeps_last_run(client):
    token = _login(client)
    fid = _create_flow(client, token, "归档流程")
    assert client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token)).status_code == 200
    assert client.patch(f"/api/flows/{fid}", json={"archived": True}, headers=_auth(token)).status_code == 200

    # 默认列表不含归档流程
    items = _list_items(client, token)
    assert all(x["id"] != fid for x in items)
    # 归档视图同样带出最近运行（有数据则显示）
    item = _item(_list_items(client, token, archived=True), fid)
    assert item["last_run_status"] == "ok"
    assert item["last_run_at"] is not None
