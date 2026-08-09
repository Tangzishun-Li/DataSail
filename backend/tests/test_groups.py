"""C5 节点分组 DSL 校验集成测试。

覆盖验收点：
- 老流程（无 groups）保存/发布不受影响
- groups 引用不存在的节点 → 422
- group id 重复 → 422
- groups 随 DSL 原样持久化（存储层不丢键）
- 复制流程（duplicate）时 group.node_ids 随节点 id 重映射
"""
from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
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


def _base_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {
                "id": "n2",
                "type": "sql_source",
                "label": "查询",
                "config": {"datasource_id": 1, "sql": "SELECT * FROM t", "params": {}},
                "position": {"x": 300, "y": 80},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 600, "y": 80}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _create_flow(client, token: str, dsl: dict) -> int:
    r = client.post("/api/flows", json={"name": "分组测试", "description": "", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_old_flow_without_groups_still_works(client, external_db):
    """老流程（无 groups 键）创建/发布行为不变。"""
    token = _login(client)
    dsl = _base_dsl()
    flow_id = _create_flow(client, token, dsl)

    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text

    r = client.get(f"/api/flows/{flow_id}/dsl", headers=_auth(token))
    assert r.status_code == 200
    assert "groups" not in r.json() or r.json().get("groups") in (None, [])


def test_groups_saved_and_validated(client, external_db):
    """合法 groups 随 DSL 持久化；引用不存在节点 → 422；group id 重复 → 422。"""
    token = _login(client)
    dsl = _base_dsl()
    dsl["groups"] = [
        {"id": "g1", "label": "数据准备", "color": "#3b82f6", "node_ids": ["n1", "n2"], "collapsed": False}
    ]
    flow_id = _create_flow(client, token, dsl)

    r = client.get(f"/api/flows/{flow_id}/dsl", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["groups"][0]["label"] == "数据准备"
    assert r.json()["groups"][0]["node_ids"] == ["n1", "n2"]

    # 发布也接受（分组不参与引擎执行）
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text

    # 引用不存在的节点 → 422（保存路径）
    bad = _base_dsl()
    bad["groups"] = [{"id": "g1", "label": "坏分组", "color": "#ef4444", "node_ids": ["n9"]}]
    r = client.post("/api/flows", json={"name": "坏分组", "description": "", "dsl": bad}, headers=_auth(token))
    assert r.status_code == 422
    assert "n9" in r.text

    # group id 重复 → 422
    dup = _base_dsl()
    dup["groups"] = [
        {"id": "g1", "label": "a", "color": "#3b82f6", "node_ids": ["n1"]},
        {"id": "g1", "label": "b", "color": "#3b82f6", "node_ids": ["n2"]},
    ]
    r = client.post("/api/flows", json={"name": "重复分组", "description": "", "dsl": dup}, headers=_auth(token))
    assert r.status_code == 422
    assert "唯一" in r.text


def test_duplicate_remaps_group_node_ids(client, external_db):
    """复制流程：分组引用的节点 id 必须随新节点 id 一起重映射。"""
    token = _login(client)
    dsl = _base_dsl()
    dsl["groups"] = [{"id": "g1", "label": "链路", "color": "#10b981", "node_ids": ["n1", "n2", "n3"]}]
    flow_id = _create_flow(client, token, dsl)

    r = client.post(f"/api/flows/{flow_id}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    copy_id = r.json()["id"]

    r = client.get(f"/api/flows/{copy_id}/dsl", headers=_auth(token))
    assert r.status_code == 200
    copied = r.json()
    old_ids = {n["id"] for n in _base_dsl()["nodes"]}
    new_ids = {n["id"] for n in copied["nodes"]}
    assert not (old_ids & new_ids)  # 节点 id 全部重生成
    g = copied["groups"][0]
    assert len(g["node_ids"]) == 3
    assert set(g["node_ids"]) <= new_ids  # 分组引用指向新 id
    # 分组引用仍指向真实存在的节点
    valid_ids = {n["id"] for n in copied["nodes"]}
    assert all(nid in valid_ids for nid in g["node_ids"])


def test_share_and_import_keep_groups(client, external_db):
    """分享视图与导入包保留 groups（脱敏只擦节点配置，不碰分组）。"""
    token = _login(client)
    dsl = _base_dsl()
    dsl["groups"] = [{"id": "g1", "label": "主链路", "color": "#8b5cf6", "node_ids": ["n1", "n3"]}]
    flow_id = _create_flow(client, token, dsl)

    # 分享（公开只读，无需鉴权）
    r = client.post(f"/api/flows/{flow_id}/share", json={"expires_in_days": 1}, headers=_auth(token))
    assert r.status_code == 200, r.text
    share_token = r.json()["token"]

    r = client.get(f"/share/{share_token}")
    assert r.status_code == 200, r.text
    shared = r.json()
    assert shared["dsl"].get("groups", [{}])[0].get("label") == "主链路"

    # 导出包 → 导入新流程 → groups 仍在
    r = client.get(f"/api/flows/{flow_id}/export", headers=_auth(token))
    assert r.status_code == 200, r.text
    pkg = r.json()
    assert pkg["format"] == "datasail-flow"

    files = {"file": ("flow.json", json.dumps(pkg).encode(), "application/json")}
    r = client.post("/api/flows/import", files=files, headers=_auth(token))
    assert r.status_code == 201, r.text
    imported_id = r.json()["flow"]["id"]
    r = client.get(f"/api/flows/{imported_id}/dsl", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["groups"][0]["node_ids"] == ["n1", "n3"]
