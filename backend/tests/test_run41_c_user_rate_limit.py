"""Run41-C 开放端口用户维度限流阈值可视化配置：settings_store 读写 + 即时生效 + 非法值 422 + Key 维度不受影响。

覆盖（对照验收清单）：
- 默认 60：未配置时登录态（JWT）调开放端口按 60 次/分钟限流（Limit=60 头），行为不变；
- 配置读写：GET 回落默认 60；PUT 3 → GET 回显 3（立即生效，无需重启）；
- 即时生效：配置 3 → 用户维度连续调用第 4 次 429，X-RateLimit-Limit=3、
  Retry-After 数字、Remaining=0、run_id 保留（N4 落库不变）；
- 非法值 422：0 / -1 / 10001 / 非数字 均 422 且不落库（读回退默认/现值）；
- API Key 维度不受影响：Key 仍走各自 rate_limit_per_minute（与用户维度独立计数）。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.ratelimit import reset_rate_limits


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    """内存滑动窗口跨测试累积会污染断言（user:1 与 key:* 计数），每个用例前清空。"""
    reset_rate_limits()
    yield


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


def _setup(client, external_db, token: str) -> tuple[str, int]:
    """登录后：数据源 + 流程 + 发布 v1。返回 (raw_key, flow_id)——raw_key 为空串表示不建 Key。"""
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": _make_flow_dsl()}, headers=_auth(token))
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    return "", flow_id


def _open_call_user(client, token: str, flow_id: int):
    """登录态（JWT）调开放端口：Bearer 用用户 token（走用户维度限流）。"""
    return client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=_auth(token))


def _put_limit(client, token: str, value):
    return client.put("/api/settings/user-rate-limit", json={"user_rate_limit_per_minute": value}, headers=_auth(token))


# ---------- 默认 60 行为不变 ----------

def test_default_60_user_rate_limit(client, external_db):
    """未配置时用户维度限流默认 60：Limit=60 头，Remaining 递减。"""
    token = _login(client)
    _, flow_id = _setup(client, external_db, token)

    r1 = _open_call_user(client, token, flow_id)
    assert r1.status_code == 200, r1.text
    assert r1.headers["X-RateLimit-Limit"] == "60"
    assert r1.headers["X-RateLimit-Remaining"] == "59"

    r2 = _open_call_user(client, token, flow_id)
    assert r2.status_code == 200, r2.text
    assert r2.headers["X-RateLimit-Remaining"] == "58"


def test_get_user_rate_limit_default(client):
    """GET /api/settings/user-rate-limit：未设置回落默认 60。"""
    token = _login(client)
    r = client.get("/api/settings/user-rate-limit", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"user_rate_limit_per_minute": 60}


# ---------- 配置读写 + 即时生效 ----------

def test_set_and_get_user_rate_limit(client):
    """PUT 3 → GET 回显 3（DB 持久化覆盖默认值）。"""
    token = _login(client)
    r = _put_limit(client, token, 3)
    assert r.status_code == 200, r.text
    assert r.json() == {"user_rate_limit_per_minute": 3}

    r = client.get("/api/settings/user-rate-limit", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"user_rate_limit_per_minute": 3}


def test_configured_3_4th_call_429(client, external_db):
    """配置 3 → 用户维度连续调用第 4 次 429，X-RateLimit-Limit=3 + Retry-After + run_id。"""
    token = _login(client)
    _, flow_id = _setup(client, external_db, token)
    assert _put_limit(client, token, 3).status_code == 200

    for _ in range(3):
        r = _open_call_user(client, token, flow_id)
        assert r.status_code == 200, r.text
        assert r.headers["X-RateLimit-Limit"] == "3"

    r4 = _open_call_user(client, token, flow_id)
    assert r4.status_code == 429, r4.text
    assert r4.headers["X-RateLimit-Limit"] == "3"
    assert r4.headers["X-RateLimit-Remaining"] == "0"
    retry_after = r4.headers.get("Retry-After")
    assert retry_after is not None and retry_after.isdigit() and int(retry_after) >= 0
    # N4 兼容：run_id 响应头保留，限流记录照旧落库
    rl_run_id = int(r4.headers["X-DataSail-Run-Id"])
    assert rl_run_id > 0
    runs = client.get(f"/api/runs?flow_id={flow_id}", headers=_auth(token)).json()
    assert any(it["status"] == "rate_limited" and it["id"] == rl_run_id for it in runs["items"])


def test_update_immediate_effect_no_restart(client, external_db):
    """保存即生效：配置 3 → 4 次调用限流；改回 60 → 下一次调用恢复放行（无需重启）。"""
    token = _login(client)
    _, flow_id = _setup(client, external_db, token)

    assert _put_limit(client, token, 3).status_code == 200
    for _ in range(3):
        assert _open_call_user(client, token, flow_id).status_code == 200
    assert _open_call_user(client, token, flow_id).status_code == 429

    # 改回 60：下一次调用立即按新阈值判定（Remaining=59）
    assert _put_limit(client, token, 60).status_code == 200
    r = _open_call_user(client, token, flow_id)
    assert r.status_code == 200, r.text
    assert r.headers["X-RateLimit-Limit"] == "60"


# ---------- 非法值 422 ----------

@pytest.mark.parametrize("bad", [0, -1, 10001, "abc", 1.5])
def test_illegal_values_422(client, bad):
    """非法值（0/-1/10001/非数字/小数）→ 422 且不落库（读回退默认 60）。"""
    token = _login(client)
    r = _put_limit(client, token, bad)
    assert r.status_code == 422, f"{bad!r} → {r.status_code}: {r.text}"

    # 非法值不落库：GET 仍回落默认 60
    r = client.get("/api/settings/user-rate-limit", headers=_auth(token))
    assert r.json() == {"user_rate_limit_per_minute": 60}


def test_illegal_value_keeps_previous(client):
    """先写合法 3 → 再提交非法 0 → 422 且原值 3 保留。"""
    token = _login(client)
    assert _put_limit(client, token, 3).status_code == 200
    r = _put_limit(client, token, 0)
    assert r.status_code == 422
    r = client.get("/api/settings/user-rate-limit", headers=_auth(token))
    assert r.json() == {"user_rate_limit_per_minute": 3}


# ---------- API Key 维度不受影响 ----------

def test_api_key_dimension_unaffected(client, external_db):
    """用户限流配置不影响 API Key 维度：Key 仍走各自 rate_limit_per_minute。"""
    token = _login(client)
    client.post(
        "/api/datasources",
        json={"name": "库", "db_type": "sqlite", "options": {"path": str(external_db)}},
        headers=_auth(token),
    )
    r = client.post("/api/flows", json={"name": "客户查询", "dsl": _make_flow_dsl()}, headers=_auth(token))
    flow_id = r.json()["id"]
    client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    r = client.post(
        "/api/apikeys",
        json={"name": "限流Key", "flow_id": flow_id, "rate_limit_per_minute": 1},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    raw_key = r.json()["key"]

    # 用户维度配置为 3（本用例不触发用户调用，仅验证 Key 不受影响）
    assert _put_limit(client, token, 3).status_code == 200

    # Key 维度 limit=1：第 1 次成功（Limit=1），第 2 次 429（Key 自己的额度，与用户配置无关）
    headers = {"Authorization": f"Bearer {raw_key}"}
    r1 = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=headers)
    assert r1.status_code == 200, r1.text
    assert r1.headers["X-RateLimit-Limit"] == "1"
    r2 = client.post(f"/api/open/{flow_id}/v1", json={"city": "Beijing"}, headers=headers)
    assert r2.status_code == 429, r2.text
    assert r2.headers["X-RateLimit-Limit"] == "1"
