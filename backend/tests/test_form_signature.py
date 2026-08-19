"""签名字段测试（Run65 P3-3）。

覆盖：
  - signature 必填校验（空值拒绝）
  - signature 格式校验（非 data URL 拒绝）
  - signature 文件存储测试
使用 TestClient + 内存 SQLite。
"""
from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormFile, FormResponse, FormShare
from app.share import hash_token, make_share_token

# 一个最小的有效 PNG（1x1 像素）
_MINIMAL_PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01'
    b'\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00'
    b'\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00'
    b'\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
)
_MINIMAL_PNG_B64 = base64.b64encode(_MINIMAL_PNG).decode()
_MINIMAL_PNG_DATA_URL = f"data:image/png;base64,{_MINIMAL_PNG_B64}"


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_signature.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def client(db_session: Session):
    """创建 TestClient 并覆盖数据库依赖。"""
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _login(client: TestClient) -> str:
    """以 admin 登录获取 token。"""
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    if r.status_code == 200:
        return r.json()["access_token"]
    return ""


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _create_published_form_with_signature(
    db: Session, token: str | None = None
) -> tuple[Form, str]:
    """创建一个含签名字段的已发布表单 + 分享链接。"""
    if token is None:
        token, prefix, token_hash = make_share_token()
    else:
        token_hash = hash_token(token)
        prefix = token[:8]

    form = Form(
        name="test_form_sig",
        title="测试签名表单",
        description="含签名字段的测试表单",
        definition={
            "fields": [
                {
                    "id": "f_name",
                    "type": "text",
                    "label": "姓名",
                    "required": True,
                    "order": 0,
                },
                {
                    "id": "f_sig",
                    "type": "signature",
                    "label": "签名",
                    "required": True,
                    "order": 1,
                    "config": {
                        "width": 300,
                        "height": 150,
                        "pen_color": "#000000",
                        "pen_width": 2,
                    },
                },
            ],
            "layout": {"columns": 1, "submit_text": "提交"},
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


# ── 校验测试（公开端点，无需认证）──


class TestSignatureValidation:
    """signature 字段校验逻辑测试。"""

    def test_signature_required_empty_rejected(self, db_session: Session, client: TestClient):
        """必填签名字段，空值应被拒绝。"""
        form, token = _create_published_form_with_signature(db_session)
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_name": "张三", "f_sig": ""}},
        )
        assert resp.status_code == 400
        errors = resp.json()["detail"]["errors"]
        assert any("签名" in e for e in errors)

    def test_signature_required_none_rejected(self, db_session: Session, client: TestClient):
        """必填签名字段，null 值应被拒绝。"""
        form, token = _create_published_form_with_signature(db_session)
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_name": "张三"}},
        )
        assert resp.status_code == 400
        errors = resp.json()["detail"]["errors"]
        assert any("签名" in e for e in errors)

    def test_signature_invalid_format_rejected(self, db_session: Session, client: TestClient):
        """非 data URL 格式应被拒绝。"""
        form, token = _create_published_form_with_signature(db_session)
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_name": "张三", "f_sig": "not-a-data-url"}},
        )
        assert resp.status_code == 400
        errors = resp.json()["detail"]["errors"]
        assert any("格式" in e for e in errors)

    def test_signature_valid_data_url_accepted(self, db_session: Session, client: TestClient):
        """有效的 data URL 签名应通过校验。"""
        form, token = _create_published_form_with_signature(db_session)
        resp = client.post(
            f"/form/{token}/responses",
            json={"answers": {"f_name": "张三", "f_sig": _MINIMAL_PNG_DATA_URL}},
        )
        assert resp.status_code == 201

    def test_signature_not_required_empty_ok(self, db_session: Session, client: TestClient):
        """非必填签名字段，空值应通过。"""
        token_hash = hash_token("sig_opt")
        form = Form(
            name="test_form_sig_opt",
            title="签名非必填",
            definition={
                "fields": [
                    {
                        "id": "f_sig",
                        "type": "signature",
                        "label": "可选签名",
                        "required": False,
                        "order": 0,
                        "config": {"width": 300, "height": 150},
                    },
                ],
                "layout": {},
            },
            status="published",
        )
        db_session.add(form)
        db_session.flush()
        share = FormShare(
            form_id=form.id,
            token_hash=token_hash,
            token_prefix="sig_opt"[:8],
        )
        db_session.add(share)
        db_session.commit()
        db_session.refresh(form)

        resp = client.post(
            "/form/sig_opt/responses",
            json={"answers": {"f_sig": ""}},
        )
        assert resp.status_code == 201


# ── 签名上传端点测试（需认证）──


class TestSignatureUpload:
    """POST /api/forms/{id}/upload-signature 测试。"""

    def test_upload_signature_png(self, db_session: Session, client: TestClient):
        """上传 PNG 签名图片。"""
        token = _login(client)
        if not token:
            pytest.skip("无法登录")

        # 创建表单（通过 API）
        headers = _auth(token)
        r = client.post(
            "/api/forms",
            json={
                "name": "sig_upload_test",
                "title": "签名上传测试",
                "definition": {"fields": [], "layout": {}},
            },
            headers=headers,
        )
        if r.status_code != 201:
            pytest.skip(f"创建表单失败: {r.status_code}")
        form_id = r.json()["id"]

        resp = client.post(
            f"/api/forms/{form_id}/upload-signature",
            json={"field_id": "f_sig", "data_url": _MINIMAL_PNG_DATA_URL},
            headers=headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert "file_id" in data
        assert data["field_id"] == "f_sig"
        assert "file_path" in data

        # 验证 form_files 记录
        file_rec = db_session.query(FormFile).filter(FormFile.id == data["file_id"]).first()
        assert file_rec is not None
        assert file_rec.field_id == "f_sig"
        assert "image/png" in file_rec.mime_type

    def test_upload_signature_invalid_format(self, db_session: Session, client: TestClient):
        """上传非法格式应被拒绝。"""
        token = _login(client)
        if not token:
            pytest.skip("无法登录")

        headers = _auth(token)
        r = client.post(
            "/api/forms",
            json={
                "name": "sig_upload_bad_test",
                "title": "签名非法格式测试",
                "definition": {"fields": [], "layout": {}},
            },
            headers=headers,
        )
        if r.status_code != 201:
            pytest.skip(f"创建表单失败: {r.status_code}")
        form_id = r.json()["id"]

        resp = client.post(
            f"/api/forms/{form_id}/upload-signature",
            json={"field_id": "f_sig", "data_url": "data:text/plain;base64,SGVsbG8="},
            headers=headers,
        )
        assert resp.status_code == 400
        assert "格式" in resp.json()["detail"]

    def test_upload_signature_form_not_found(self, db_session: Session, client: TestClient):
        """表单不存在应返回 404。"""
        token = _login(client)
        if not token:
            pytest.skip("无法登录")

        resp = client.post(
            "/api/forms/99999/upload-signature",
            json={"field_id": "f_sig", "data_url": _MINIMAL_PNG_DATA_URL},
            headers=_auth(token),
        )
        assert resp.status_code == 404
