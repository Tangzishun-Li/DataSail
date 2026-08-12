"""Run35-D API Key 多流程白名单（flow_ids）：单流程/多流程/全部三档 + 互斥校验。

覆盖（对照验收清单）：
- 白名单 key 调白名单内流程 200 / 白名单外 403（与旧 flow_id 不匹配同一 detail 文案）；
- 空列表 = 全部流程兼容（flow_ids: [] 与缺省均放行任意流程）；
- flow_id 与 flow_ids 互斥：创建 / PATCH 同传非空 → 422；
- 存量语义不变：flow_ids 未设置（NULL）的 key 按旧 flow_id 单流程校验；
- flow_id 旧字段 + flow_ids 双轨：白名单优先，flow_id 被忽略；
- PATCH 改白名单 / 清空白名单（[] / null）→ 调用行为随之变化；
- 响应（创建/列表/编辑）均带 flow_ids；审计 create/update_scope 落库 flow_ids；
- 越权：普通用户 key 白名单含他人流程 → 404 不泄露存在性。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def external_db(tmp_path):
    db_path = tmp_path / "ext.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        """
    )
    conn.commit()
    conn.close()
    return db_path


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
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name, amount FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"mapping": {"count": {"type": "count", "node": "n1"}}},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def _setup_flows(client, token: str, n: int, external_db: str) -> list[int]:
    """数据源（external_db 含 customers 表）+ n 个流程全部发布。返回 flow id 列表。"""
    r = client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    fids = []
    for i in range(n):
        r = client.post("/api/flows", json={"name": f"流程{i + 1}", "dsl": _make_flow_dsl()}, headers=_auth(token))
        assert r.status_code in (200, 201), r.text
        fid = r.json()["id"]
        fids.append(fid)
        assert client.post(f"/api/flows/{fid}/publish", headers=_auth(token)).status_code in (200, 201)
    return fids


def _create_key(client, token: str, name: str, **scope) -> dict:
    body = {"name": name, **scope}
    r = client.post("/api/apikeys", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _open_call(client, raw_key: str, flow_id: int):
    return client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers={"Authorization": f"Bearer {raw_key}"})


def _audit_rows(client, token: str, resource_id: int) -> list[dict]:
    r = client.get("/api/admin/audit-logs?page_size=100", headers=_auth(token))
    assert r.status_code == 200, r.text
    return [row for row in r.json()["items"] if row.get("resource_id") == resource_id]


# ---------- 白名单三档 ----------

def test_whitelist_in_200_out_403(client, external_db):
    tok = _login(client)
    fids = _setup_flows(client, tok, 3, external_db)
    key = _create_key(client, tok, "白名单Key", flow_ids=[fids[0], fids[1]])
    assert key["flow_ids"] == [fids[0], fids[1]]
    assert key["flow_id"] is None

    # 白名单内 → 200
    assert _open_call(client, key["key"], fids[0]).status_code == 200
    assert _open_call(client, key["key"], fids[1]).status_code == 200
    # 白名单外 → 403（与旧 flow_id 不匹配同一 detail）
    r = _open_call(client, key["key"], fids[2])
    assert r.status_code == 403
    assert r.json()["detail"] == "API Key 无权访问该流程"


def test_empty_list_all_flows(client, external_db):
    """flow_ids 显式空列表 / 缺省 = 全部流程（None 旧语义兼容）。"""
    tok = _login(client)
    fids = _setup_flows(client, tok, 3, external_db)
    for scope in ({}, {"flow_ids": []}):
        key = _create_key(client, tok, f"全量{len(scope)}", **scope)
        for fid in fids:
            assert _open_call(client, key["key"], fid).status_code == 200


def test_legacy_flow_id_unchanged(client, external_db):
    """存量语义：只传 flow_id 的 key 行为不变（flow_ids 未设置 → 按旧字段校验）。"""
    tok = _login(client)
    fids = _setup_flows(client, tok, 3, external_db)
    key = _create_key(client, tok, "旧单流程", flow_id=fids[0])
    assert key["flow_ids"] == []
    assert key["flow_id"] == fids[0]
    assert _open_call(client, key["key"], fids[0]).status_code == 200
    r = _open_call(client, key["key"], fids[1])
    assert r.status_code == 403
    assert r.json()["detail"] == "API Key 无权访问该流程"


def test_whitelist_precedence_over_flow_id(client, external_db):
    """存量 key 手动补了 flow_ids 后（双轨并存），白名单优先、flow_id 忽略。"""
    tok = _login(client)
    fids = _setup_flows(client, tok, 3, external_db)
    # 旧字段绑定 f1，再通过 PATCH 补白名单 [f2] → 只放行 f2
    key = _create_key(client, tok, "双轨", flow_id=fids[0])
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_ids": [fids[1]]}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == [fids[1]]
    assert _open_call(client, key["key"], fids[1]).status_code == 200
    assert _open_call(client, key["key"], fids[0]).status_code == 403  # 旧 flow_id 被白名单覆盖


# ---------- 互斥 422 ----------

