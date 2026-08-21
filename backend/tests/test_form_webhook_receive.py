"""第三方表单 Webhook 接收测试（Run65 P7-2）。

覆盖：
- Typeform/JotForm/Tally payload 解析（service 层单元 + API 层端到端）
- 外部回复正确写入 form_responses，answers JSON 与 DataSail 格式一致
- field_mapping 正确映射字段（含未映射字段保留原键）
- 签名校验：Typeform/Tally HMAC 正确/错误/缺失 → 403
- 未配置映射 → 404；表单未发布 → 410；坏 payload → 400
- 映射 CRUD：创建（重复 409）/列表/更新/删除 + 归属校验
"""
from __future__ import annotations

import hashlib
import hmac

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models.forms import Form, FormResponse
from app.models.form_webhook import ExternalFormMapping
from app.services.webhook_receive_service import apply_field_mapping, parse_payload


# ── Fixtures ──


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_webhook_receive.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        # 默认管理员（同 init_db 口径：admin/admin123，测试直接登录用）
        from app.security import hash_password

        session.add(
            models.User(
                username="admin",
                password_hash=hash_password("admin123"),
                is_admin=True,
                must_change_password=False,
            )
        )
        session.commit()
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


@pytest.fixture()
def auth_headers(client: TestClient):
    """登录拿 Bearer token（默认管理员 admin/admin123）。"""
    resp = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_form(db: Session, *, status: str = "published", name: str = "wh_form") -> Form:
    form = Form(
        name=name,
        title="Webhook 测试表单",
        definition={
            "fields": [
                {"id": "name", "type": "text", "label": "姓名", "order": 0},
                {"id": "email", "type": "email", "label": "邮箱", "order": 1},
                {"id": "satisfaction", "type": "rating", "label": "满意度", "order": 2},
            ],
            "layout": {},
        },
        status=status,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _create_mapping(
    db: Session,
    form: Form,
    *,
    platform: str,
    external_form_id: str,
    field_mapping: dict | None = None,
    secret: str = "",
    is_active: bool = True,
) -> ExternalFormMapping:
    m = ExternalFormMapping(
        form_id=form.id,
        platform=platform,
        external_form_id=external_form_id,
        field_mapping=field_mapping or {},
        signature_secret=secret,
        is_active=is_active,
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return m


def _hmac_header(secret: str, body: bytes, prefix: bool = True) -> str:
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={sig}" if prefix else sig


TYPEFORM_PAYLOAD = {
    "event_type": "form_response",
    "form_response": {
        "form_id": "tf123",
        "submitted_at": "2026-08-21T08:00:00Z",
        "answers": [
            {"field": {"id": "q1", "type": "text"}, "type": "text", "text": "张三"},
            {"field": {"id": "q2", "type": "email"}, "type": "email", "email": "zs@test.com"},
            {"field": {"id": "q3", "type": "number"}, "type": "number", "number": 5},
        ],
    },
}

JOTFORM_PAYLOAD = {
    "formID": "jf456",
    "ip": "1.2.3.4",
    "rawRequest": {
        "q5_name": "李四",
        "q6_email": "ls@test.com",
    },
}

TALLY_PAYLOAD = {
    "eventType": "form_response",
    "data": {
        "formId": "ta789",
        "responseId": "resp1",
        "answers": [
            {"questionId": "tq1", "type": "TEXT", "value": "王五"},
            {"questionId": "tq2", "type": "EMAIL", "value": "ww@test.com"},
        ],
    },
}


# ── Service 层单元测试 ──


class TestParsers:
    def test_typeform_basic(self):
        result = parse_payload("typeform", TYPEFORM_PAYLOAD)
        assert result["answers"] == {
            "q1": "张三", "q2": "zs@test.com", "q3": 5,
        }
        assert result["created_at"] is not None

    def test_typeform_choice_and_choices(self):
        payload = {
            "form_response": {
                "answers": [
                    {"field": {"id": "c1"}, "type": "choice", "choice": {"label": "选项A"}},
                    {"field": {"id": "c2"}, "type": "choices", "choices": {"labels": ["A", "B"]}},
                    {"field": {"id": "c3"}, "type": "choice", "choice": {"label": "", "other": "自定义"}},
                ]
            }
        }
        result = parse_payload("typeform", payload)
        assert result["answers"]["c1"] == "选项A"
        assert result["answers"]["c2"] == ["A", "B"]
        assert result["answers"]["c3"] == "自定义"

    def test_jotform_basic(self):
        result = parse_payload("jotform", JOTFORM_PAYLOAD)
        assert result["answers"] == {"name": "李四", "email": "ls@test.com"}
        assert result["respondent_ip"] == "1.2.3.4"

    def test_jotform_flat_top_level(self):
        """无 rawRequest 时从顶层解析（忽略元数据键）。"""
        result = parse_payload("jotform", {"q7_phone": "13800138000"})
        assert result["answers"] == {"phone": "13800138000"}

    def test_jotform_list_value(self):
        result = parse_payload("jotform", {"rawRequest": {"q1_tags[]": ["a", "", "b"]}})
        assert result["answers"]["tags[]"] == ["a", "b"]

    def test_tally_basic(self):
        result = parse_payload("tally", TALLY_PAYLOAD)
        assert result["answers"] == {"tq1": "王五", "tq2": "ww@test.com"}

    def test_tally_select_and_multiselect(self):
        payload = {
            "data": {
                "answers": [
                    {"questionId": "s1", "type": "SELECT", "value": {"id": "o1", "option": "选项A"}},
                    {"questionId": "s2", "type": "MULTI_SELECT", "value": ["A", "B"]},
                    {"questionId": "s3", "type": "NUMBER", "value": "4.5"},
                ]
            }
        }
        result = parse_payload("tally", payload)
        assert result["answers"]["s1"] == "选项A"
        assert result["answers"]["s2"] == ["A", "B"]
        assert result["answers"]["s3"] == 4.5

    def test_unknown_platform_raises(self):
        with pytest.raises(ValueError, match="不支持"):
            parse_payload("google_forms", {})

    def test_typeform_missing_form_response_raises(self):
        with pytest.raises(ValueError, match="form_response"):
            parse_payload("typeform", {"event_type": "form_response"})

    def test_apply_mapping(self):
        parsed = {"answers": {"q1": "a", "q2": "b", "qx": "z"}, "respondent_ip": "", "created_at": None}
        final = apply_field_mapping(parsed, {"q1": "name", "q2": "email"})
        assert final["answers"] == {"name": "a", "email": "b", "qx": "z"}

    def test_apply_mapping_empty_keeps_keys(self):
        parsed = {"answers": {"q1": "a"}, "respondent_ip": "", "created_at": None}
        final = apply_field_mapping(parsed, {})
        assert final["answers"] == {"q1": "a"}


# ── API 层：接收端点 ──


class TestReceiveEndpoints:
    def test_typeform_creates_response(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(
            db_session, form, platform="typeform", external_form_id="tf123",
            field_mapping={"q1": "name", "q2": "email", "q3": "satisfaction"},
        )
        resp = client.post("/api/forms/webhook/receive/typeform", json=TYPEFORM_PAYLOAD)
        assert resp.status_code == 201, resp.text
        data = resp.json()
        row = db_session.get(FormResponse, data["id"])
        assert row is not None
        assert row.form_id == form.id
        # answers JSON 与 DataSail 格式一致：{field_id: value}
        assert row.answers == {"name": "张三", "email": "zs@test.com", "satisfaction": 5}
        assert row.share_token == "inbound:typeform"

    def test_jotform_creates_response(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(
            db_session, form, platform="jotform", external_form_id="jf456",
            field_mapping={"name": "name", "email": "email"},
        )
        resp = client.post("/api/forms/webhook/receive/jotform", json=JOTFORM_PAYLOAD)
        assert resp.status_code == 201
        data = resp.json()
        row = db_session.get(FormResponse, data["id"])
        assert row.answers == {"name": "李四", "email": "ls@test.com"}
        assert row.respondent_ip == "1.2.3.4"

    def test_tally_creates_response(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(
            db_session, form, platform="tally", external_form_id="ta789",
            field_mapping={"tq1": "name", "tq2": "email"},
        )
        resp = client.post("/api/forms/webhook/receive/tally", json=TALLY_PAYLOAD)
        assert resp.status_code == 201
        data = resp.json()
        row = db_session.get(FormResponse, data["id"])
        assert row.answers == {"name": "王五", "email": "ww@test.com"}

    def test_unmapped_external_fields_keep_original_keys(self, client, db_session):
        """field_mapping 未覆盖的字段保留原键，不丢数据。"""
        form = _create_form(db_session)
        _create_mapping(
            db_session, form, platform="typeform", external_form_id="tf123",
            field_mapping={"q1": "name"},  # q2/q3 不映射
        )
        resp = client.post("/api/forms/webhook/receive/typeform", json=TYPEFORM_PAYLOAD)
        assert resp.status_code == 201
        row = db_session.get(FormResponse, resp.json()["id"])
        assert row.answers["name"] == "张三"
        assert row.answers["q2"] == "zs@test.com"
        assert row.answers["q3"] == 5

    def test_no_mapping_returns_404(self, client, db_session):
        _create_form(db_session)
        resp = client.post("/api/forms/webhook/receive/typeform", json=TYPEFORM_PAYLOAD)
        assert resp.status_code == 404

    def test_inactive_mapping_returns_404(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="typeform", external_form_id="tf123",
                        is_active=False)
        resp = client.post("/api/forms/webhook/receive/typeform", json=TYPEFORM_PAYLOAD)
        assert resp.status_code == 404

    def test_unpublished_form_returns_410(self, client, db_session):
        form = _create_form(db_session, status="draft")
        _create_mapping(db_session, form, platform="typeform", external_form_id="tf123")
        resp = client.post("/api/forms/webhook/receive/typeform", json=TYPEFORM_PAYLOAD)
        assert resp.status_code == 410

    def test_bad_payload_returns_400(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="typeform", external_form_id="tf123")
        resp = client.post(
            "/api/forms/webhook/receive/typeform",
            # 带 form_id 能定位映射，但 answers 非数组 → 解析失败 400
            json={"event_type": "form_response",
                  "form_response": {"form_id": "tf123", "answers": "bad"}},
        )
        assert resp.status_code == 400

    def test_non_json_body_returns_400(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="jotform", external_form_id="jf456")
        resp = client.post(
            "/api/forms/webhook/receive/jotform",
            content=b"not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 400

    def test_query_param_form_id_fallback(self, client, db_session):
        """payload 缺表单 ID 时回退 query 参数定位映射。"""
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="jotform", external_form_id="jf456",
                        field_mapping={"name": "name"})
        payload = {"rawRequest": {"q5_name": "赵六"}}  # 无 formID
        resp = client.post(
            "/api/forms/webhook/receive/jotform?form_id=jf456", json=payload
        )
        assert resp.status_code == 201
        row = db_session.get(FormResponse, resp.json()["id"])
        assert row.answers == {"name": "赵六"}


# ── 签名校验 ──


class TestSignature:
    def test_typeform_valid_signature(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="typeform", external_form_id="tf123",
                        secret="s3cret")
        import json as _json

        body = _json.dumps(TYPEFORM_PAYLOAD).encode()
        resp = client.post(
            "/api/forms/webhook/receive/typeform",
            content=body,
            headers={"Content-Type": "application/json",
                     "X-Typeform-Signature": _hmac_header("s3cret", body)},
        )
        assert resp.status_code == 201, resp.text

    def test_typeform_wrong_signature_returns_403(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="typeform", external_form_id="tf123",
                        secret="s3cret")
        resp = client.post(
            "/api/forms/webhook/receive/typeform",
            json=TYPEFORM_PAYLOAD,
            headers={"X-Typeform-Signature": "sha256=" + "0" * 64},
        )
        assert resp.status_code == 403

    def test_typeform_missing_signature_returns_403(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="typeform", external_form_id="tf123",
                        secret="s3cret")
        resp = client.post("/api/forms/webhook/receive/typeform", json=TYPEFORM_PAYLOAD)
        assert resp.status_code == 403

    def test_tally_valid_signature(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="tally", external_form_id="ta789",
                        field_mapping={"tq1": "name"}, secret="tsecret")
        import json as _json

        body = _json.dumps(TALLY_PAYLOAD).encode()
        resp = client.post(
            "/api/forms/webhook/receive/tally",
            content=body,
            headers={"Content-Type": "application/json",
                     "Tally-Signature": _hmac_header("tsecret", body)},
        )
        assert resp.status_code == 201, resp.text

    def test_tally_wrong_signature_returns_403(self, client, db_session):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="tally", external_form_id="ta789",
                        secret="tsecret")
        resp = client.post(
            "/api/forms/webhook/receive/tally",
            json=TALLY_PAYLOAD,
            headers={"Tally-Signature": "deadbeef"},
        )
        assert resp.status_code == 403

    def test_jotform_no_secret_passes(self, client, db_session):
        """JotForm 官方无签名：未配置密钥时直接放行。"""
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="jotform", external_form_id="jf456")
        resp = client.post("/api/forms/webhook/receive/jotform", json=JOTFORM_PAYLOAD)
        assert resp.status_code == 201


# ── 映射 CRUD ──


class TestMappingCrud:
    def test_create_list_update_delete(self, client, db_session, auth_headers):
        form = _create_form(db_session)
        # 创建
        resp = client.post(
            "/api/forms/webhook/mappings",
            json={
                "form_id": form.id,
                "platform": "typeform",
                "external_form_id": "tf_ext_1",
                "field_mapping": {"q1": "name"},
                "signature_secret": "k1",
            },
            headers=auth_headers,
        )
        assert resp.status_code == 201, resp.text
        mid = resp.json()["id"]
        assert resp.json()["has_secret"] is True
        assert resp.json()["webhook_url"] == "/api/forms/webhook/receive/typeform"

        # 列表
        resp = client.get("/api/forms/webhook/mappings", headers=auth_headers)
        assert resp.status_code == 200
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["platform"] == "typeform"
        assert items[0]["form_title"] == "Webhook 测试表单"

        # 更新
        resp = client.patch(
            f"/api/forms/webhook/mappings/{mid}",
            json={"field_mapping": {"q1": "name", "q2": "email"}, "is_active": False},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["field_mapping"]["q2"] == "email"
        assert resp.json()["is_active"] is False
        assert resp.json()["has_secret"] is True  # 未传 secret = 不改

        # 删除
        resp = client.delete(f"/api/forms/webhook/mappings/{mid}", headers=auth_headers)
        assert resp.status_code == 200
        assert db_session.query(ExternalFormMapping).count() == 0

    def test_duplicate_platform_external_id_returns_409(self, client, db_session, auth_headers):
        form = _create_form(db_session)
        _create_mapping(db_session, form, platform="tally", external_form_id="dup1")
        resp = client.post(
            "/api/forms/webhook/mappings",
            json={"form_id": form.id, "platform": "tally", "external_form_id": "dup1"},
            headers=auth_headers,
        )
        assert resp.status_code == 409

    def test_invalid_platform_rejected(self, client, db_session, auth_headers):
        form = _create_form(db_session)
        resp = client.post(
            "/api/forms/webhook/mappings",
            json={"form_id": form.id, "platform": "google_forms", "external_form_id": "x"},
            headers=auth_headers,
        )
        assert resp.status_code == 422

    def test_requires_auth(self, client, db_session):
        resp = client.get("/api/forms/webhook/mappings")
        assert resp.status_code in (401, 403)
