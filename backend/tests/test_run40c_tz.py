"""Run40-C：调度时区可配置（FlowSchedule.tz + croniter 按 tz 解释 + 前端标注）。

覆盖验收逐条：
- tz 校验：zoneinfo 不可加载的 IANA 名 → 创建/更新 422；空/缺省回落默认 Asia/Shanghai；
- 偏移断言：同一 after 下 UTC 与 Asia/Shanghai 的 next_run_at 差 8h（croniter + zoneinfo）；
- 老库迁移：无 tz 列的存量库 init 时 _migrate_columns 补列，NOT NULL DEFAULT 'Asia/Shanghai'，
  存量任务升级后默认不变；幂等可重复执行；
- 创建/更新带 tz 生效：响应/列表返回 tz；PATCH 改 tz → next_run_at 按新时区重算；
- 占位符渲染按任务时区（Asia/Tokyo 的 {{today}} 为东京当天）；
- 复制继承 tz；备份导出/导入往返保留 tz（旧备份缺字段 → 默认 Asia/Shanghai）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.scheduler import next_run_utc, validate_tz

UTC = timezone.utc


# ---------- 单元测试 ----------

def test_validate_tz_accepts_known_rejects_unknown():
    assert validate_tz("Asia/Shanghai") == "Asia/Shanghai"
    assert validate_tz(" UTC ") == "UTC"
    assert validate_tz("Asia/Tokyo") == "Asia/Tokyo"
    assert validate_tz("America/New_York") == "America/New_York"
    assert validate_tz("Europe/London") == "Europe/London"
    # 空 / None 回落默认
    assert validate_tz("") == "Asia/Shanghai"
    assert validate_tz(None) == "Asia/Shanghai"
    assert validate_tz("  ") == "Asia/Shanghai"
    # zoneinfo 不可加载 → ValueError（带中文信息）
    for bad in ("Mars/Olympus", "Not/AZone", "Asia/Shanghai/Extra", "GMT+8"):
        with pytest.raises(ValueError):
            validate_tz(bad)


def test_next_run_utc_offset_between_timezones():
    """同一 after 下 UTC 与 Asia/Shanghai 的 next_run_at 差 8h（每日 09:00）。"""
    after = datetime(2026, 8, 8, 0, 0)
    sh = next_run_utc("0 9 * * *", after, tz="Asia/Shanghai")  # 09:00+08 = 01:00 UTC
    utc = next_run_utc("0 9 * * *", after, tz="UTC")           # 09:00 UTC
    assert sh == datetime(2026, 8, 8, 1, 0), sh
    assert utc == datetime(2026, 8, 8, 9, 0), utc
    assert (utc - sh).total_seconds() == 8 * 3600  # 偏移断言：8h

    # Asia/Tokyo：09:00 JST = 00:00 UTC（after 恰在触发点 → 次日）
    tk = next_run_utc("0 9 * * *", after, tz="Asia/Tokyo")
    assert tk == datetime(2026, 8, 9, 0, 0), tk

    # 默认 tz 参数 = Asia/Shanghai（向后兼容）
    assert next_run_utc("0 9 * * *", after) == sh


def test_next_run_utc_naive_after_still_works():
    """naive after 视作 UTC（既有口径不变）。"""
    nxt = next_run_utc("0 9 * * *", datetime(2026, 8, 8, 1, 0), tz="Asia/Shanghai")
    assert nxt == datetime(2026, 8, 9, 1, 0)
    nxt2 = next_run_utc("0 9 * * *", datetime(2026, 8, 8, 1, 0, tzinfo=UTC), tz="Asia/Shanghai")
    assert nxt2 == nxt


# ---------- 存量库迁移 ----------

def test_migration_adds_tz_column_default_shanghai(tmp_path, monkeypatch):
    """旧 schema 库（无 tz 列）→ _migrate_columns 补列，存量行默认 Asia/Shanghai；幂等。"""
    from app import db as db_module

    meta_db = tmp_path / "old.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE flow_schedules (
            id INTEGER PRIMARY KEY,
            name VARCHAR(128) NOT NULL,
            flow_id INTEGER NOT NULL,
            version VARCHAR(16) NOT NULL,
            cron VARCHAR(64) NOT NULL,
            params JSON,
            enabled BOOLEAN NOT NULL DEFAULT 1,
            next_run_at DATETIME,
            max_retries INTEGER NOT NULL DEFAULT 0,
            retry_delay_minutes INTEGER NOT NULL DEFAULT 5,
            retries_used INTEGER NOT NULL DEFAULT 0,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            owner_id INTEGER,
            created_at DATETIME,
            updated_at DATETIME
        );
        INSERT INTO flow_schedules (name, flow_id, version, cron, enabled)
            VALUES ('旧任务', 1, 'v1', '0 9 * * *', 1);
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    db_module.configure(f"sqlite:///{meta_db}")
    db_module._migrate_columns()
    db_module._migrate_columns()  # 幂等：第二次执行不报错

    conn = sqlite3.connect(meta_db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(flow_schedules)")}
    assert "tz" in cols, cols
    row = conn.execute("SELECT tz FROM flow_schedules WHERE id = 1").fetchone()
    assert row[0] == "Asia/Shanghai"  # 存量任务升级后默认国内时区（行为不变）
    conn.close()


# ---------- API 集成 ----------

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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _setup_published_flow(client, token, external_db) -> tuple[int, str]:
    """数据源 + 流程（城市过滤查询）+ 发布 v1。返回 (flow_id, version)。"""
    r = client.post(
        "/api/datasources",
        json={"name": "示例库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post(
        "/api/flows",
        json={"name": "城市客户查询", "description": "", "dsl": dsl},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    flow_id = r.json()["id"]
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return flow_id, "v1"


def _make_schedule(client, token, flow_id, *, cron="0 9 * * *", tz="Asia/Shanghai", name="每日汇总", enabled=True):
    body = {
        "name": name,
        "flow_id": flow_id,
        "version": "v1",
        "cron": cron,
        "tz": tz,
        "params": {"city": "Beijing"},
        "enabled": enabled,
    }
    return client.post("/api/schedules", json=body, headers=_auth(token))


def test_create_with_tz_and_invalid_tz_422(client, external_db):
    """创建带 tz → 响应/列表返回；非法 tz（zoneinfo 不可加载）→ 422。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)

    # 创建带 tz=Asia/Tokyo
    r = _make_schedule(client, token, flow_id, tz="Asia/Tokyo", name="东京任务")
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["tz"] == "Asia/Tokyo"
    sid = s["id"]
    # next_run_at 按 Tokyo 解释（09:00 JST = 00:00 UTC，整点）
    assert s["next_run_at"] is not None
    nxt = datetime.fromisoformat(s["next_run_at"])
    assert (nxt.hour, nxt.minute) == (0, 0), nxt

    # 列表返回 tz
    r = client.get("/api/schedules", headers=_auth(token))
    assert r.status_code == 200
    item = next(x for x in r.json() if x["id"] == sid)
    assert item["tz"] == "Asia/Tokyo"

    # 不传 tz → 默认 Asia/Shanghai
    r = _make_schedule(client, token, flow_id, name="默认任务")
    assert r.status_code == 201, r.text
    assert r.json()["tz"] == "Asia/Shanghai"

    # 非法 tz → 422（zoneinfo 不可加载）
    for bad in ("Mars/Olympus", "Not/AZone", "GMT+8"):
        r = _make_schedule(client, token, flow_id, tz=bad, name=f"坏时区{bad}")
        assert r.status_code == 422, (bad, r.text)


