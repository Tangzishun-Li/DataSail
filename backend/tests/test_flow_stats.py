"""Run44-D 流程级运行统计：GET /api/flows/{id}/stats。

覆盖：无运行全零结构；多状态混合计数（ok/error/rate_limited/cancelled/running
归类口径）；真实 debug-run 路径（成功 + 失败）；来源过滤（缺省全部 / ?source=
单值精确）；recent 长度限制（1~50，越界 422）与最新在前排序；越权/不存在/
已软删除统一 404；管理员可看他人流程统计。
"""
from __future__ import annotations

from statistics import mean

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


def _db():
    """直连测试库写 FlowRun 行（SessionLocal 由 fixture 的 configure 重建）。"""
    from app import db as db_module

    return db_module.SessionLocal()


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
    """引擎执行必失败：常量 → 1/0 转换 → 输出（试运行 200 带 error，运行历史记 error）。"""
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


def _insert_run(flow_id: int, status: str, duration_ms: int, source: str = "open") -> int:
    """直插 FlowRun 行（限流/取消/调度等 API 不易触发的状态），返回 run id。"""
    from app.models import FlowRun

    with _db() as s:
        run = FlowRun(flow_id=flow_id, version="draft", source=source, status=status, duration_ms=duration_ms)
        s.add(run)
        s.flush()
        rid = run.id
        s.commit()
    return rid


def _create_user(client, token: str, username: str) -> dict:
    r = client.post(
        "/api/users",
        json={"username": username, "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 空态 / 混合状态 ----------

def test_stats_empty_flow_all_zero(client):
    token = _login(client)
    fid = _create_flow(client, token, "无运行流程")
    r = client.get(f"/api/flows/{fid}/stats", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["flow_id"] == fid
    assert body["total"] == 0
    assert body["success"] == 0
    assert body["failed"] == 0
    assert body["rate_limited"] == 0
    assert body["cancelled"] == 0
    assert body["success_rate"] == 0
    assert body["avg_duration_ms"] == 0
    assert body["recent"] == []


def test_stats_mixed_statuses_counts_and_recent(client):
    token = _login(client)
    fid = _create_flow(client, token, "混合状态")
    # 直接插 6 行已知耗时的运行：2 ok / 1 error / 1 rate_limited / 1 cancelled / 1 running
    ids = [
        _insert_run(fid, "ok", 100, "debug"),
        _insert_run(fid, "ok", 200, "schedule"),
        _insert_run(fid, "error", 300, "schedule"),
        _insert_run(fid, "rate_limited", 400, "open"),
        _insert_run(fid, "cancelled", 500, "open"),
        _insert_run(fid, "running", 99999, "debug"),  # 未终态：只计 total，不进桶/耗时
    ]
    r = client.get(f"/api/flows/{fid}/stats", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 6
    assert body["success"] == 2
    # cancelled 计入 failed（同 /overview else→failures 口径），另有独立字段
    assert body["failed"] == 2
    assert body["rate_limited"] == 1
    assert body["cancelled"] == 1
    assert body["success_rate"] == round(2 / 6, 4)
    # 平均耗时 = 终态均值（running 排除）
    assert body["avg_duration_ms"] == round(mean([100, 200, 300, 400, 500]))
    # recent 最新在前（id 倒序），字段齐全
    assert [x["id"] for x in body["recent"]] == list(reversed(ids))
    assert all(x["status"] and x["source"] and x["duration_ms"] >= 0 for x in body["recent"])
    assert body["recent"][0]["status"] == "running"  # 最新一条（未终态也进序列，便于前端点阵）
    assert body["recent"][0]["source"] == "debug"


def test_stats_via_debug_runs_ok_and_error(client):
    """真实 API 路径：成功试运行 + 失败试运行（K2：200 带 error 字段）混合。"""
    token = _login(client)
    fid = _create_flow(client, token, "真实运行", _make_bad_dsl())
    # 第一次失败
    r = client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token))
    assert r.status_code == 200 and r.json().get("error")
    # 修好 DSL 跑两次成功
    client.put(f"/api/flows/{fid}", json={"name": "真实运行", "dsl": _make_flow_dsl()}, headers=_auth(token))
    assert client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token)).status_code == 200
    assert client.post(f"/api/flows/{fid}/debug-run", json={"params": {}}, headers=_auth(token)).status_code == 200

    body = client.get(f"/api/flows/{fid}/stats", headers=_auth(token)).json()
    assert body["total"] == 3
    assert body["success"] == 2
    assert body["failed"] == 1
    assert body["success_rate"] == round(2 / 3, 4)
    # 真实试运行来源均为 debug
    assert all(x["source"] == "debug" for x in body["recent"])
    # 平均耗时 = 终态耗时均值（测试环境运行常在毫秒内完成，用内部一致性断言）
    assert body["avg_duration_ms"] == round(mean(x["duration_ms"] for x in body["recent"]))


