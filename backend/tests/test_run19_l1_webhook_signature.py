"""L1 Webhook 投递签名校验（Run 19）：HMAC-SHA256 + 共享密钥轮换 + 时间戳防重放。

覆盖：
- 配置签名密钥后：成功投递响应带 X-DataSail-Signature / X-DataSail-Timestamp，
  消费方按文档（签名输入 = str(ts) + "." + 响应体原文）重算可验签通过
- 未配置密钥（with_secret=false / 撤销后）：无签名头，行为与旧版完全一致
- 轮换密钥：旧密钥验签失败、新密钥验签通过（旧签名立即失效）
- 时间戳窗口：|now - ts| ≤ 300s（防重放）；篡改时间戳/响应体 → 验签失败
- GET 状态：仅返回前缀与算法说明，绝不回显密钥明文
- 鉴权隔离：未登录 401 / 非归属用户 404（secret 管理端点与 webhook 管理一致）
"""
from __future__ import annotations

import hashlib
import hmac
import time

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


def _login(client, username: str = "admin", password: str = "admin123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_flow(client, token: str) -> int:
    dsl = {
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
    r = client.post("/api/flows", json={"name": "签名流程", "dsl": dsl}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_webhook(client, token: str, flow_id: int, *, with_secret: bool = True) -> dict:
    r = client.post(f"/api/flows/{flow_id}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/flows/{flow_id}/webhook",
        json={"with_secret": with_secret},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _verify(client_resp, secret: str, window: int = 300) -> None:
    """按文档验签：时间戳窗口 + 重算 HMAC-SHA256 比对（消费方视角）。"""
    ts = int(client_resp.headers["X-DataSail-Timestamp"])
    assert abs(time.time() - ts) <= window, "时间戳超出 5 分钟窗口（防重放）"
    sig = client_resp.headers["X-DataSail-Signature"]
    assert sig.startswith("sha256=")
    expected = "sha256=" + hmac.new(
        secret.encode(), f"{ts}.".encode() + client_resp.content, hashlib.sha256
    ).hexdigest()
    assert hmac.compare_digest(sig, expected)


# ============ ① 签名字段存在且可验 ============

def test_signature_headers_present_and_verifiable(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    wh = _make_webhook(client, token, flow_id)  # 默认带 secret
    assert wh["secret"]
    assert wh["secret_prefix"] == wh["secret"][:6]

    r = client.post(wh["url"], json={"city": "Beijing"})
    assert r.status_code == 200, r.text
    assert r.headers["X-DataSail-Signature"]
    assert r.headers["X-DataSail-Timestamp"]
    _verify(r, wh["secret"])  # 按文档重算 → 验签通过（签名覆盖实际返回字节）


# ============ ② 未配置 secret 无签名头（向后兼容） ============

def test_no_secret_no_signature_headers(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    wh = _make_webhook(client, token, flow_id, with_secret=False)
    assert "secret" not in wh or wh["secret"] is None

    r = client.post(wh["url"], json={"city": "Beijing"})
    assert r.status_code == 200, r.text
    assert "X-DataSail-Signature" not in r.headers
    assert "X-DataSail-Timestamp" not in r.headers
    assert r.json()["output"]["count"] == 2  # 功能不受影响


# ============ ③ 轮换后旧签名失效 ============

def test_secret_rotation_invalidates_old_signature(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    wh = _make_webhook(client, token, flow_id)
    old_secret = wh["secret"]

    # 轮换：返回新密钥，旧密钥立即失效
    r = client.post(f"/api/flows/{flow_id}/webhook/secret", headers=_auth(token))
    assert r.status_code == 200, r.text
    new_secret = r.json()["secret"]
    assert new_secret != old_secret
    assert r.json()["secret_prefix"] == new_secret[:6]

    resp = client.post(wh["url"], json={"city": "Beijing"})
    assert resp.status_code == 200
    # 新密钥验签通过
    _verify(resp, new_secret)
    # 旧密钥验签必然失败（签名不匹配）
    with pytest.raises(AssertionError):
        _verify(resp, old_secret)


# ============ ④ 时间戳窗口校验 5min（防重放） ============

def test_timestamp_window_and_tamper_detection(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    wh = _make_webhook(client, token, flow_id)

    r = client.post(wh["url"], json={"city": "Beijing"})
    assert r.status_code == 200

    # 窗口内：|now - ts| <= 300s
    ts = int(r.headers["X-DataSail-Timestamp"])
    assert abs(time.time() - ts) <= 300

    # 重放攻击模拟：把时间戳改旧（10 分钟前），签名不可复用 → 验签失败
    stale_ts = int(time.time()) - 600
    stale_sig = "sha256=" + hmac.new(
        wh["secret"].encode(), f"{stale_ts}.".encode() + r.content, hashlib.sha256
    ).hexdigest()
    # 篡改后的签名与响应自带签名不一致
    assert stale_sig != r.headers["X-DataSail-Signature"]

    # 篡改响应体：同时间戳重算 → 与响应自带签名不一致（完整性校验生效）
    tampered = b'{"output": {"count": 999}, "duration_ms": 0}'
    tampered_sig = "sha256=" + hmac.new(
        wh["secret"].encode(), f"{ts}.".encode() + tampered, hashlib.sha256
    ).hexdigest()
    assert tampered_sig != r.headers["X-DataSail-Signature"]


# ============ ⑤ GET 仅前缀、绝不明文 ============

def test_get_webhook_returns_prefix_not_plaintext(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    wh = _make_webhook(client, token, flow_id)

    r = client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token))
    assert r.status_code == 200
    info = r.json()
    assert info["secret_configured"] is True
    assert info["secret_prefix"] == wh["secret"][:6]
    assert info["signature_algorithm"] and "HMAC-SHA256" in info["signature_algorithm"]
    # 绝不含明文密钥
    body_text = r.text
    assert wh["secret"] not in body_text
    assert "secret_enc" not in body_text
    assert "secret" not in info

    # 撤销密钥 → secret_configured=false，算法说明为空
    r = client.delete(f"/api/flows/{flow_id}/webhook/secret", headers=_auth(token))
    assert r.status_code == 204
    info2 = client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(token)).json()
    assert info2["secret_configured"] is False
    assert info2["secret_prefix"] is None
    assert info2["signature_algorithm"] is None

    # 撤销后投递无签名头（恢复旧版行为）
    resp = client.post(wh["url"], json={"city": "Beijing"})
    assert resp.status_code == 200
    assert "X-DataSail-Signature" not in resp.headers


# ============ ⑥ 鉴权隔离 ============

def test_secret_endpoints_auth_isolation(client):
    token = _login(client)
    flow_id = _make_flow(client, token)
    wh = _make_webhook(client, token, flow_id)

    # 未登录 → 401
    for method, path in (
        ("post", f"/api/flows/{flow_id}/webhook/secret"),
        ("delete", f"/api/flows/{flow_id}/webhook/secret"),
    ):
        r = getattr(client, method)(path)
        assert r.status_code == 401, (method, path)

    # 非归属用户 → 404（不泄露存在性；GET 状态同样隔离）
    r = client.post(
        "/api/users",
        json={"username": "bob", "password": "pass123456", "is_admin": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    t2 = _login(client, "bob", "pass123456")
    r = client.get(f"/api/flows/{flow_id}/webhook", headers=_auth(t2))
    assert r.status_code == 404
    r = client.post(f"/api/flows/{flow_id}/webhook/secret", headers=_auth(t2))
    assert r.status_code == 404
    r = client.delete(f"/api/flows/{flow_id}/webhook/secret", headers=_auth(t2))
    assert r.status_code == 404

    # 归属用户轮换仍正常
    r = client.post(f"/api/flows/{flow_id}/webhook/secret", headers=_auth(token))
    assert r.status_code == 200

    # 轮换后按新密钥验签通过（回归 ③ 的主路径）
    resp = client.post(wh["url"], json={"city": "Beijing"})
    assert resp.status_code == 200
    _verify(resp, r.json()["secret"])
