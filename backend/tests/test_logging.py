"""W11 日志落盘 + 轮转测试。

覆盖：
- 全流程（登录→建流程→试运行→发布→开放端口调用）后断言 logs/app.log 生成且含关键事件行；
- 失败路径错误摘要：登录失败 / 试运行失败 / 定时任务执行失败；
- 敏感参数永不进日志（登录密码原文）；
- 轮转：体积参数化后触发一次 rotate，且备份数不超配置（app.log.1/2/3，无 .4）。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.logging_config import setup_logging

UTC = timezone.utc


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """同 test_api：临时 SQLite 元数据库 + 测试客户端。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture()
def log_file(tmp_path, monkeypatch):
    """把日志目录指到本测试的 tmp 目录并重配 logging（setup_logging 幂等），返回 app.log 路径。"""
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("DATASAIL_LOG_DIR", str(log_dir))
    setup_logging()
    return log_dir / "app.log"


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _constant_flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def test_flow_lifecycle_writes_key_event_lines(client, log_file):
    """跑一次完整业务链（登录→建流程→试运行→发布→开放端口调用），日志应逐段留痕。"""
    token = _login(client)
    headers = _auth(token)

    r = client.post("/api/flows", json={"name": "日志验证流程", "dsl": _constant_flow_dsl()}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]

    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    assert r.status_code == 200, r.text

    r = client.post(f"/api/flows/{flow_id}/publish", headers=headers)
    assert r.status_code == 200, r.text

    r = client.post(
        "/api/apikeys",
        json={"name": "日志key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    raw_key = r.json()["key"]

    r = client.post(
        f"/api/open/{flow_id}/v1",
        json={"city": "Beijing"},
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text

    assert log_file.exists(), "日志文件应落盘生成"
    text = log_file.read_text(encoding="utf-8")
    assert "login success user=admin" in text
    assert f"flow created flow_id={flow_id}" in text
    assert f"debug run start flow_id={flow_id}" in text
    assert f"debug run end flow_id={flow_id} user=admin status=ok duration_ms=" in text
    assert f"flow published flow_id={flow_id} version=v1" in text
    assert f"open api call flow_id={flow_id} version=v1 status=ok duration_ms=" in text


def test_failures_logged_and_password_never_in_log(client, log_file):
    """失败路径留痕（含错误摘要）；登录密码原文永不进日志。"""
    # 登录失败：密码原文绝不能出现在日志
    secret = "TopSecret-Passw0rd!-XYZ"
    r = client.post("/api/auth/login", json={"username": "admin", "password": secret})
    assert r.status_code == 401

    # 试运行失败：空数据源的可读错误（模板骨架 DSL）
    token = _login(client)
    headers = _auth(token)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {
                "id": "n2",
                "type": "sql_source",
                "label": "数据查询",
                "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    r = client.post("/api/flows", json={"name": "失败流程", "dsl": dsl}, headers=headers)
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/debug-run", json={"params": {}}, headers=headers)
    # K2：执行失败不再抛 400——200 返回 error 原文（日志 status=error 语义不变）
    assert r.status_code == 200, r.text
    assert "数据源未配置" in r.json()["error"]

    text = log_file.read_text(encoding="utf-8")
    assert "login failed user=admin reason=bad_credentials" in text
    assert secret not in text
    assert f"debug run end flow_id={flow_id} user=admin status=error duration_ms=" in text
    assert "数据源未配置" in text


def test_schedule_failure_logged(client, log_file):
    """定时任务执行失败：tick 兜底路径应记错误日志（含错误摘要）。"""
    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        db.add(
            FlowSchedule(
                name="孤儿任务",
                flow_id=99999,  # 不存在的流程 → execute_schedule 抛 ValueError
                version="v1",
                cron="* * * * *",
                params={},
                enabled=True,
                next_run_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5),
            )
        )
        db.commit()

    from app.scheduler import tick_due_schedules

    result = tick_due_schedules()
    assert result["count"] == 1
    assert result["executed"][0]["status"] == "error"

    text = log_file.read_text(encoding="utf-8")
    assert "schedule tick exception schedule_id=" in text
    assert "流程不存在" in text


def test_rotation_triggers_and_backup_count_capped(tmp_path, monkeypatch):
    """轮转：体积参数化（2KB）快速触发多次 rotate；备份数封顶（app.log.1/2/3，无 .4）。"""
    log_dir = tmp_path / "rotate"
    monkeypatch.setenv("DATASAIL_LOG_DIR", str(log_dir))
    monkeypatch.setenv("DATASAIL_LOG_MAX_BYTES", "2048")
    monkeypatch.setenv("DATASAIL_LOG_BACKUP_COUNT", "3")
    setup_logging()

    logger = logging.getLogger("test.rotation")
    payload = "x" * 400  # 单行约 440B，5 行即超 2KB
    for _ in range(30):  # 总写入 ~13KB → 至少 6 次轮转
        logger.info("rotation payload %s", payload)

    log_file = log_dir / "app.log"
    assert log_file.exists()
    assert (log_dir / "app.log.1").exists(), "写入超过单文件上限应触发轮转"
    assert (log_dir / "app.log.3").exists(), "轮转足够多次后应保留到第 3 份备份"
    assert not (log_dir / "app.log.4").exists(), "备份数封顶，不应出现第 4 份"
    # 当前文件不失控（上限 + 单行余量）
    assert log_file.stat().st_size <= 2048 * 2
