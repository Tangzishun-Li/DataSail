"""Run40-E 结果列数据脱敏：数据源级 mask_fields 配置校验 + 输出层打码。

覆盖验收：
- mask_fields 创建/更新/列表回显 + 非法配置 422（非字符串 / 空串元素 / 非数组）
- 复制数据源（duplicate）携带 mask_fields
- 表结构浏览接口返回 mask_fields
- 输出层脱敏：手机号 / 身份证 / 邮箱模式断言；glob 匹配（phone* 命中 phone1/phone2）；
  未匹配模式整值打码 ****；非脱敏列原样
- join 键不受影响（join 使用原始值，输出层才打码）
- 开放端口响应含脱敏值；导出 CSV 脱敏透传
"""
from __future__ import annotations

import io
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.engine import Edge, Engine, Flow, Node


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret-0123456789abcdef")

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


def _create(client, token, **over):
    body = {"name": "订单库", "db_type": "sqlite", "options": {"path": "/tmp/x.db"}}
    body.update(over)
    r = client.post("/api/datasources", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 配置校验 ----------


def test_mask_fields_create_roundtrip(client):
    """创建带 mask_fields → 响应与列表都返回；缺省默认 []。"""
    token = _login(client)
    ds = _create(client, token, mask_fields=["phone*", "id_card", "email"])
    assert ds["mask_fields"] == ["phone*", "id_card", "email"]

    listed = client.get("/api/datasources", headers=_auth(token)).json()
    assert listed[0]["mask_fields"] == ["phone*", "id_card", "email"]

    plain = _create(client, token, name="无脱敏库")
    assert plain["mask_fields"] == []


def test_mask_fields_patch(client):
    """PATCH 更新 mask_fields；不带 / null 保持不变。"""
    token = _login(client)
    ds = _create(client, token, mask_fields=["phone"])
    r = client.patch(
        f"/api/datasources/{ds['id']}", json={"mask_fields": ["phone*", "email"]}, headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    assert r.json()["mask_fields"] == ["phone*", "email"]

    r = client.patch(f"/api/datasources/{ds['id']}", json={"name": "改名"}, headers=_auth(token))
    assert r.json()["mask_fields"] == ["phone*", "email"]  # 未带 → 不变

    r = client.patch(f"/api/datasources/{ds['id']}", json={"mask_fields": None}, headers=_auth(token))
    assert r.json()["mask_fields"] == ["phone*", "email"]  # null → 不变


@pytest.mark.parametrize("bad", ["phone", ["phone", ""], ["phone", 2], [None], [""]])
def test_mask_fields_invalid_create_422(client, bad):
    token = _login(client)
    r = client.post(
        "/api/datasources",
        json={"name": "坏配置", "db_type": "sqlite", "mask_fields": bad},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("bad", ["phone", ["phone", ""], ["phone", 2], [""]])
def test_mask_fields_invalid_patch_422(client, bad):
    token = _login(client)
    ds = _create(client, token)
    r = client.patch(
        f"/api/datasources/{ds['id']}", json={"mask_fields": bad}, headers=_auth(token)
    )
    assert r.status_code == 422, r.text


def test_duplicate_copies_mask_fields(client):
    """复制数据源：mask_fields（合规配置）一并复制，密码不复制。"""
    token = _login(client)
    ds = _create(client, token, mask_fields=["phone*", "email"])
    r = client.post(f"/api/datasources/{ds['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["mask_fields"] == ["phone*", "email"]
    assert "password_encrypted" not in copy  # 响应不回显密文


def test_tables_endpoint_returns_mask_fields(client, tmp_path):
    """表结构浏览接口返回 mask_fields（前端浏览标注 🔒 依据）。"""
    token = _login(client)
    ext = tmp_path / "ext.db"
    conn = sqlite3.connect(ext)
    conn.execute("CREATE TABLE t (phone1 TEXT, phone2 TEXT, id_card TEXT, email TEXT, name TEXT)")
    conn.commit()
    conn.close()
    ds = _create(client, token, name="脱敏库", options={"path": str(ext)}, mask_fields=["phone*", "id_card"])
    r = client.get(f"/api/datasources/{ds['id']}/tables", headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["mask_fields"] == ["phone*", "id_card"]
    assert {c["name"] for c in data["tables"][0]["columns"]} == {"phone1", "phone2", "id_card", "email", "name"}


def test_existing_db_migrates_mask_fields_column(tmp_path, monkeypatch):
    """存量库（无 mask_fields 列）init_db 自动补列，NULL → 序列化为 []。"""
    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
            nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
            created_at DATETIME
        );
        CREATE TABLE datasources (
            id INTEGER PRIMARY KEY, name VARCHAR(128), db_type VARCHAR(16),
            host VARCHAR(128), port INTEGER, database VARCHAR(128), username VARCHAR(128),
            password_encrypted TEXT, options JSON, tags JSON, owner_id INTEGER, created_at DATETIME
        );
        INSERT INTO datasources (id, name, db_type, host, port, database, username, password_encrypted, options)
        VALUES (1, '存量旧库', 'sqlite', '', 0, '', '', '', '{}');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    c = TestClient(app)
    token = _login(c)
    r = c.get("/api/datasources", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = r.json()
    assert rows[0]["name"] == "存量旧库"
    assert rows[0]["mask_fields"] == []


# ---------- 引擎输出层脱敏 ----------


@pytest.fixture()
def masked_db(tmp_path):
    """带敏感列的外部 SQLite 库：手机号 / 身份证 / 邮箱 / 普通列。"""
    db_path = tmp_path / "masked.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            phone1 TEXT,
            phone2 TEXT,
            id_card TEXT,
            email TEXT,
            name TEXT,
            amount REAL
        );
        INSERT INTO users (phone1, phone2, id_card, email, name, amount) VALUES
            ('13812341234', '13900001111', '11010119900307123X', 'alice@example.com', '张三', 100.5),
            ('13755556666', '13644443333', '310101198505051234', 'bob@corp.cn', '李四', 200.0),
            ('not-a-phone', '12345', 'short', 'bad-email', '王五', 300.0);
        """
    )
    conn.commit()
    conn.close()
    return db_path


def _flow(name, nodes, edges) -> Flow:
    return Flow(id=1, name=name, nodes=nodes, edges=edges)


def _masked_engine(masked_db, mask_fields: list[str]):
    """构造带 mask_provider 的引擎（datasource_id=1 → mask_fields）。"""
    from sqlalchemy import create_engine

    engine = Engine(
        connection_provider=lambda ds_id: create_engine(f"sqlite:///{masked_db}"),
        mask_provider=lambda ds_id: mask_fields if ds_id == 1 else [],
    )
    return engine


def test_output_masks_phone_idcard_email(masked_db):
    """输出节点：手机号 / 身份证 / 邮箱按模式打码，普通列原样。"""
    engine = _masked_engine(masked_db, ["phone*", "id_card", "email"])
    f = _flow("mask", [
        Node(id="s", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT phone1, id_card, email, name, amount FROM users",
        }),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="s", target="o"),
    ])
    result = engine.run(f)
    assert result.error is None
    out = result.output
    assert out["_masked_columns"] == ["email", "id_card", "phone1"]
    rows = out["records"]
    assert rows[0]["phone1"] == "138****1234"
    assert rows[0]["id_card"] == "110***********123X"
    assert rows[0]["email"] == "a***@example.com"
    assert rows[0]["name"] == "张三"  # 非脱敏列原样
    assert rows[0]["amount"] == 100.5


def test_glob_matches_phone1_phone2(masked_db):
    """glob 匹配：phone* 命中 phone1/phone2 两列。"""
    engine = _masked_engine(masked_db, ["phone*"])
    f = _flow("mask-glob", [
        Node(id="s", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT phone1, phone2 FROM users",
        }),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="s", target="o"),
    ])
    result = engine.run(f)
    assert result.error is None
    rows = result.output["records"]
    assert rows[0]["phone1"] == "138****1234"
    assert rows[0]["phone2"] == "139****1111"
    assert result.output["_masked_columns"] == ["phone1", "phone2"]


def test_unmatched_pattern_fully_masked(masked_db):
    """未匹配任何模式的值整值打码 ****。"""
    engine = _masked_engine(masked_db, ["phone1"])
    f = _flow("mask-unmatched", [
        Node(id="s", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT phone1 FROM users",
        }),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="s", target="o"),
    ])
    result = engine.run(f)
    assert result.error is None
    rows = result.output["records"]
    assert rows[0]["phone1"] == "138****1234"
    assert rows[1]["phone1"] == "137****6666"
    assert rows[2]["phone1"] == "****"  # 'not-a-phone' 未匹配 → 整值打码


def test_join_key_uses_raw_values(masked_db):
    """join 键不受影响：join 用原始值匹配（输出层才打码，计算链保持原始值）。"""
    engine = _masked_engine(masked_db, ["phone1"])
    f = _flow("mask-join", [
        Node(id="a", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT id, phone1 FROM users WHERE id <= 2",
        }),
        Node(id="b", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT id AS bid, phone1 AS bphone FROM users WHERE id <= 2",
        }),
        Node(id="j", type="join", config={
            "join_type": "inner",
            "left_node": "a",
            "left_key": "phone1",
            "right_node": "b",
            "right_key": "bphone",
        }),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="a", target="j"),
        Edge(id="e2", source="b", target="j"),
        Edge(id="e3", source="j", target="o"),
    ])
    result = engine.run(f)
    assert result.error is None
    rows = result.output["records"]
    # join 用原始手机号匹配成功（2 行），输出层 phone1 打码
    assert len(rows) == 2
    assert rows[0]["phone1"] == "138****1234"
    assert rows[0]["id"] == 1


def test_output_node_field_projection_masks_source(masked_db):
    """输出节点字段裁剪/重命名：按源字段名判定脱敏（as_ 重命名不绕过）。"""
    engine = _masked_engine(masked_db, ["phone1", "email"])
    f = _flow("mask-proj", [
        Node(id="s", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT phone1, email, name FROM users LIMIT 1",
        }),
        Node(id="o", type="output", config={"fields": [
            {"field": "phone1", "as": "mobile"},
            {"field": "email"},
            {"field": "name"},
        ]}),
    ], [
        Edge(id="e1", source="s", target="o"),
    ])
    result = engine.run(f)
    assert result.error is None
    out = result.output
    assert out["_masked_columns"] == ["email", "mobile"]  # 输出列名（as_ 后）
    row = out["records"][0]
    assert row["mobile"] == "138****1234"
    assert row["email"] == "a***@example.com"
    assert row["name"] == "张三"


def test_node_output_frame_masked_for_output_node(masked_db):
    """输出节点自身帧同样打码（试运行面板节点输出不泄漏明文）；sql_source 帧保持原始值。"""
    engine = _masked_engine(masked_db, ["phone1"])
    f = _flow("mask-frames", [
        Node(id="s", type="sql_source", config={
            "datasource_id": 1,
            "sql": "SELECT phone1, name FROM users LIMIT 1",
        }),
        Node(id="o", type="output", config={}),
    ], [
        Edge(id="e1", source="s", target="o"),
    ])
    result = engine.run(f)
    assert result.error is None
    # 计算链原始值：sql_source 帧不变
    assert result.node_outputs["s"].records[0]["phone1"] == "13812341234"
    # 输出节点帧已打码
    assert result.node_outputs["o"].records[0]["phone1"] == "138****1234"


# ---------- 开放端口 / 导出 ----------


def _setup_open_flow(client, token, masked_db, mask_fields):
    """数据源（含 mask_fields）+ 流程 + 发布 v1 + Key。返回 (raw_key, flow_id)。"""
    client.post(
        "/api/datasources",
        json={"name": "脱敏库", "db_type": "sqlite", "options": {"path": str(masked_db)}, "mask_fields": mask_fields},
        headers=_auth(token),
    )
    r = client.post(
        "/api/flows",
        json={
            "name": "脱敏查询",
            "dsl": {
                "nodes": [
                    {"id": "n1", "type": "sql_source", "label": "查用户", "config": {
                        "datasource_id": 1,
                        "sql": "SELECT phone1, email, name FROM users LIMIT 2",
                    }},
                    {"id": "n2", "type": "output", "label": "输出", "config": {}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            },
        },
        headers=_auth(token),
    )
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    r = client.post(
        "/api/apikeys",
        json={"name": "测试key", "flow_id": flow_id, "rate_limit_per_minute": 60},
        headers=_auth(token),
    )
    return r.json()["key"], flow_id


def test_open_endpoint_returns_masked_values(client, tmp_path, monkeypatch):
    """开放端口响应含脱敏值（输出层打码透传）。"""
    masked_db = tmp_path / "m.db"
    conn = sqlite3.connect(masked_db)
    conn.execute("CREATE TABLE users (phone1 TEXT, email TEXT, name TEXT)")
    conn.execute("INSERT INTO users VALUES ('13812341234', 'alice@example.com', '张三')")
    conn.commit()
    conn.close()

    token = _login(client)
    raw_key, flow_id = _setup_open_flow(client, token, masked_db, ["phone1", "email"])
    r = client.get(
        f"/api/open/{flow_id}/v1",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    row = result["records"][0]
    assert row["phone1"] == "138****1234"
    assert row["email"] == "a***@example.com"
    assert row["name"] == "张三"
    assert result["_masked_columns"] == ["email", "phone1"]


def test_export_csv_masked(client, tmp_path):
    """导出 CSV 脱敏透传：快照由 output 结果构建，CSV 单元格为打码值。"""
    masked_db = tmp_path / "m.db"
    conn = sqlite3.connect(masked_db)
    conn.execute("CREATE TABLE users (phone1 TEXT, email TEXT, name TEXT)")
    conn.execute("INSERT INTO users VALUES ('13812341234', 'alice@example.com', '张三')")
    conn.commit()
    conn.close()

    token = _login(client)
    raw_key, flow_id = _setup_open_flow(client, token, masked_db, ["phone1", "email"])
    r = client.get(
        f"/api/open/{flow_id}/v1",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert r.status_code == 200, r.text
    run_id = r.json()["meta"].get("run_id")
    assert run_id, "开放调用应落运行历史（meta.run_id 回显）"

    r = client.get(f"/api/runs/{run_id}/export?format=csv", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.content.decode("utf-8-sig")
    assert "138****1234" in body
    assert "a***@example.com" in body
    assert "13812341234" not in body  # 原始手机号不得出现在 CSV
    assert "alice@example.com" not in body
