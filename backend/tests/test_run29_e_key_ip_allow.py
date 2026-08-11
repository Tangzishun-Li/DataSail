"""Run29-E API Key 来源 IP 白名单：allow_ips 增删改 + 调用拒绝 403 + 调用记录落库。

覆盖（对照验收清单）：
- 未配置（空数组/缺省）不限来源：创建不带 allow_ips → 开放端口调用 200；
- 配置后来源 IP 匹配放行：单 IP 精确匹配 / CIDR 网段匹配 → 200；
- 不匹配拒绝：来源 IP 不在白名单 → 403 detail=「来源 IP 不在白名单」，且
  该 Key 调用记录落库（flow_runs status=error，error 文案，Run28-B 明细可见，
  /usage failed 计数），不占限流额度、不写审计；
- X-Forwarded-For 取首个 IP（反代形态），直连形态取 client.host（测试用 XFF 模拟）；
- 非法 CIDR / 非 IPv4 → 422（创建与 PATCH 双路径）；
- PATCH 增改清 allow_ips（显式 [] 清除限制后恢复调用）；
- 批量管理接口（Run23-E batch-toggle/batch-delete）与 allow_ips 字段共存兼容；
- 列表/明细响应含 allow_ips 字段（前端展示数据源）；
- openapi.json 文档访问同样受白名单约束（403，不落调用记录）。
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


def _setup(client, external_db, token: str, allow_ips=None) -> tuple[str, int]:
    """登录后：数据源 + 流程 + 发布 v1 + 创建 Key（可选 allow_ips）。返回 (raw_key, flow_id)。"""
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": _make_flow_dsl()}, headers=_auth(token))
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    body = {"name": "白名单Key", "flow_id": flow_id}
    if allow_ips is not None:
        body["allow_ips"] = allow_ips
    r = client.post("/api/apikeys", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["key"], flow_id


def _open_call(client, raw_key: str, flow_id: int, xff: str | None = None):
    """用 Key 调开放端口；xff 模拟来源 IP（反代形态 X-Forwarded-For 首个 IP）。"""
    headers = {"Authorization": f"Bearer {raw_key}"}
    if xff:
        headers["X-Forwarded-For"] = xff
    return client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=headers)


# ---------- 未配置不限 / 匹配放行 ----------

def test_unrestricted_by_default(client, external_db):
    """未配置 allow_ips（缺省空数组）→ 不限来源，任意来源 IP 放行。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token)
    for xff in (None, "10.9.9.9", "203.0.113.7"):
        r = _open_call(client, raw_key, flow_id, xff=xff)
        assert r.status_code == 200, f"xff={xff} {r.text}"


def test_explicit_empty_list_unrestricted(client, external_db):
    """显式 allow_ips=[] 创建 → 不限来源。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=[])
    r = _open_call(client, raw_key, flow_id, xff="1.2.3.4")
    assert r.status_code == 200, r.text


def test_exact_ip_match_allowed(client, external_db):
    """配置单 IP → 来源 IP 精确匹配放行 200。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["127.0.0.1"])
    r = _open_call(client, raw_key, flow_id, xff="127.0.0.1")
    assert r.status_code == 200, r.text


def test_cidr_match_allowed(client, external_db):
    """配置 CIDR 网段 → 网段内 IP 放行（10.9.9.9 ∈ 10.0.0.0/8）。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.0.0.0/8", "192.168.1.5"])
    assert _open_call(client, raw_key, flow_id, xff="10.9.9.9").status_code == 200
    assert _open_call(client, raw_key, flow_id, xff="192.168.1.5").status_code == 200


# ---------- 不匹配 403 + 调用记录落库 ----------

def test_mismatch_403_with_record(client, external_db):
    """配置了白名单但来源 IP 不匹配 → 403 detail=「来源 IP 不在白名单」，并落调用记录。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.9.9.9"])
    r = _open_call(client, raw_key, flow_id, xff="127.0.0.1")
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "来源 IP 不在白名单"
    assert r.headers.get("X-DataSail-Run-Id"), "403 响应头应回显 run_id（N4 同款）"

    # 调用记录落库：flow_runs status=error + error 文案（Run28-B 明细兼容）
    keys = client.get("/api/apikeys", headers=_auth(token)).json()
    kid = keys[0]["id"]
    r2 = client.get(f"/api/apikeys/{kid}/runs", headers=_auth(token))
    assert r2.status_code == 200
    items = r2.json()["items"]
    assert r2.json()["total"] == 1
    assert items[0]["status"] == "error"
    assert items[0]["error"] == "来源 IP 不在白名单"
    assert items[0]["flow_id"] == flow_id and items[0]["version"] == "v1"
    assert items[0]["run_id"] == int(r.headers["X-DataSail-Run-Id"])

    # /usage 聚合：拒绝计入 failed（不单独占 rate_limited 桶，与 Run28-B 口径一致）
    usage = client.get("/api/apikeys/usage", headers=_auth(token)).json()
    u = next(x for x in usage if x["api_key_id"] == kid)
    assert u["failed"] == 1 and u["rate_limited"] == 0 and u["success"] == 0