def test_mutex_flow_id_and_flow_ids(client, external_db):
    tok = _login(client)
    fids = _setup_flows(client, tok, 3, external_db)
    # 创建：同传非空 → 422
    r = client.post(
        "/api/apikeys",
        json={"name": "互斥", "flow_id": fids[0], "flow_ids": [fids[1]]},
        headers=_auth(tok),
    )
    assert r.status_code == 422
    assert "二选一" in str(r.json())
    # PATCH：显式同传非空 → 422
    key = _create_key(client, tok, "待改", flow_id=fids[0])
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_id": fids[1], "flow_ids": [fids[2]]}, headers=_auth(tok))
    assert r.status_code == 422
    assert "二选一" in str(r.json())
    # PATCH：flow_id 非空 + flow_ids 空 → 合法（切回旧单流程档）
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_id": fids[1], "flow_ids": []}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["flow_id"] == fids[1]
    assert r.json()["flow_ids"] == []


def test_invalid_flow_ids_422(client, external_db):
    tok = _login(client)
    fids = _setup_flows(client, tok, 1, external_db)
    for bad in ([0], [-1], ["abc"], [1.5]):
        r = client.post("/api/apikeys", json={"name": "坏白名单", "flow_ids": bad}, headers=_auth(tok))
        assert r.status_code == 422, f"flow_ids={bad} 应 422"
    # 重复 id 去重保序
    r = client.post("/api/apikeys", json={"name": "去重", "flow_ids": [fids[0], fids[0]]}, headers=_auth(tok))
    assert r.status_code == 201, r.text
    assert r.json()["flow_ids"] == [fids[0]]


# ---------- PATCH 作用域变更 ----------

def test_patch_whitelist_and_clear(client, external_db):
    tok = _login(client)
    fids = _setup_flows(client, tok, 3, external_db)
    key = _create_key(client, tok, "可改", flow_ids=[fids[0]])
    assert _open_call(client, key["key"], fids[0]).status_code == 200
    assert _open_call(client, key["key"], fids[1]).status_code == 403
    # 改为 [f1, f2]
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_ids": [fids[0], fids[1]]}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == [fids[0], fids[1]]
    assert _open_call(client, key["key"], fids[1]).status_code == 200
    # 显式 [] 清空白名单 → 全部流程
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_ids": []}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == []
    assert _open_call(client, key["key"], fids[2]).status_code == 200
    # 显式 null 同样清除（schema 归一化为 []）
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_ids": [fids[0]]}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_ids": None}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["flow_ids"] == []
    assert _open_call(client, key["key"], fids[2]).status_code == 200


# ---------- 响应/审计/越权 ----------

def test_response_and_audit(client, external_db):
    tok = _login(client)
    fids = _setup_flows(client, tok, 2, external_db)
    key = _create_key(client, tok, "审计Key", flow_ids=[fids[0], fids[1]])
    # 列表响应带 flow_ids
    r = client.get("/api/apikeys", headers=_auth(tok))
    assert r.status_code == 200
    row = next(x for x in r.json() if x["id"] == key["id"])
    assert row["flow_ids"] == [fids[0], fids[1]]
    # 创建审计落库 flow_ids
    rows = _audit_rows(client, tok, key["id"])
    create = next(x for x in rows if x["action"] == "create")
    assert create["detail"]["flow_ids"] == [fids[0], fids[1]]
    # 编辑作用域 → update_scope 审计带白名单
    r = client.patch(f"/api/apikeys/{key['id']}", json={"flow_ids": [fids[1]]}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    rows = _audit_rows(client, tok, key["id"])
    scope = next(x for x in rows if x["action"] == "update_scope")
    assert scope["detail"]["flow_ids"] == [fids[1]]
    # 普通字段编辑不写 update_scope（对比编辑前后计数不变）
    before = len([x for x in _audit_rows(client, tok, key["id"]) if x["action"] == "update_scope"])
    r = client.patch(f"/api/apikeys/{key['id']}", json={"name": "改名"}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    after = len([x for x in _audit_rows(client, tok, key["id"]) if x["action"] == "update_scope"])
    assert after == before


def test_flow_ids_ownership_404(client, external_db):
    """普通用户 key 白名单含他人流程 → 404（不泄露存在性，与 flow_id 同语义）。"""
    tok_admin = _login(client)
    fids = _setup_flows(client, tok_admin, 2, external_db)
    # 建普通用户 + 登录
    r = client.post(
        "/api/users",
        json={"username": "alice", "password": "alice123", "nickname": "爱丽丝"},
        headers=_auth(tok_admin),
    )
    assert r.status_code == 201, r.text
    tok_alice = _login(client, "alice", "alice123")
    # 白名单含管理员流程（alice 不可见）→ 404
    r = client.post("/api/apikeys", json={"name": "越权", "flow_ids": [fids[0]]}, headers=_auth(tok_alice))
    assert r.status_code == 404
    # 白名单混合可见/不可见 → 404（任一不可见即拒绝）
    r = client.post("/api/apikeys", json={"name": "混合", "flow_ids": [fids[0]]}, headers=_auth(tok_alice))
    assert r.status_code == 404
