"""Tests for form anomaly detection (Run65 Phase 10 P10-4).

覆盖（卡验收 ≥7 用例）：
- 纯函数单测：同 IP 高频突发 / 文本重复 / 3σ 数字离群 / 间隔过快 / 无异常；
- 端点测试：无 Key 仅本地 method=["local"] / 有 Key 且 LLM 正常 method 含 "ai" /
  LLM 挂掉仍 200 返回本地结果（静默降级）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Form, FormResponse, User

# ---------------------------------------------------------------------------
# Fixtures（与 test_form_analytics.py 同款隔离模式）
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    # 默认无 AI Key（本地规则独立成立）；AI 用例自行改写
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")

    from app.main import app

    return TestClient(app)


@pytest.fixture()
def auth_token(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture()
def db_session(client):
    from app import db as db_module

    with db_module.SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _create_form(db: Session, fields: list[dict] | None = None) -> Form:
    form = Form(
        name=f"anomaly-form-{id(fields) % 100000}",
        title="异常检测测试表单",
        definition={"fields": fields or [], "layout": {}},
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _add_response(
    db: Session,
    form_id: int,
    answers: dict,
    ip: str = "",
    created_at: datetime | None = None,
) -> FormResponse:
    r = FormResponse(
        form_id=form_id,
        answers=answers,
        status="submitted",
        respondent_ip=ip,
    )
    if created_at is not None:
        r.created_at = created_at
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def _iso(dt: datetime) -> str:
    return dt.isoformat()


# ---------------------------------------------------------------------------
# 纯函数单测：detect_anomalies
# ---------------------------------------------------------------------------


class _R:
    """轻量回复 dict 构造器。"""

    @staticmethod
    def make(rid: int, ip: str, created_at: datetime, answers: dict | None = None) -> dict:
        return {
            "id": rid,
            "respondent_ip": ip,
            "created_at": _iso(created_at),
            "answers": answers or {},
        }


FIELDS_TEXT_NUM = [
    {"id": "f_text", "type": "text", "label": "姓名", "config": {}},
    {"id": "f_num", "type": "number", "label": "年龄", "config": {}},
]

BASE_T = datetime(2026, 8, 22, 12, 0, 0)


def test_rule_burst_same_ip_high_frequency():
    """规则①：同 IP 60 秒内 ≥5 条 → 全部命中「提交耗时异常」。"""
    from app.routers.form_anomaly import detect_anomalies

    responses = [
        _R.make(i + 1, "1.2.3.4", BASE_T + timedelta(seconds=i * 10)) for i in range(6)
    ]
    hits = {a["response_id"]: a for a in detect_anomalies(responses, FIELDS_TEXT_NUM)}
    assert len(hits) == 6
    for a in hits.values():
        assert any("提交耗时异常" in r for r in a["reasons"])
        assert 0 <= a["score"] <= 1


def test_rule_text_duplicate():
    """规则②：text 答案完全相同出现 ≥3 次 → 命中「文本重复」。"""
    from app.routers.form_anomaly import detect_anomalies

    responses = [
        _R.make(1, "1.1.1.1", BASE_T, {"f_text": "垃圾广告内容"}),
        _R.make(2, "2.2.2.2", BASE_T + timedelta(minutes=1), {"f_text": "垃圾广告内容"}),
        _R.make(3, "3.3.3.3", BASE_T + timedelta(minutes=2), {"f_text": "垃圾广告内容"}),
        _R.make(4, "4.4.4.4", BASE_T + timedelta(minutes=3), {"f_text": "正常用户"}),
    ]
    hits = {a["response_id"]: a for a in detect_anomalies(responses, FIELDS_TEXT_NUM)}
    assert set(hits.keys()) == {1, 2, 3}
    assert any("文本重复" in r for r in hits[1]["reasons"])
    assert any("姓名" in r for r in hits[2]["reasons"])  # reasons 带字段 label
    assert 4 not in hits


def test_rule_number_outlier_3sigma():
    """规则③：number 值偏离均值 ±3σ（样本 ≥10）→ 命中「数字离群」；样本不足不启用。"""
    from app.routers.form_anomaly import detect_anomalies

    # 10 条正常值 50，1 条离群值 500 → z ≈ 15.7σ
    responses = [
        _R.make(i + 1, f"10.0.0.{i}", BASE_T + timedelta(minutes=i), {"f_num": 50})
        for i in range(10)
    ]
    responses.append(_R.make(11, "10.0.0.99", BASE_T + timedelta(minutes=30), {"f_num": 500}))

    hits = {a["response_id"]: a for a in detect_anomalies(responses, FIELDS_TEXT_NUM)}
    assert 11 in hits
    assert any("数字离群" in r for r in hits[11]["reasons"])
    assert all(i not in hits for i in range(1, 11))

    # 样本 <10 不启用：同样布局只有 9 条正常值时，离群值不报
    small = [r for r in responses if r["id"] != 11][:9]
    small.append(_R.make(99, "10.0.0.99", BASE_T + timedelta(minutes=40), {"f_num": 500}))
    assert detect_anomalies(small, FIELDS_TEXT_NUM) == []


def test_rule_fast_gap_between_responses():
    """规则④：同 IP 相邻回复间隔 <3 秒 → 命中「答题过快」（不触发①需 <5 条）。"""
    from app.routers.form_anomaly import detect_anomalies

    responses = [
        _R.make(1, "5.5.5.5", BASE_T),
        _R.make(2, "5.5.5.5", BASE_T + timedelta(milliseconds=800)),
        _R.make(3, "5.5.5.5", BASE_T + timedelta(seconds=20)),
    ]
    hits = {a["response_id"]: a for a in detect_anomalies(responses, FIELDS_TEXT_NUM)}
    # 只有第 2 条与上一条间隔 <3s；共 3 条 <5 条也不触发突发规则
    assert set(hits.keys()) == {2}
    assert any("答题过快" in r for r in hits[2]["reasons"])


def test_no_anomaly_clean_data():
    """无异常数据 → 空结果。"""
    from app.routers.form_anomaly import detect_anomalies

    responses = [
        _R.make(i + 1, f"192.168.0.{i}", BASE_T + timedelta(minutes=i * 10),
                {"f_text": f"用户{i}的正常填写", "f_num": 30 + i})
        for i in range(8)
    ]
    assert detect_anomalies(responses, FIELDS_TEXT_NUM) == []


def test_multi_rule_hit_score_accumulates():
    """同时命中多条规则 → reasons 合并、score 提升（封顶 1.0）。"""
    from app.routers.form_anomaly import detect_anomalies

    # 10 条相同文本 + 同 IP 密集提交：既重复又突发又过快
    responses = []
    for i in range(6):
        responses.append(
            _R.make(i + 1, "9.9.9.9", BASE_T + timedelta(seconds=i),
                    {"f_text": "一模一样的刷票文本", "f_num": 50})
        )
    hits = {a["response_id"]: a for a in detect_anomalies(responses, FIELDS_TEXT_NUM)}
    assert len(hits) == 6
    multi = hits[6]
    joined = " ".join(multi["reasons"])
    assert "提交耗时异常" in joined and "文本重复" in joined and "答题过快" in joined
    assert multi["score"] >= 1.0  # 三条规则命中 → 封顶


# ---------------------------------------------------------------------------
# 端点测试（mock ai.Client）
# ---------------------------------------------------------------------------


def _endpoint_payload(client, token, form_id, body=None):
    return client.post(
        f"/api/forms/{form_id}/responses/anomalies",
        json=body or {},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_endpoint_local_only_without_key(client, auth_token, db_session):
    """无 Key：仅本地规则，method=["local"]；scanned_count 正确。"""
    form = _create_form(db_session)
    base = datetime.now(timezone.utc)
    for i in range(6):
        _add_response(db_session, form.id, {}, ip="7.7.7.7",
                      created_at=base + timedelta(seconds=i * 5))

    r = _endpoint_payload(client, auth_token, form.id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["scanned_count"] == 6
    assert data["ai_enabled"] is False
    assert len(data["anomalies"]) == 6
    assert all(a["method"] == ["local"] for a in data["anomalies"])
    assert all(any("提交耗时异常" in x for x in a["reasons"]) for a in data["anomalies"])


def test_endpoint_with_ai_review_normal(client, auth_token, db_session, monkeypatch):
    """有 Key 且 LLM 正常：method 含 "ai"，score 融合 confidence。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "test-key")

    form = _create_form(db_session)
    base = datetime.now(timezone.utc)
    ids = []
    for i in range(5):
        rec = _add_response(db_session, form.id, {}, ip="8.8.8.8",
                            created_at=base + timedelta(seconds=i * 5))
        ids.append(rec.id)

    class _FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": _ai_content(ids)}}]}

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kwargs):
            return _FakeResponse()

    # form_anomaly 复用 ai._call_chat，故 patch ai 模块的 httpx.Client
    monkeypatch.setattr("app.routers.ai.Client", _FakeClient)

    r = _endpoint_payload(client, auth_token, form.id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ai_enabled"] is True
    assert len(data["anomalies"]) == 5
    for a in data["anomalies"]:
        assert a["method"] == ["local", "ai"]
        assert any(x.startswith("AI复核") for x in a["reasons"])
        assert a["score"] == 0.9  # max(local, confidence)=0.9


def _ai_content(ids: list[int]) -> str:
    """构造 LLM 返回的判定 JSON 文本。"""
    import json

    judgements = [
        {"response_id": rid, "is_anomalous": True, "confidence": 0.9,
         "reasons": ["确认为机器刷票"]}
        for rid in ids
    ]
    return json.dumps({"judgements": judgements}, ensure_ascii=False)


def test_endpoint_ai_down_still_returns_local(client, auth_token, db_session, monkeypatch):
    """LLM 挂掉（连接错误/非法 JSON）：仍 200，返回纯本地结果 method=["local"]。"""

    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "test-key")

    form = _create_form(db_session)
    base = datetime.now(timezone.utc)
    for i in range(5):
        _add_response(db_session, form.id, {}, ip="6.6.6.6",
                      created_at=base + timedelta(seconds=i * 5))

    class _BrokenClient:
        """post 直接抛 RequestError（模拟 LLM 服务挂掉）。"""

        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kwargs):
            raise RuntimeError("connection refused")

    monkeypatch.setattr("app.routers.ai.Client", _BrokenClient)

    r = _endpoint_payload(client, auth_token, form.id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ai_enabled"] is False
    assert len(data["anomalies"]) == 5
    assert all(a["method"] == ["local"] for a in data["anomalies"])

    # 非法 JSON 同样静默降级
    class _GarbageClient(_BrokenClient):
        def post(self, url, **kwargs):
            resp = type("R", (), {})()
            resp.status_code = 200
            resp.text = ""
            resp.json = lambda: {"choices": [{"message": {"content": "不是JSON"}}]}
            return resp

    monkeypatch.setattr("app.routers.ai.Client", _GarbageClient)
    r2 = _endpoint_payload(client, auth_token, form.id)
    assert r2.status_code == 200
    assert all(a["method"] == ["local"] for a in r2.json()["anomalies"])


def test_endpoint_response_ids_filter_and_auth(client, auth_token, db_session):
    """response_ids 过滤只扫指定条；未登录 401；他人表单 404。"""
    form = _create_form(db_session)
    base = datetime.now(timezone.utc)
    target = _add_response(db_session, form.id, {}, ip="7.7.7.7", created_at=base)
    _add_response(db_session, form.id, {}, ip="7.7.7.7", created_at=base + timedelta(seconds=1))
    _add_response(db_session, form.id, {}, ip="7.7.7.7", created_at=base + timedelta(seconds=2))
    _add_response(db_session, form.id, {}, ip="7.7.7.7", created_at=base + timedelta(seconds=3))
    _add_response(db_session, form.id, {}, ip="7.7.7.7", created_at=base + timedelta(seconds=4))

    # 未登录
    r_anon = client.post(f"/api/forms/{form.id}/responses/anomalies", json={})
    assert r_anon.status_code == 401

    # 只扫一条：该条自身不构成突发（窗口内仅 1 条）
    r_one = _endpoint_payload(client, auth_token, form.id, {"response_ids": [target.id]})
    assert r_one.status_code == 200
    assert r_one.json()["scanned_count"] == 1
    assert r_one.json()["anomalies"] == []

    # 全量扫：5 条命中
    r_all = _endpoint_payload(client, auth_token, form.id)
    assert r_all.json()["scanned_count"] == 5
    assert len(r_all.json()["anomalies"]) == 5

    # 他人表单 → 404（不泄露存在性）：建一个非 owner 用户
    other = User(username="someone", password_hash="x", is_admin=False)
    db_session.add(other)
    db_session.commit()
    from app.routers.deps import get_current_user

    from app.main import app as _app

    _app.dependency_overrides[get_current_user] = lambda: other
    try:
        r_forbidden = _endpoint_payload(client, auth_token, form.id)
        assert r_forbidden.status_code == 404
    finally:
        _app.dependency_overrides.pop(get_current_user, None)
