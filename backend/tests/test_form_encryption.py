"""敏感字段加密测试（Run65 P6-4）。

覆盖：
1. AES-256-GCM 加密/解密往返
2. 敏感字段提交后数据库存储密文
3. admin 查看回复时解密显示
4. 非 admin 查看回复时显示 [ENCRYPTED]
5. encrypt_dict_answers / decrypt_dict_answers / mask_dict_answers
6. 导出时 admin 解密
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models import User
from app.models.forms import Form, FormResponse, FormShare
from app.share import hash_token, make_share_token
from app.services.encryption_service import (
    decrypt,
    decrypt_dict_answers,
    encrypt,
    encrypt_dict_answers,
    mask_dict_answers,
)


# ── Fixtures ──


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_encryption.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def client(db_session):
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def admin_user(db_session):
    """创建管理员用户并登录获取 token。"""
    from app.security import hash_password

    user = User(
        username="admin_enc_test",
        password_hash=hash_password("pass123"),
        is_admin=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    resp = TestClient(app).post(
        "/api/auth/login",
        json={"username": "admin_enc_test", "password": "pass123"},
    )
    token = resp.json().get("access_token", "")
    return user, token


@pytest.fixture()
def normal_user(db_session):
    """创建普通用户并登录获取 token。"""
    from app.security import hash_password

    user = User(
        username="user_enc_test",
        password_hash=hash_password("pass123"),
        is_admin=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    resp = TestClient(app).post(
        "/api/auth/login",
        json={"username": "user_enc_test", "password": "pass123"},
    )
    token = resp.json().get("access_token", "")
    return user, token


def _create_form_with_sensitive_fields(db: Session, owner_id: int | None = None) -> tuple[Form, str]:
    """创建含敏感字段的表单（仅 text 类型避免复杂校验）。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="sensitive_form",
        owner_id=owner_id,
        title="敏感数据表单",
        definition={
            "fields": [
                {"id": "name", "type": "text", "label": "姓名", "config": {}},
                {"id": "id_card", "type": "text", "label": "身份证号", "config": {"sensitive": True}},
                {"id": "phone", "type": "text", "label": "手机号", "config": {"sensitive": True}},
                {"id": "remark", "type": "text", "label": "备注", "config": {}},
            ],
            "layout": {},
        },
        status="published",
    )
    db.add(form)
    db.flush()

    share = FormShare(
        form_id=form.id,
        token_hash=token_hash,
        token_prefix=prefix,
    )
    db.add(share)
    db.commit()
    db.refresh(form)
    return form, token


# ── 1. 加密/解密往返 ──


class TestEncryptDecryptRoundtrip:
    def test_basic_roundtrip(self):
        """加密后解密恢复原文。"""
        plaintext = "张三 110101199001011234"
        ciphertext = encrypt(plaintext)
        assert ciphertext != plaintext
        assert decrypt(ciphertext) == plaintext

    def test_empty_string(self):
        """空字符串加密/解密。"""
        ct = encrypt("")
        assert decrypt(ct) == ""

    def test_unicode(self):
        """Unicode 文本（中文、emoji）。"""
        text = "你好世界 🌍🔒"
        assert decrypt(encrypt(text)) == text

    def test_long_text(self):
        """长文本。"""
        text = "x" * 10000
        assert decrypt(encrypt(text)) == text


# ── 2. dict 加密/遮蔽辅助函数 ──


class TestDictHelpers:
    def test_encrypt_dict_answers(self):
        """encrypt_dict_answers 加密 sensitive 字段。"""
        fields = [
            {"id": "name", "type": "text", "label": "姓名", "config": {}},
            {"id": "id_card", "type": "text", "label": "身份证", "config": {"sensitive": True}},
        ]
        answers = {"name": "张三", "id_card": "110101199001011234"}
        result = encrypt_dict_answers(answers, fields)
        assert result["name"] == "张三"  # 非敏感保持明文
        assert result["id_card"] != "110101199001011234"  # 敏感已加密
        assert decrypt(result["id_card"]) == "110101199001011234"

    def test_decrypt_dict_answers(self):
        """decrypt_dict_answers 解密敏感字段。"""
        fields = [
            {"id": "phone", "type": "text", "label": "手机", "config": {"sensitive": True}},
        ]
        encrypted = {"phone": encrypt("13800138000")}
        result = decrypt_dict_answers(encrypted, fields)
        assert result["phone"] == "13800138000"

    def test_mask_dict_answers(self):
        """mask_dict_answers 替换为 [ENCRYPTED]。"""
        fields = [
            {"id": "phone", "type": "text", "label": "手机", "config": {"sensitive": True}},
            {"id": "name", "type": "text", "label": "姓名", "config": {}},
        ]
        answers = {"phone": encrypt("13800138000"), "name": "李四"}
        result = mask_dict_answers(answers, fields)
        assert result["phone"] == "[ENCRYPTED]"
        assert result["name"] == "李四"

    def test_no_sensitive_fields(self):
        """无敏感字段时原样返回。"""
        fields = [{"id": "x", "type": "text", "label": "X", "config": {}}]
        answers = {"x": "hello"}
        assert encrypt_dict_answers(answers, fields) == answers
        assert mask_dict_answers(answers, fields) == answers

    def test_non_string_value_encrypted(self):
        """非字符串值（数字/列表）也能加密。"""
        fields = [{"id": "v", "type": "text", "label": "V", "config": {"sensitive": True}}]
        answers = {"v": 42}
        result = encrypt_dict_answers(answers, fields)
        assert result["v"] != 42
        # 解密后是 JSON 字符串
        assert decrypt(result["v"]) == "42"


