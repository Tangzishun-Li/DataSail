"""P9-3 企业 SSO 集成测试。"""
from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base
from app.main import app
from app.models import User
from app.models.sso_config import SSOConfig
from app.security import hash_password
from app.services.sso_service import (
    SSO_SENTINEL_PASSWORD,
    _state_store,
    encrypt_secret,
    find_or_create_user,
    generate_oidc_state,
    verify_oidc_state,
)


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=__import__("sqlalchemy.pool", fromlist=["StaticPool"]).StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def client(db_session: Session):
    """TestClient with overridden DB dependency."""
    from app.db import get_db

    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    # 创建默认管理员
    admin = User(
        username="admin",
        password_hash=hash_password("admin123"),
        is_admin=True,
    )
    db_session.add(admin)
    db_session.commit()

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def admin_token(client: TestClient) -> str:
    """获取管理员 JWT token。"""
    resp = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    if resp.status_code != 200:
        raise RuntimeError(f"Login failed: {resp.status_code} {resp.text}")
    return resp.json()["access_token"]


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ── SSO 配置 CRUD ──

class TestSSOConfigCRUD:
    def test_list_empty(self, client: TestClient, admin_token: str):
        resp = client.get("/api/sso/configs", headers=_auth_header(admin_token))
        assert resp.status_code == 200
        assert resp.json() == []

    def test_create_config(self, client: TestClient, admin_token: str):
        resp = client.post(
            "/api/sso/configs",
            json={
                "provider_name": "Test IdP",
                "client_id": "test-client-id",
                "client_secret": "test-secret",
                "issuer_url": "https://idp.example.com",
                "authorize_url": "https://idp.example.com/authorize",
                "token_url": "https://idp.example.com/token",
                "userinfo_url": "https://idp.example.com/userinfo",
            },
            headers=_auth_header(admin_token),
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["provider_name"] == "Test IdP"
        assert data["client_secret_set"] is True

    def test_update_config(self, client: TestClient, admin_token: str):
        resp = client.post(
            "/api/sso/configs",
            json={
                "provider_name": "Old Name",
                "client_id": "cid",
                "client_secret": "sec",
                "issuer_url": "https://idp.example.com",
                "authorize_url": "https://idp.example.com/authorize",
                "token_url": "https://idp.example.com/token",
                "userinfo_url": "https://idp.example.com/userinfo",
            },
            headers=_auth_header(admin_token),
        )
        config_id = resp.json()["id"]

        resp = client.put(
            f"/api/sso/configs/{config_id}",
            json={"provider_name": "New Name"},
            headers=_auth_header(admin_token),
        )
        assert resp.status_code == 200
        assert resp.json()["provider_name"] == "New Name"

    def test_delete_config(self, client: TestClient, admin_token: str):
        resp = client.post(
            "/api/sso/configs",
            json={
                "provider_name": "ToDelete",
                "client_id": "cid",
                "client_secret": "sec",
                "issuer_url": "https://idp.example.com",
                "authorize_url": "https://idp.example.com/authorize",
                "token_url": "https://idp.example.com/token",
                "userinfo_url": "https://idp.example.com/userinfo",
            },
            headers=_auth_header(admin_token),
        )
        config_id = resp.json()["id"]

        resp = client.delete(f"/api/sso/configs/{config_id}", headers=_auth_header(admin_token))
        assert resp.status_code == 200

        resp = client.get("/api/sso/configs", headers=_auth_header(admin_token))
        assert len(resp.json()) == 0

    def test_non_admin_cannot_list(self, client: TestClient, db_session: Session):
        user = User(username="user1", password_hash=hash_password("pass"))
        db_session.add(user)
        db_session.commit()
        resp = client.post("/api/auth/login", json={"username": "user1", "password": "pass"})
        token = resp.json()["access_token"]
        resp = client.get("/api/sso/configs", headers=_auth_header(token))
        assert resp.status_code == 403


# ── SSO 认证流程 ──

class TestSSOAuthFlow:
    def test_sso_list_endpoint(self, client: TestClient, db_session: Session):
        """GET /api/auth/sso-list 返回活跃的 SSO 配置。"""
        config = SSOConfig(
            provider_name="Azure AD",
            client_id="cid",
            client_secret_encrypted=encrypt_secret("sec"),
            issuer_url="https://login.microsoftonline.com",
            authorize_url="https://login.microsoftonline.com/authorize",
            token_url="https://login.microsoftonline.com/token",
            userinfo_url="https://login.microsoftonline.com/userinfo",
            is_active=True,
        )
        db_session.add(config)
        db_session.commit()

        resp = client.get("/api/auth/sso-list")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["provider_name"] == "Azure AD"

    def test_sso_login_redirect(self, client: TestClient, db_session: Session):
        """GET /api/sso/login/{id} 重定向到 IdP。"""
        config = SSOConfig(
            provider_name="Test",
            client_id="cid",
            client_secret_encrypted=encrypt_secret("sec"),
            issuer_url="https://idp.example.com",
            authorize_url="https://idp.example.com/authorize",
            token_url="https://idp.example.com/token",
            userinfo_url="https://idp.example.com/userinfo",
            is_active=True,
        )
        db_session.add(config)
        db_session.commit()
        config_id = config.id

        resp = client.get(f"/api/sso/login/{config_id}", follow_redirects=False)
        assert resp.status_code == 302
        assert "idp.example.com/authorize" in resp.headers["location"]

    def test_sso_callback_missing_params(self, client: TestClient):
        """回调缺少参数返回错误页面。"""
        resp = client.get("/api/sso/callback/1?error=access_denied")
        assert resp.status_code == 200
        assert "SSO 登录失败" in resp.text

    def test_sso_callback_invalid_state(self, client: TestClient):
        """回调 state 无效返回错误。"""
        resp = client.get("/api/sso/callback/1?code=xxx&state=invalid")
        assert resp.status_code == 200
        assert "state 校验失败" in resp.text

    def test_sso_discovery(self, client: TestClient, db_session: Session):
        """GET /api/sso/discovery/{id} 返回 OIDC 配置摘要。"""
        config = SSOConfig(
            provider_name="Test",
            client_id="cid",
            client_secret_encrypted="",
            issuer_url="https://idp.example.com",
            authorize_url="https://idp.example.com/authorize",
            token_url="https://idp.example.com/token",
            userinfo_url="https://idp.example.com/userinfo",
            is_active=True,
        )
        db_session.add(config)
        db_session.commit()
        config_id = config.id

        resp = client.get(f"/api/sso/discovery/{config_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["issuer"] == "https://idp.example.com"
        assert "code" in data["response_types_supported"]


# ── SSO 服务单元测试 ──

class TestSSOService:
    def test_generate_and_verify_state(self):
        state = generate_oidc_state(42)
        assert isinstance(state, str)
        assert len(state) > 10
        config_id = verify_oidc_state(state)
        assert config_id == 42

    def test_verify_state_one_time(self):
        """state 一次性消费。"""
        state = generate_oidc_state(1)
        assert verify_oidc_state(state) == 1
        assert verify_oidc_state(state) is None  # 第二次消费失败

    def test_verify_expired_state(self):
        state = generate_oidc_state(1)
        # 手动过期
        _state_store[state]["created_at"] = time.time() - 400
        assert verify_oidc_state(state) is None

    def test_find_or_create_new_user(self, db_session: Session):
        config = SSOConfig(
            provider_name="Azure AD",
            client_id="cid",
            client_secret_encrypted="",
            issuer_url="https://login.microsoftonline.com",
            authorize_url="https://login.microsoftonline.com/authorize",
            token_url="https://login.microsoftonline.com/token",
            userinfo_url="https://login.microsoftonline.com/userinfo",
        )
        db_session.add(config)
        db_session.commit()

        userinfo = {"sub": "azure-123", "email": "new@example.com", "name": "New User"}
        user = find_or_create_user(db_session, userinfo, config)
        assert user.username == "new"
        assert user.email == "new@example.com"
        assert user.sso_provider == "Azure AD"
        assert user.sso_subject == "azure-123"
        assert user.password_hash == SSO_SENTINEL_PASSWORD

    def test_find_existing_sso_user(self, db_session: Session):
        config = SSOConfig(
            provider_name="Azure AD",
            client_id="cid",
            client_secret_encrypted="",
            issuer_url="https://login.microsoftonline.com",
            authorize_url="https://login.microsoftonline.com/authorize",
            token_url="https://login.microsoftonline.com/token",
            userinfo_url="https://login.microsoftonline.com/userinfo",
        )
        db_session.add(config)
        db_session.commit()

        # 先创建用户
        userinfo = {"sub": "azure-123", "email": "user@example.com", "name": "Test"}
        user1 = find_or_create_user(db_session, userinfo, config)
        db_session.commit()

        # 再次登录应该找到同一用户
        user2 = find_or_create_user(db_session, userinfo, config)
        assert user1.id == user2.id

    def test_encrypt_decrypt_secret(self):
        plaintext = "my-secret-value"
        encrypted = encrypt_secret(plaintext)
        assert encrypted != plaintext
        # 解密验证
        from app.services.sso_service import _decrypt_secret
        decrypted = _decrypt_secret(encrypted)
        assert decrypted == plaintext