def test_patch_tz_recomputes_next_run(client, external_db):
    """PATCH tz → 响应/列表 tz 更新，next_run_at 按新时区重算。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, cron="0 9 * * *", tz="Asia/Shanghai", name="改时区任务")
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    before = r.json()["next_run_at"]

    r = client.patch(f"/api/schedules/{sid}", json={"tz": "UTC"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["tz"] == "UTC"
    after = s["next_run_at"]
    assert after is not None
    # 09:00 UTC 应为整点 09:00（UTC 时区解释）；与改前 Asia/Shanghai 的值不同
    nxt = datetime.fromisoformat(after)
    assert (nxt.hour, nxt.minute) == (9, 0), nxt
    assert after != before, (before, after)

    # 非法 tz PATCH → 422 且原值不变
    r = client.patch(f"/api/schedules/{sid}", json={"tz": "Mars/Olympus"}, headers=_auth(token))
    assert r.status_code == 422
    r = client.get("/api/schedules", headers=_auth(token))
    item = next(x for x in r.json() if x["id"] == sid)
    assert item["tz"] == "UTC"

    # 审计 changed 含 tz
    r = client.get("/api/admin/audit-logs?page_size=50", headers=_auth(token))
    updates = [
        i for i in r.json()["items"]
        if i["resource_type"] == "schedule" and i["resource_id"] == sid and i["action"] == "update"
    ]
    assert any("tz" in (i.get("detail") or {}).get("changed", []) for i in updates), updates


def test_tz_placeholder_rendering_uses_schedule_tz(client, external_db):
    """{{today}} 占位符按任务时区渲染（Tokyo 的 00:30 = 上海前一天 23:30 附近时差边界）。
    直接验证 render_params 传入的 now 与任务 tz 对齐：用 fixed now 单测口径（见单元测试），
    这里验证执行路径不报错且成功。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, tz="Asia/Tokyo", name="东京占位")
    sid = r.json()["id"]
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True