# ── 3-4. 端点集成测试 ──


class TestSensitiveEndpointIntegration:
    def test_submit_encrypts_sensitive(self, client, db_session):
        """提交回复 → 数据库存储加密密文。"""
        form, token = _create_form_with_sensitive_fields(db_session)

        resp = client.post(f"/form/{token}/responses", json={
            "answers": {"name": "张三", "id_card": "110101199001011234", "phone": "13800138000"},
        })
        assert resp.status_code == 201

        # 从数据库直接读取，验证存储的是密文
        fr = db_session.query(FormResponse).filter(FormResponse.form_id == form.id).first()
        assert fr is not None
        assert fr.answers["name"] == "张三"  # 非敏感明文
        assert fr.answers["id_card"] != "110101199001011234"  # 敏感已加密
        assert fr.answers["phone"] != "13800138000"  # 敏感已加密

    def test_admin_list_decrypts(self, client, db_session, admin_user):
        """admin 查看回复列表 → 敏感字段解密。"""
        form, token = _create_form_with_sensitive_fields(db_session)
        _, admin_token = admin_user

        # 提交
        client.post(f"/form/{token}/responses", json={
            "answers": {"name": "李四", "id_card": "110101199001011234", "phone": "13800138000"},
        })

        # admin 查看
        resp = client.get(
            f"/api/forms/{form.id}/responses",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        item = resp.json()["items"][0]
        assert item["answers"]["id_card"] == "110101199001011234"  # 解密
        assert item["answers"]["phone"] == "13800138000"  # 解密
        assert item["answers"]["name"] == "李四"

    def test_non_admin_list_masked(self, client, db_session, normal_user):
        """非 admin 查看回复列表 → 敏感字段显示 [ENCRYPTED]。"""
        user_obj, _ = normal_user
        form, token = _create_form_with_sensitive_fields(db_session, owner_id=user_obj.id)
        _, user_token = normal_user

        # 提交
        client.post(f"/form/{token}/responses", json={
            "answers": {"name": "王五", "id_card": "110101199001011234", "phone": "13800138000"},
        })

        # 非 admin 查看
        resp = client.get(
            f"/api/forms/{form.id}/responses",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        item = resp.json()["items"][0]
        assert item["answers"]["id_card"] == "[ENCRYPTED]"
        assert item["answers"]["phone"] == "[ENCRYPTED]"
        assert item["answers"]["name"] == "王五"

    def test_admin_export_decrypts(self, client, db_session, admin_user):
        """admin 导出 → 敏感字段解密。"""
        form, token = _create_form_with_sensitive_fields(db_session)
        _, admin_token = admin_user

        client.post(f"/form/{token}/responses", json={
            "answers": {"name": "赵六", "id_card": "110101199001011234", "phone": "13800138000"},
        })

        resp = client.get(
            f"/api/forms/{form.id}/responses/export?format=json",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["answers"]["id_card"] == "110101199001011234"

    def test_stats_admin_decrypts(self, client, db_session, admin_user):
        """admin 查看统计 → 敏感字段解密后统计。"""
        form, token = _create_form_with_sensitive_fields(db_session)
        _, admin_token = admin_user

        client.post(f"/form/{token}/responses", json={
            "answers": {"name": "统计测试", "id_card": "110101199001011234", "phone": "13800138000"},
        })

        resp = client.get(
            f"/api/forms/{form.id}/responses/stats",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        stats = resp.json()
        assert stats["total"] == 1