# ---------- 来源过滤 ----------

def test_stats_source_filter_optional(client):
    token = _login(client)
    fid = _create_flow(client, token, "来源过滤")
    _insert_run(fid, "ok", 100, "open")
    _insert_run(fid, "ok", 200, "open")
    _insert_run(fid, "error", 300, "schedule")
    _insert_run(fid, "ok", 400, "debug")

    # 缺省 = 全部来源
    body = client.get(f"/api/flows/{fid}/stats", headers=_auth(token)).json()
    assert body["total"] == 4
    assert body["success"] == 3
    assert body["failed"] == 1

    # ?source=schedule 只统计调度来源
    body = client.get(f"/api/flows/{fid}/stats?source=schedule", headers=_auth(token)).json()
    assert body["total"] == 1
    assert body["failed"] == 1
    assert body["success"] == 0
    assert all(x["source"] == "schedule" for x in body["recent"])

    # ?source=open
    body = client.get(f"/api/flows/{fid}/stats?source=open", headers=_auth(token)).json()
    assert body["total"] == 2
    assert body["success"] == 2

    # ?source=webhook 无匹配 → 全零结构
    body = client.get(f"/api/flows/{fid}/stats?source=webhook", headers=_auth(token)).json()
    assert body["total"] == 0
    assert body["recent"] == []


# ---------- recent 长度 ----------

def test_stats_recent_limit_and_order(client):
    token = _login(client)
    fid = _create_flow(client, token, "序列长度")
    ids = [_insert_run(fid, "ok", 10) for _ in range(12)]

    body = client.get(f"/api/flows/{fid}/stats?recent=3", headers=_auth(token)).json()
    assert len(body["recent"]) == 3
    assert [x["id"] for x in body["recent"]] == [ids[-1], ids[-2], ids[-3]]  # 最新在前

    # 缺省 recent=10
    body = client.get(f"/api/flows/{fid}/stats", headers=_auth(token)).json()
    assert len(body["recent"]) == 10
    assert body["total"] == 12  # 计数不受 recent 限制影响

    # 越界 422（0 与 51）
    assert client.get(f"/api/flows/{fid}/stats?recent=0", headers=_auth(token)).status_code == 422
    assert client.get(f"/api/flows/{fid}/stats?recent=51", headers=_auth(token)).status_code == 422


# ---------- 归属隔离 ----------

def test_stats_unauthorized_and_missing_404(client):
    admin_token = _login(client)
    fid = _create_flow(client, admin_token, "他人流程")
    _insert_run(fid, "ok", 100)

    # 普通用户看他人流程 → 404（统一不泄露存在性）
    _create_user(client, admin_token, "user2")
    user2_token = _login(client, "user2", "pass123456")
    r = client.get(f"/api/flows/{fid}/stats", headers=_auth(user2_token))
    assert r.status_code == 404

    # 不存在的流程 → 404
    assert client.get("/api/flows/9999/stats", headers=_auth(admin_token)).status_code == 404

    # 管理员可看他人流程统计
    r = client.get(f"/api/flows/{fid}/stats", headers=_auth(admin_token))
    assert r.status_code == 200
    assert r.json()["total"] == 1


def test_stats_soft_deleted_flow_404(client):
    token = _login(client)
    fid = _create_flow(client, token, "回收站流程")
    _insert_run(fid, "ok", 100)
    assert client.delete(f"/api/flows/{fid}", headers=_auth(token)).status_code == 204
    # 已软删除（回收站内）统计同样 404（引用语义同 get_owned_or_404 默认口径）
    assert client.get(f"/api/flows/{fid}/stats", headers=_auth(token)).status_code == 404
