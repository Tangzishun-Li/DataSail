"""J1 全量备份/恢复 集成测试。

覆盖验收点：
- 导出含全部可见流程（含版本历史）/数据源（密码仅密文，无明文）/定时任务
- 导出范围按归属隔离（普通用户仅自己的资源）
- 未授权 401
- dry_run 预览不落库（返回将新建 N 流程/M 数据源）
- 正式导入：新建 + ID 重映射（数据源引用/定时任务 flow_id/版本历史恢复）
- 名称冲突策略：error=409 报错 / overwrite=覆盖（id 保留）
- 校验失败 422 与逐条错误；明文密码忽略；导入归属为导入者
"""
from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    """小型 SQLite 外部库，模拟用户要连的业务库（导入后流程可实际运行）。"""
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO t VALUES (1, 'a'), (2, 'b');
        """
    )
    conn.commit()
    conn.close()
    return db_path


def _make_client(tmp_path, monkeypatch, tag: str) -> TestClient:
    """构建指向独立临时元数据库的测试客户端（tag 区分多实例场景）。"""
    meta_db = tmp_path / f"meta_{tag}.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    return _make_client(tmp_path, monkeypatch, "a")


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


def _make_ds(client, token: str, name: str, path: str, password: str = "") -> int:
    body: dict = {"name": name, "db_type": "sqlite", "options": {"path": path}}
    if password:
        body["password"] = password
    r = client.post("/api/datasources", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_flow_dsl(datasource_id: int | None = 1) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": datasource_id, "sql": "SELECT id, name FROM t", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        "field_notes": {"name": "姓名"},
    }


def _make_flow(client, token: str, name: str, datasource_id: int) -> int:
    r = client.post(
        "/api/flows",
        json={"name": name, "description": "流程备注", "dsl": _make_flow_dsl(datasource_id)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_schedule(client, token: str, flow_id: int, name: str = "每日任务") -> int:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(
        "/api/schedules",
        json={"name": name, "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *", "enabled": True},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _export(client, token: str) -> dict:
    r = client.post("/api/backup/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _import(client, token: str, data: dict, *, dry_run: bool = False, mode: str = "error"):
    return client.post(
        "/api/backup/import",
        json={"data": data, "dry_run": dry_run, "mode": mode},
        headers=_auth(token),
    )


def _seed_full(client, token: str, external_db) -> dict:
    """造一套完整数据：带密码数据源 + 无密码数据源 + 已发布流程 + 定时任务。"""
    ds1 = _make_ds(client, token, "本地库", str(external_db), password="s3cret-pw")
    ds2 = _make_ds(client, token, "只读库", str(external_db))
    flow_id = _make_flow(client, token, "销售报表", ds1)
    _make_schedule(client, token, flow_id)
    return {"ds1": ds1, "ds2": ds2, "flow_id": flow_id}


# ---------- 鉴权 ----------


def test_backup_export_and_import_require_auth(client):
    assert client.post("/api/backup/export").status_code == 401
    assert client.post("/api/backup/import", json={"data": {}}).status_code == 401


# ---------- 导出 ----------


def test_export_contains_all_flows_datasources_schedules_masked(client, external_db):
    token = _login(client)
    seeded = _seed_full(client, token, external_db)

    payload = _export(client, token)
    assert payload["format"] == "datasail-backup"
    assert payload["schema_version"] == 1
    assert payload["exported_by"] == "admin"

    assert len(payload["flows"]) == 1
    flow = payload["flows"][0]
    assert flow["name"] == "销售报表"
    assert flow["description"] == "流程备注"
    assert flow["dsl"]["nodes"][0]["config"]["datasource_id"] == seeded["ds1"]
    assert flow["current_version"] == "v1"
    assert [v["version"] for v in flow["versions"]] == ["v1"]
    assert "dsl" in flow["versions"][0]  # 版本历史带 DSL（可完整恢复）

    assert len(payload["datasources"]) == 2
    by_name = {ds["name"]: ds for ds in payload["datasources"]}
    assert by_name["本地库"]["has_password"] is True
    assert by_name["本地库"]["password_encrypted"]  # 密文存在
    assert by_name["只读库"]["has_password"] is False
    assert by_name["只读库"]["password_encrypted"] is None

    assert len(payload["schedules"]) == 1
    sched = payload["schedules"][0]
    assert sched["flow_id"] == seeded["flow_id"]
    assert sched["version"] == "v1"
    assert sched["cron"] == "0 9 * * *"
    assert sched["enabled"] is True

    # 安全基线：整份备份文件不含任何明文密码 / API Key / 用户密码字段
    raw = json.dumps(payload, ensure_ascii=False)
    assert "s3cret-pw" not in raw
    assert all("password" not in ds for ds in payload["datasources"])  # 顶层无明文 password 键
    assert "password_hash" not in raw  # 无用户密码哈希


def test_export_scope_regular_user_only_own(client, external_db):
    admin = _login(client)
    _make_ds(client, admin, "管理员库", str(external_db))
    _make_flow(client, admin, "管理员流程", 1)

    user = _create_user(client, admin, "alice")
    user_token = _login(client, "alice", "pass123456")
    _make_ds(client, user_token, "爱丽丝库", str(external_db))
    _make_flow(client, user_token, "爱丽丝流程", 2)

    payload = _export(client, user_token)
    assert [f["name"] for f in payload["flows"]] == ["爱丽丝流程"]
    assert [ds["name"] for ds in payload["datasources"]] == ["爱丽丝库"]

    admin_payload = _export(client, admin)
    assert {f["name"] for f in admin_payload["flows"]} == {"管理员流程", "爱丽丝流程"}


# ---------- dry_run 预览 ----------


def test_import_dry_run_preview_no_changes(client, external_db):
    token = _login(client)
    _seed_full(client, token, external_db)
    payload = _export(client, token)

    # 同实例回导：dry_run 把全部同名资源标记为 conflict（不落库、不报错），
    # 前端据此让用户选择「报错 / 覆盖」
    r = _import(client, token, payload, dry_run=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dry_run"] is True
    counts = body["preview"]["counts"]
    assert counts["create"] == {"flows": 0, "datasources": 0, "schedules": 0}
    assert counts["overwrite"] == {"flows": 0, "datasources": 0, "schedules": 0}
    assert counts["conflict"] == {"flows": 1, "datasources": 2, "schedules": 1}
    assert [f["name"] for f in body["preview"]["flows"]] == ["销售报表"]
    assert len(body["preview"]["settings"]) == 0  # admin 无昵称/邮箱

    # dry_run 不落任何数据
    assert client.get("/api/flows", headers=_auth(token)).json().__len__() == 1
    assert client.get("/api/datasources", headers=_auth(token)).json().__len__() == 2
    assert client.get("/api/schedules", headers=_auth(token)).json().__len__() == 1


# ---------- 正式导入：新建 + ID 重映射 ----------


def test_import_creates_new_with_id_remapping(tmp_path, monkeypatch, external_db):
    # 实例 A：导出备份（数据源 id 1/2，流程 id 1，定时任务引用 flow 1）
    client_a = _make_client(tmp_path, monkeypatch, "a")
    token_a = _login(client_a)
    seeded = _seed_full(client_a, token_a, external_db)
    payload = _export(client_a, token_a)
    assert seeded["ds1"] == 1 and seeded["ds2"] == 2

    # 实例 B：先造一条无关数据源/流程占位，让新 id 与备份中的旧 id 错开
    client_b = _make_client(tmp_path, monkeypatch, "b")
    token_b = _login(client_b)
    _make_ds(client_b, token_b, "占位库", str(external_db))
    _make_flow(client_b, token_b, "占位流程", 1)

    # dry_run 预览（空环境 → 全部新建）
    r = _import(client_b, token_b, payload, dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["preview"]["counts"]["create"] == {"flows": 1, "datasources": 2, "schedules": 1}

    r = _import(client_b, token_b, payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == {"flows": 1, "datasources": 2, "schedules": 1}
    assert body["overwritten"] == {"flows": 0, "datasources": 0, "schedules": 0}

    flows = client_b.get("/api/flows", headers=_auth(token_b)).json()
    assert len(flows) == 2
    restored = [f for f in flows if f["name"] == "销售报表"][0]
    assert restored["id"] == 2  # 占位流程占了 id 1

    dsl = client_b.get(f"/api/flows/{restored['id']}/dsl", headers=_auth(token_b)).json()
    # ID 重映射：备份中 datasource_id=1 → 新实例中指向新数据源 id 2（占位库占 1）
    assert dsl["nodes"][0]["config"]["datasource_id"] == 2

    ds_list = client_b.get("/api/datasources", headers=_auth(token_b)).json()
    by_name = {ds["name"]: ds for ds in ds_list}
    assert by_name["本地库"]["id"] == 2 and by_name["只读库"]["id"] == 3

    # 数据源密码密文随备份恢复（同实例可解密还原）
    from app.db import SessionLocal
    from app.models import DataSource
    from app.security import decrypt_secret

    with SessionLocal() as db:
        row = db.query(DataSource).filter(DataSource.name == "本地库").first()
        assert row.password_encrypted
        assert decrypt_secret(row.password_encrypted) == "s3cret-pw"

    # 版本历史恢复：发布版本 v1 可查
    versions = client_b.get(f"/api/flows/{restored['id']}/versions", headers=_auth(token_b)).json()
    assert [v["version"] for v in versions] == ["v1"]

    # 定时任务 flow_id 重映射 + 启用后 next_run_at 已重算
    scheds = client_b.get("/api/schedules", headers=_auth(token_b)).json()
    assert len(scheds) == 1
    assert scheds[0]["flow_id"] == restored["id"]
    assert scheds[0]["version"] == "v1"
    assert scheds[0]["next_run_at"] is not None


# ---------- 冲突策略 ----------


def test_import_conflict_error_mode_409(client, external_db):
    token = _login(client)
    _seed_full(client, token, external_db)
    payload = _export(client, token)

    # 同名流程已存在（名称冲突 → mode=error 报 409，不落任何数据）
    r = _import(client, token, payload)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert any(d["kind"] == "flow" and d["name"] == "销售报表" for d in detail)
    assert any(d["kind"] == "datasource" and d["name"] == "本地库" for d in detail)

    flows = client.get("/api/flows", headers=_auth(token)).json()
    assert len(flows) == 1
    assert flows[0]["description"] == "流程备注"  # 未被覆盖

    # dry_run 时冲突不报错，而是进入预览（前端据此让用户选择模式）
    r = _import(client, token, payload, dry_run=True)
    assert r.status_code == 200, r.text
    counts = r.json()["preview"]["counts"]
    assert counts["conflict"] == {"flows": 1, "datasources": 2, "schedules": 1}


def test_import_overwrite_mode_updates_in_place(client, external_db):
    token = _login(client)
    # 现有环境：同名流程「销售报表」引用旧库「旧库」（非备份中的数据源名）
    old_ds = _make_ds(client, token, "旧库", str(external_db))
    old_flow = _make_flow(client, token, "销售报表", old_ds)

    # 从「另一台机器」带一份备份回来（数据源名不同 → 新建；流程同名 → 覆盖）
    payload = {
        "format": "datasail-backup",
        "schema_version": 1,
        "exported_at": "2026-08-10T00:00:00+00:00",
        "flows": [
            {
                "id": 1, "name": "销售报表", "description": "新描述",
                "dsl": _make_flow_dsl(1), "current_version": "v1",
                "archived": False, "starred": False,
                "versions": [{"version": "v1", "dsl": _make_flow_dsl(1)}],
            }
        ],
        "datasources": [
            {"id": 1, "name": "本地库", "db_type": "sqlite", "host": "", "port": 0,
             "database": "", "username": "", "options": {"path": str(external_db)},
             "tags": [], "has_password": False, "password_encrypted": None}
        ],
        "schedules": [
            {"id": 1, "name": "每日任务", "flow_id": 1, "version": "v1",
             "cron": "0 9 * * *", "params": {}, "enabled": True,
             "max_retries": 0, "retry_delay_minutes": 5}
        ],
        "settings": [],
    }
    r = _import(client, token, payload, mode="overwrite")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == {"flows": 0, "datasources": 1, "schedules": 1}
    assert body["overwritten"] == {"flows": 1, "datasources": 0, "schedules": 0}

    flows = client.get("/api/flows", headers=_auth(token)).json()
    assert len(flows) == 1
    assert flows[0]["id"] == old_flow  # 覆盖保留原 id（开放端口 URL 不失效）
    assert flows[0]["description"] == "新描述"
    assert flows[0]["current_version"] == "v1"

    dsl = client.get(f"/api/flows/{old_flow}/dsl", headers=_auth(token)).json()
    # 备份中 datasource_id=1 → 新建的「本地库」id 2（旧库占 1）
    assert dsl["nodes"][0]["config"]["datasource_id"] == 2

    versions = client.get(f"/api/flows/{old_flow}/versions", headers=_auth(token)).json()
    assert [v["version"] for v in versions] == ["v1"]

    scheds = client.get("/api/schedules", headers=_auth(token)).json()
    assert len(scheds) == 1
    assert scheds[0]["flow_id"] == old_flow
    assert scheds[0]["name"] == "每日任务"


# ---------- 校验失败 422 与逐条错误 ----------


def test_import_validation_422_with_per_item_errors(client, external_db):
    token = _login(client)

    # 信封校验：非备份文件
    r = _import(client, token, {"format": "something-else", "schema_version": 1})
    assert r.status_code == 422
    assert "不是 DataSail 备份文件" in r.json()["detail"]

    # 信封校验：schema 版本不兼容
    r = _import(client, token, {"format": "datasail-backup", "schema_version": 99})
    assert r.status_code == 422
    assert "schema_version" in r.json()["detail"]

    # 逐条校验：DSL 缺失 nodes
    bad = {
        "format": "datasail-backup", "schema_version": 1,
        "flows": [{"name": "坏流程", "dsl": {"nodes": "not-a-list"}}],
    }
    r = _import(client, token, bad)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert isinstance(detail, list)
    assert any(d["item"] == "flows[0]" and "坏流程" in d["error"] for d in detail)

    # 逐条校验：定时任务引用不在备份中的流程
    bad = {
        "format": "datasail-backup", "schema_version": 1,
        "flows": [], "datasources": [],
        "schedules": [{"name": "幽灵任务", "flow_id": 99, "version": "v1", "cron": "0 9 * * *"}],
    }
    r = _import(client, token, bad)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert any(d["item"] == "schedules[0]" and "不在备份中" in d["error"] for d in detail)

    # 逐条校验：定时任务引用备份中未发布的版本
    bad = {
        "format": "datasail-backup", "schema_version": 1,
        "flows": [{"id": 1, "name": "草稿流程", "dsl": _make_flow_dsl(), "versions": []}],
        "schedules": [{"name": "幽灵任务", "flow_id": 1, "version": "v1", "cron": "0 9 * * *"}],
    }
    r = _import(client, token, bad)
    assert r.status_code == 422
    assert any(d["item"] == "schedules[0]" and "版本 v1" in d["error"] for d in r.json()["detail"])

    # mode 非法 → 422（Pydantic pattern）
    r = _import(client, token, {"format": "datasail-backup", "schema_version": 1}, mode="merge")
    assert r.status_code == 422


def test_import_ignores_plaintext_password_and_restores_encrypted(client, external_db):
    token = _login(client)
    payload = {
        "format": "datasail-backup", "schema_version": 1,
        "flows": [],
        "datasources": [
            {"name": "明文库", "db_type": "sqlite", "options": {"path": str(external_db)},
             "password": "hunter2", "password_encrypted": None},
            {"name": "密文库", "db_type": "sqlite", "options": {"path": str(external_db)},
             "password_encrypted": "not-a-valid-fernet-token"},
        ],
        "schedules": [], "settings": [],
    }
    r = _import(client, token, payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"]["datasources"] == 2
    msgs = [w["message"] for w in body["warnings"]]
    assert any("明文密码" in m for m in msgs)
    assert any("无法解密" in m for m in msgs)

    ds_list = client.get("/api/datasources", headers=_auth(token)).json()
    assert len(ds_list) == 2
    # 明文密码被忽略、坏密文被置空：落库均为空密码
    from app.db import SessionLocal
    from app.models import DataSource

    with SessionLocal() as db:
        rows = {r.name: r for r in db.query(DataSource).all()}
        assert rows["明文库"].password_encrypted == ""
        assert rows["密文库"].password_encrypted == ""


# ---------- 归属 ----------


def test_import_owner_is_importer(tmp_path, monkeypatch, external_db):
    client_a = _make_client(tmp_path, monkeypatch, "a")
    admin_a = _login(client_a)
    _make_ds(client_a, admin_a, "本地库", str(external_db))
    _make_flow(client_a, admin_a, "销售报表", 1)
    payload = _export(client_a, admin_a)

    client_b = _make_client(tmp_path, monkeypatch, "b")
    admin_b = _login(client_b)
    alice = _create_user(client_b, admin_b, "alice")
    alice_token = _login(client_b, "alice", "pass123456")

    r = _import(client_b, alice_token, payload)
    assert r.status_code == 200, r.text

    # 导入资源归属导入者：alice 能看到，且 owner 是 alice
    flows = client_b.get("/api/flows", headers=_auth(alice_token)).json()
    assert len(flows) == 1
    assert flows[0]["owner_id"] == alice["id"]
    ds_list = client_b.get("/api/datasources", headers=_auth(alice_token)).json()
    assert len(ds_list) == 1
    assert ds_list[0]["owner_id"] == alice["id"]

    # 导入的资源可打开（dsl 可读、版本可查）
    assert client_b.get(f"/api/flows/{flows[0]['id']}/dsl", headers=_auth(alice_token)).status_code == 200

    # alice 再导出：资源闭环
    again = _export(client_b, alice_token)
    assert [f["name"] for f in again["flows"]] == ["销售报表"]


# ---------- Run41-B：调度链下游随备份往返 ----------


def test_import_restores_downstream_chain_with_flow_remap(tmp_path, monkeypatch, external_db):
    """链调度 A→B 导出→导入：downstream_flow_id 随备份往返并按 old→new 重映射。"""
    client_a = _make_client(tmp_path, monkeypatch, "a")
    admin_a = _login(client_a)
    ds = _make_ds(client_a, admin_a, "本地库", str(external_db))
    a_id = _make_flow(client_a, admin_a, "链上游A", ds)
    b_id = _make_flow(client_a, admin_a, "链下游B", ds)
    for fid in (a_id, b_id):
        assert client_a.post(f"/api/flows/{fid}/publish", headers=_auth(admin_a)).status_code == 200
    r = client_a.post(
        "/api/schedules",
        json={"name": "链调度", "flow_id": a_id, "version": "v1", "cron": "0 9 * * *",
              "enabled": True, "downstream_flow_id": b_id},
        headers=_auth(admin_a),
    )
    assert r.status_code == 201, r.text
    assert r.json()["downstream_flow_id"] == b_id

    payload = _export(client_a, admin_a)
    sched = payload["schedules"][0]
    assert sched["downstream_flow_id"] == b_id  # 导出含链字段

    client_b = _make_client(tmp_path, monkeypatch, "b")
    admin_b = _login(client_b)
    r = _import(client_b, admin_b, payload)
    assert r.status_code == 200, r.text
    assert r.json()["created"]["schedules"] == 1

    rows = client_b.get("/api/schedules", headers=_auth(admin_b)).json()
    assert len(rows) == 1
    # 导入后链指向新实例中的 B（flow_id 已重映射，不再是备份里的旧 id）
    flows = client_b.get("/api/flows", headers=_auth(admin_b)).json()
    new_b = next(f for f in flows if f["name"] == "链下游B")
    assert rows[0]["downstream_flow_id"] == new_b["id"]
    assert rows[0]["downstream_flow_name"] == "链下游B"

    # 旧备份（无 downstream 字段）导入 → 默认 None 不触发下游
    del payload["schedules"][0]["downstream_flow_id"]
    client_c = _make_client(tmp_path, monkeypatch, "c")
    admin_c = _login(client_c)
    r = _import(client_c, admin_c, payload)
    assert r.status_code == 200, r.text
    rows_c = client_c.get("/api/schedules", headers=_auth(admin_c)).json()
    assert rows_c[0]["downstream_flow_id"] is None
