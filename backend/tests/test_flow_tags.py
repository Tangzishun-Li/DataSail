"""Run31-D 流程标签：tags 增改查 + 规范化 + tag 过滤 + 导出导入携带 + 存量库迁移。

覆盖：创建带标签 / 缺省 [] / 列表返回 / 规范化（trim/空过滤/去重）/ PUT 改标签 /
PATCH 改标签（null 不变 / [] 清空）/ 非字符串元素 422 / list?tag= 单值与多值 AND 过滤 /
导出包携带 tags / 导入携带 tags（旧包缺失容错）/ 存量库（无 tags 列）迁移补列。
"""
from __future__ import annotations

import io
import json
import sqlite3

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


BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}


def _create(client, token, **over):
    body = {"name": "流程", "dsl": BLANK_DSL}
    body.update(over)
    r = client.post("/api/flows", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def test_create_with_tags_roundtrip(client):
    """创建带标签 → 响应与列表都返回 tags；空标签数组默认 []。"""
    token = _login(client)
    flow = _create(client, token, name="报表流程", tags=["报表", "订单域"])
    assert flow["tags"] == ["报表", "订单域"]

    listed = client.get("/api/flows", headers=_auth(token)).json()
    assert listed[0]["tags"] == ["报表", "订单域"]

    # 不带 tags → 默认 []
    plain = _create(client, token, name="无标签流程")
    assert plain["tags"] == []


def test_tags_normalization(client):
    """trim / 空串过滤 / 去重（保序）在创建与 PATCH 时统一应用。"""
    token = _login(client)
    flow = _create(client, token, tags=[" 报表 ", "", "报表", " 订单 ", "报表"])
    assert flow["tags"] == ["报表", "订单"]

    r = client.patch(
        f"/api/flows/{flow['id']}", json={"tags": [" 日志 ", "日志", "", "审计"]}, headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["日志", "审计"]


def test_put_updates_tags(client):
    """PUT（全量保存，编辑器路径）携带 tags 覆盖旧值；缺省 tags → []。"""
    token = _login(client)
    flow = _create(client, token, tags=["报表"])
    r = client.put(
        f"/api/flows/{flow['id']}",
        json={"name": "改名", "description": "d", "dsl": BLANK_DSL, "tags": ["生产"]},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["生产"]

    # 旧客户端 PUT 不带 tags → 回落 []（覆盖语义，与创建缺省一致）
    r = client.put(
        f"/api/flows/{flow['id']}", json={"name": "再改", "description": "d", "dsl": BLANK_DSL},
        headers=_auth(token),
    )
    assert r.json()["tags"] == []


def test_patch_tags(client):
    """局部更新：改标签生效；PATCH 不带 tags / 传 null → 标签不变；空数组 → 清空。"""
    token = _login(client)
    flow = _create(client, token, tags=["测试"])

    r = client.patch(f"/api/flows/{flow['id']}", json={"tags": ["生产"]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["生产"]

    # 不带 tags → 不变
    r = client.patch(f"/api/flows/{flow['id']}", json={"name": "改名"}, headers=_auth(token))
    assert r.json()["tags"] == ["生产"]
    assert r.json()["name"] == "改名"

    # null → 不变（不被置成 NULL）
    r = client.patch(f"/api/flows/{flow['id']}", json={"tags": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["生产"]

    # 空数组 → 清空
    r = client.patch(f"/api/flows/{flow['id']}", json={"tags": []}, headers=_auth(token))
    assert r.json()["tags"] == []


@pytest.mark.parametrize(
    "bad_tags",
    [
        "报表",  # 字符串整体
        123,  # 数字
        ["报表", 1],  # 数组含非字符串元素
        ["a", None],
    ],
)
def test_create_invalid_tags_422(client, bad_tags):
    token = _login(client)
    r = client.post(
        "/api/flows", json={"name": "坏标签", "dsl": BLANK_DSL, "tags": bad_tags}, headers=_auth(token)
    )
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("bad_tags", ["报表", ["a", 2], [True]])
def test_patch_invalid_tags_422(client, bad_tags):
    token = _login(client)
    flow = _create(client, token)
    r = client.patch(f"/api/flows/{flow['id']}", json={"tags": bad_tags}, headers=_auth(token))
    assert r.status_code == 422, r.text


def test_list_tag_filter(client):
    """?tag= 单值单选；?tag=a&tag=b 多值 AND——流程须同时包含全部指定标签。"""
    token = _login(client)
    a = _create(client, token, name="报表A", tags=["报表"])
    b = _create(client, token, name="订单B", tags=["订单"])
    c = _create(client, token, name="综合C", tags=["报表", "订单"])

    names = lambda items: {f["id"]: f["name"] for f in items}  # noqa: E731

    listed = client.get("/api/flows", headers=_auth(token)).json()
    assert len(listed) == 3

    r = client.get("/api/flows?tag=报表", headers=_auth(token)).json()
    assert names(r) == {a["id"]: "报表A", c["id"]: "综合C"}

    r = client.get("/api/flows?tag=订单", headers=_auth(token)).json()
    assert names(r) == {b["id"]: "订单B", c["id"]: "综合C"}

    # 多值 AND：仅同时含两个标签的流程
    r = client.get("/api/flows?tag=报表&tag=订单", headers=_auth(token)).json()
    assert names(r) == {c["id"]: "综合C"}

    # 不存在的标签 → 空列表（不报错）
    r = client.get("/api/flows?tag=不存在的", headers=_auth(token)).json()
    assert r == []

    # 空白 tag 忽略（?tag= 空串不参与过滤）
    r = client.get("/api/flows?tag=", headers=_auth(token)).json()
    assert len(r) == 3

    # 归档/回收站筛选与 tag 过滤叠加
    client.patch(f"/api/flows/{b['id']}", json={"archived": True}, headers=_auth(token))
    r = client.get("/api/flows?archived=true&tag=订单", headers=_auth(token)).json()
    assert names(r) == {b["id"]: "订单B"}


def test_export_import_carries_tags(client):
    """导出包 flow.tags 携带标签；导入恢复标签；旧包（无 tags 字段）容错回落 []。"""
    token = _login(client)
    flow = _create(client, token, name="带标签流程", tags=["报表", "订单"])

    r = client.get(f"/api/flows/{flow['id']}/export", headers=_auth(token))
    assert r.status_code == 200
    pkg = json.loads(r.content)
    assert pkg["flow"]["tags"] == ["报表", "订单"]

    # 导出 → 导入：标签随包恢复
    r = client.post(
        "/api/flows/import",
        files={"file": ("f.json", io.BytesIO(json.dumps(pkg, ensure_ascii=False).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    imported = r.json()["flow"]
    assert imported["tags"] == ["报表", "订单"]

    # 旧包（无 tags）→ 回落 []
    legacy = {"format": "datasail-flow", "format_version": 1, "flow": {"name": "旧包", "dsl": BLANK_DSL}}
    r = client.post(
        "/api/flows/import",
        files={"file": ("old.json", io.BytesIO(json.dumps(legacy).encode()), "application/json")},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["flow"]["tags"] == []

    # 包内 tags 非法（非列表 / 含非字符串）→ 容错回落 []
    for bad in ("报表", ["报表", 1], 123):
        pkg2 = {"format": "datasail-flow", "format_version": 1, "flow": {"name": "坏包", "dsl": BLANK_DSL, "tags": bad}}
        r = client.post(
            "/api/flows/import",
            files={"file": ("bad.json", io.BytesIO(json.dumps(pkg2, ensure_ascii=False).encode()), "application/json")},
            headers=_auth(token),
        )
        assert r.status_code == 201, r.text
        assert r.json()["flow"]["tags"] == []


def test_duplicate_carries_tags(client):
    """复制流程：标签随副本携带。"""
    token = _login(client)
    flow = _create(client, token, name="原流程", tags=["报表"])
    r = client.post(f"/api/flows/{flow['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["tags"] == ["报表"]


def test_existing_db_migrates_tags_column(tmp_path, monkeypatch):
    """存量库（无 tags 列）init_db 后自动补列，旧数据 tags 为 NULL → 响应序列化为 []。

    模拟：先用旧版 schema 建表（flows 无 tags），插入一条存量记录，
    再走当前 init_db 迁移，验证列被补上且列表接口不 500。
    """
    meta_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(meta_db)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(256),
            nickname VARCHAR(64), email VARCHAR(128), is_admin BOOLEAN, is_active BOOLEAN,
            created_at DATETIME
        );
        CREATE TABLE flows (
            id INTEGER PRIMARY KEY, name VARCHAR(128), description TEXT, dsl JSON,
            current_version VARCHAR(16), archived BOOLEAN, starred BOOLEAN,
            deleted_at DATETIME, open_disabled BOOLEAN, owner_id INTEGER,
            created_at DATETIME, updated_at DATETIME
        );
        INSERT INTO flows (id, name, description, dsl, current_version, archived, starred, deleted_at, open_disabled)
        VALUES (1, '存量旧流程', '', '{"nodes": [], "edges": []}', 'v1', 0, 0, NULL, 0);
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

    client = TestClient(app)
    token = _login(client)

    # 存量行 tags 为 NULL：响应应序列化为 []（不 500）
    r = client.get("/api/flows", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["name"] == "存量旧流程"
    assert rows[0]["tags"] == []

    # 迁移后的库可以正常打标签
    r = client.post(
        "/api/flows",
        json={"name": "新流程", "dsl": BLANK_DSL, "tags": ["存量迁移后"]},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["tags"] == ["存量迁移后"]
