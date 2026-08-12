"""Run48-D Webhook 可选自定义校验请求头（URL token 防滥用加固）。

覆盖（验收清单 ≥5 例，实际 10 例）：
- 未配置校验头：触发行为与旧版完全一致（无头即可 200），GET 状态回显未配置
- 创建时 name+value 成对配置生效；只填 name / 只填 value → 422
- 配置后：缺少请求头 → 401（detail 说明头名），且不产生运行记录、不写投递日志
- 配置后：头值不匹配 → 401；头值匹配 → 200 正常运行
- PATCH 配置 / 清除（null → 关闭校验，恢复无头触发）；空请求体幂等 no-op
- PATCH 只填 name（值留空）→ 改名沿用原值；只填 value → 422
- 密文不落明文：库中 require_header_value_enc 为 Fernet 密文，GET 仅回掩码
- 重新生成（create 不带校验头字段）继承既有配置，不静默关闭校验
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

PLAIN = "s3cr3t-token-value"
HEADER = "X-Hook-Token"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    yield TestClient(app), meta_db


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client: TestClient, token: str) -> int:
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a"], "rows": [{"a": 1}, {"a": 2}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    r = client.post("/api/flows", json={"name": "校验头流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(
    client: TestClient,
    token: str,
    flow_id: int,
    *,
    header: dict | None = None,
) -> dict:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    body: dict = {"with_secret": False}
    if header:
        body.update(header)
    r = client.post(f"/api/flows/{flow_id}/webhook", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _webhook_runs(client: TestClient, token: str, flow_id: int) -> list:
    r = client.get("/api/runs?source=webhook", headers=_auth(token))
    assert r.status_code == 200, r.text
    return [x for x in r.json()["items"] if x["flow_id"] == flow_id]


# ============ ① 未配置：行为与旧版完全一致 ============

def test_unconfigured_behavior_unchanged(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(c, token, flow_id)  # 不带校验头字段
    assert wh.get("require_header_configured") is False

    r = c.post(wh["url"], json={"city": "Beijing"})
    assert r.status_code == 200, r.text  # 无头即可触发，与旧版一致

    r = c.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["require_header_configured"] is False
    assert body["require_header_name"] is None
    assert body["require_header_value_masked"] is None


# ============ ② 创建时 name+value 成对；只填一侧 → 422 ============

def test_create_header_pair_ok_and_partial_422(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)

    # 只填 name 无 value → 422
    r = c.post(
        f"/api/flows/{flow_id}/publish", headers=_auth(token)
    )
    assert r.status_code == 200
    r = c.post(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_name": HEADER},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text
    assert "成对" in r.json()["detail"]

    # 只填 value 无 name → 422
    r = c.post(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_value": PLAIN},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text

    # name + value 成对 → 200 且回显配置
    wh = _make_webhook(
        c, token, flow_id, header={"require_header_name": HEADER, "require_header_value": PLAIN}
    )
    assert wh["require_header_configured"] is True
    assert wh["require_header_name"] == HEADER


# ============ ③ 缺头 401：不产生运行记录、不写投递日志 ============

def test_missing_header_401_no_run_no_delivery(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(
        c, token, flow_id, header={"require_header_name": HEADER, "require_header_value": PLAIN}
    )

    r = c.post(wh["url"], json={})
    assert r.status_code == 401, r.text
    assert HEADER in r.json()["detail"]  # detail 说明缺失哪个头

    # 401 在触发执行前拦截：不产生运行记录、不写投递日志
    assert _webhook_runs(c, token, flow_id) == []
    r = c.get(f"/api/flows/{flow_id}/webhook/deliveries", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["total"] == 0


# ============ ④ 值不匹配 401 / 值匹配 200 ============

def test_wrong_value_401_and_match_200(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(
        c, token, flow_id, header={"require_header_name": HEADER, "require_header_value": PLAIN}
    )

    r = c.post(wh["url"], json={}, headers={HEADER: "wrong-value"})
    assert r.status_code == 401, r.text
    assert "不匹配" in r.json()["detail"]
    assert _webhook_runs(c, token, flow_id) == []

    r = c.post(wh["url"], json={"city": "Beijing"}, headers={HEADER: PLAIN})
    assert r.status_code == 200, r.text
    assert r.json()["output"]["count"] == 2
    assert len(_webhook_runs(c, token, flow_id)) == 1  # 匹配时正常运行并落记录


# ============ ⑤ PATCH 配置 / 清除 / 改名沿用原值 / 只填 value 422 ============

def test_patch_set_then_clear(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(c, token, flow_id)  # 初始未配置

    # PATCH 配置校验头（不重新生成 token）
    r = c.patch(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_name": HEADER, "require_header_value": PLAIN},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["require_header_configured"] is True

    r = c.post(wh["url"], json={})
    assert r.status_code == 401  # 配置后无头被拒（token 未变，url 仍有效）

    # PATCH 清除（name=null）→ 关闭校验，无头恢复 200
    r = c.patch(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_name": None},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert r.json()["require_header_configured"] is False
    r = c.post(wh["url"], json={})
    assert r.status_code == 200, r.text  # 清空后恢复


def test_patch_rename_keeps_value_and_partial_422(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(
        c, token, flow_id, header={"require_header_name": HEADER, "require_header_value": PLAIN}
    )

    # 只填 value 无 name → 422
    r = c.patch(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_value": "x"},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text

    # 只填 name（值留空 = 不修改）→ 改名沿用原值：旧名失效、新名 + 原值通过
    new_name = "X-Custom-Auth"
    r = c.patch(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_name": new_name},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["require_header_name"] == new_name
    r = c.post(wh["url"], json={}, headers={HEADER: PLAIN})
    assert r.status_code == 401  # 旧头名失效
    r = c.post(wh["url"], json={}, headers={new_name: PLAIN})
    assert r.status_code == 200  # 新头名 + 原值通过

    # 未配置时只填 name → 422（无原值可沿用）
    r = c.patch(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_name": None},
        headers=_auth(token),
    )
    assert r.status_code == 200
    r = c.patch(
        f"/api/flows/{flow_id}/webhook",
        json={"require_header_name": "X-Only-Name"},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text

    # 空请求体幂等 no-op
    r = c.patch(f"/api/flows/{flow_id}/webhook", json={}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["require_header_configured"] is False


# ============ ⑥ 密文不落明文：库中 Fernet 密文 + GET 仅掩码 ============

def test_header_value_encrypted_at_rest_and_masked(client):
    c, db_path = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(
        c, token, flow_id, header={"require_header_name": HEADER, "require_header_value": PLAIN}
    )

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT require_header_name, require_header_value_enc FROM flow_webhooks WHERE flow_id = ?",
        (flow_id,),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == HEADER
    enc = row[1]
    assert enc and enc != PLAIN and not enc.endswith(PLAIN)  # 密文不落明文
    assert enc.startswith("gAAAAA")  # Fernet token 特征前缀

    # GET 状态只回掩码，绝不明文
    r = c.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    body = r.json()
    assert body["require_header_value_masked"] == "••••••"
    assert PLAIN not in str(body)


# ============ ⑦ 重新生成继承既有配置（不静默关闭校验） ============

def test_regenerate_inherits_header_config(client):
    c, _db = client
    token = _login(c)
    flow_id = _make_flow(c, token)
    wh = _make_webhook(
        c, token, flow_id, header={"require_header_name": HEADER, "require_header_value": PLAIN}
    )

    # 重新生成（不带校验头字段）→ 继承旧配置，旧 URL 失效、新 URL 仍需校验头
    r = c.post(f"/api/flows/{flow_id}/webhook", json={"with_secret": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    new_wh = r.json()
    assert new_wh["require_header_configured"] is True
    assert new_wh["require_header_name"] == HEADER

    r = c.post(new_wh["url"], json={})
    assert r.status_code == 401  # 新 token 同样要求校验头
    r = c.post(new_wh["url"], json={}, headers={HEADER: PLAIN})
    assert r.status_code == 200