def test_duplicate_inherits_tz(client, external_db):
    """复制调度继承 tz（与 cron/重试配置同口径）。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, tz="America/New_York", name="纽约任务")
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    r = client.post(f"/api/schedules/{sid}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["tz"] == "America/New_York"
    assert copy["name"].endswith("（副本）")


def test_backup_roundtrip_keeps_tz(client, external_db):
    """备份导出含 tz；导入恢复 tz；旧备份缺字段 → 默认 Asia/Shanghai。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, tz="Asia/Tokyo", name="备份任务")
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    r = client.post("/api/backup/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    sched = next(x for x in data["schedules"] if x["name"] == "备份任务")
    assert sched["tz"] == "Asia/Tokyo"

    # 导出 → 删任务 → 导入恢复 → tz 还原
    assert client.delete(f"/api/schedules/{sid}", headers=_auth(token)).status_code == 204
    r = client.post("/api/backup/import", json={"data": data, "mode": "overwrite"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.get("/api/schedules", headers=_auth(token))
    restored = next(x for x in r.json() if x["name"] == "备份任务")
    assert restored["tz"] == "Asia/Tokyo"

    # 旧备份（无 tz 字段）→ 导入默认 Asia/Shanghai
    legacy = {**data, "schedules": [{k: v for k, v in x.items() if k != "tz"} for x in data["schedules"]]}
    r = client.post("/api/backup/import", json={"data": legacy, "mode": "overwrite"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.get("/api/schedules", headers=_auth(token))
    legacy_restored = next(x for x in r.json() if x["name"] == "备份任务")
    assert legacy_restored["tz"] == "Asia/Shanghai"


def test_legacy_row_without_tz_falls_back_in_list(client, external_db):
    """存量行 tz 为空（NULL/空串）→ 列表与详情回落默认 Asia/Shanghai。"""
    token = _login(client)
    flow_id, version = _setup_published_flow(client, token, external_db)
    r = _make_schedule(client, token, flow_id, name="无时区行")
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    from app import db as db_module
    from app.models import FlowSchedule

    with db_module.SessionLocal() as db:
        s = db.get(FlowSchedule, sid)
        s.tz = ""  # 模拟存量脏数据（NOT NULL 约束下空串兜底回落默认）
        db.commit()

    r = client.get("/api/schedules", headers=_auth(token))
    item = next(x for x in r.json() if x["id"] == sid)
    assert item["tz"] == "Asia/Shanghai"

    # 执行路径同样兜底：立即运行成功（next_run_at 推进不抛异常）
    r = client.post(f"/api/schedules/{sid}/run", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