def test_xff_first_entry_wins(client, external_db):
    """X-Forwarded-For 取首个 IP（反代链形态：客户端 IP 在最前）。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.0.0.0/8"])
    r = _open_call(client, raw_key, flow_id, xff="1.2.3.4, 10.0.0.5")
    assert r.status_code == 403, "首个 IP 1.2.3.4 不在白名单 → 应拒绝"
    r = _open_call(client, raw_key, flow_id, xff="10.0.0.5, 1.2.3.4")
    assert r.status_code == 200, "首个 IP 10.0.0.5 在白名单 → 应放行"


def test_non_ip_source_denied(client, external_db):
    """来源 IP 无法解析（如反代未配置 XFF 时的直连主机名）→ 白名单语义下拒绝。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["127.0.0.1"])
    # 不带 XFF：TestClient 的 client.host 为 testclient（非 IP 字面量）
    r = _open_call(client, raw_key, flow_id)
    assert r.status_code == 403, r.text


def test_doc_endpoint_also_restricted(client, external_db):
    """openapi.json 文档访问同样受白名单约束（403，不落调用记录）。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.9.9.9"])
    r = client.get(
        f"/api/open/{flow_id}/v1/openapi.json",
        headers={"Authorization": f"Bearer {raw_key}", "X-Forwarded-For": "127.0.0.1"},
    )
    assert r.status_code == 403 and r.json()["detail"] == "来源 IP 不在白名单"
    r = client.get(
        f"/api/open/{flow_id}/v1/openapi.json",
        headers={"Authorization": f"Bearer {raw_key}", "X-Forwarded-For": "10.9.9.9"},
    )
    assert r.status_code == 200, r.text


# ---------- 非法 CIDR 422 ----------

@pytest.mark.parametrize(
    "bad",
    [
        ["10.0.0.0/33"],  # 前缀超界
        ["abc"],  # 非 IP
        ["2001:db8::1"],  # IPv6（白名单仅支持 IPv4）
        ["10.0.0.0/8/8"],  # 垃圾
        ["  "],  # 纯空白条目 → 剔除后为空数组，不应 422（前端拆分残留容忍）
    ],
)
def test_create_invalid_cidr_422(client, external_db, bad):
    token = _login(client)
    r = client.post(
        "/api/apikeys",
        json={"name": "坏Key", "allow_ips": bad},
        headers=_auth(token),
    )
    if bad == ["  "]:
        assert r.status_code == 201, r.text  # 空白条目剔除后 = 空数组，合法
    else:
        assert r.status_code == 422, f"{bad} → {r.status_code} {r.text}"


def test_patch_invalid_cidr_422(client, external_db):
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token)  # 创建时不限
    kid = client.get("/api/apikeys", headers=_auth(token)).json()[0]["id"]
    r = client.patch(f"/api/apikeys/{kid}", json={"allow_ips": ["10.0.0.0/33"]}, headers=_auth(token))
    assert r.status_code == 422, r.text
    # 失败的 PATCH 不影响原配置：仍不限
    assert _open_call(client, raw_key, flow_id, xff="1.2.3.4").status_code == 200


# ---------- PATCH 增改清 ----------

def test_patch_set_then_clear(client, external_db):
    """PATCH 增白名单 → 拒绝非白名单来源；显式 [] 清除 → 恢复不限。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token)
    kid = client.get("/api/apikeys", headers=_auth(token)).json()[0]["id"]

    # 增：配置 127.0.0.1
    r = client.patch(f"/api/apikeys/{kid}", json={"allow_ips": ["127.0.0.1"]}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["allow_ips"] == ["127.0.0.1"]
    assert _open_call(client, raw_key, flow_id, xff="127.0.0.1").status_code == 200
    assert _open_call(client, raw_key, flow_id, xff="10.9.9.9").status_code == 403

    # 改：换成 10.0.0.0/8
    r = client.patch(f"/api/apikeys/{kid}", json={"allow_ips": ["10.0.0.0/8"]}, headers=_auth(token))
    assert r.status_code == 200
    assert _open_call(client, raw_key, flow_id, xff="10.9.9.9").status_code == 200
    assert _open_call(client, raw_key, flow_id, xff="127.0.0.1").status_code == 403

    # 清：显式 [] → 恢复不限
    r = client.patch(f"/api/apikeys/{kid}", json={"allow_ips": []}, headers=_auth(token))
    assert r.status_code == 200 and r.json()["allow_ips"] == []
    assert _open_call(client, raw_key, flow_id, xff="127.0.0.1").status_code == 200
    assert _open_call(client, raw_key, flow_id, xff="10.9.9.9").status_code == 200


def test_patch_only_allow_ips_keeps_others(client, external_db):
    """PATCH 只改 allow_ips：name/flow_id/rate_limit 等其余字段不受影响（exclude_unset）。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.9.9.9"])
    kid = client.get("/api/apikeys", headers=_auth(token)).json()[0]["id"]
    r = client.patch(f"/api/apikeys/{kid}", json={"allow_ips": ["127.0.0.1"]}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["name"] == "白名单Key"
    assert r.json()["flow_id"] == flow_id
    assert r.json()["rate_limit_per_minute"] == 60
    assert r.json()["enabled"] is True
    # enabled=?enabled= 旧用法仍兼容（与 JSON body 并存）
    r = client.patch(f"/api/apikeys/{kid}?enabled=false", headers=_auth(token))
    assert r.status_code == 200 and r.json()["enabled"] is False


# ---------- 批量管理接口兼容（Run23-E） ----------

def test_batch_ops_compatible_with_allow_ips(client, external_db):
    """批量启停/删除与 allow_ips 字段共存：带白名单的 Key 参与批量操作正常。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.9.9.9"])
    kid = client.get("/api/apikeys", headers=_auth(token)).json()[0]["id"]

    r = client.post(
        "/api/keys/batch-toggle",
        json={"ids": [kid], "enabled": False},
        headers=_auth(token),
    )
    assert r.status_code == 200 and r.json()["updated"] == 1 and r.json()["skipped"] == 0, r.text

    r = client.post(
        "/api/keys/batch-delete",
        json={"ids": [kid]},
        headers=_auth(token),
    )
    assert r.status_code == 200 and r.json()["deleted"] == 1, r.text
    # 删除后 Key 失效（401）
    assert _open_call(client, raw_key, flow_id, xff="10.9.9.9").status_code == 401


# ---------- 列表/明细响应字段 ----------

def test_list_response_includes_allow_ips(client, external_db):
    """列表接口返回 allow_ips 字段（前端「限 N 个网段」展示数据源）。"""
    token = _login(client)
    _setup(client, external_db, token, allow_ips=["10.0.0.0/8", "192.168.1.5"])
    keys = client.get("/api/apikeys", headers=_auth(token)).json()
    assert keys[0]["allow_ips"] == ["10.0.0.0/8", "192.168.1.5"]
    # 未配置的 Key（默认管理员外的测试 Key 均在此库）返回空数组而非缺字段
    assert all("allow_ips" in k for k in keys)


def test_rotate_keeps_allow_ips(client, external_db):
    """轮换（O7）保留元数据：allow_ips 随轮换保留。"""
    token = _login(client)
    raw_key, flow_id = _setup(client, external_db, token, allow_ips=["10.9.9.9"])
    kid = client.get("/api/apikeys", headers=_auth(token)).json()[0]["id"]
    r = client.post(f"/api/apikeys/{kid}/rotate", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["allow_ips"] == ["10.9.9.9"]
    assert r.json()["key"]  # 新明文仅此一次
    # 旧 Key 失效、新 Key 生效且白名单保留
    assert _open_call(client, raw_key, flow_id, xff="10.9.9.9").status_code == 401
    assert _open_call(client, r.json()["key"], flow_id, xff="10.9.9.9").status_code == 200
