"""P10-2 AI 回复分析测试：mock httpx 响应（对齐 test_ai.py 的 _FakeClient 模式）。

覆盖：
- 未配置 AI_API_KEY → 501（文案与 generate-flow 对齐）；
- 正常结构 → 200：field_analyses / overall_summary / analyzed_count，
  sentiment 三数字之和 = 该字段有效文本条数，prompt 带字段分组文本；
- LLM 返回非法 JSON → 重试 1 次后仍失败 → 502 友好文案；
- 首次非法、重试合法 → 200（回退重试生效）；
- response_ids 超过 200 条 → 400；
- field_ids 全部非文本字段 → 200 + skipped_fields + 不调 LLM；
- markdown 围栏包裹的 JSON 也能解析；
- 鉴权：非表单 owner 访问 → 404；未登录 → 401。

P10-5 追加（ai-report 总结报告）：
- compute_report_stats 纯函数：趋势计数/分布 top3/数字摘要/文本计数/空输入；
- 无 Key → 501；days 越界 → 422；LLM 正常 → 完整结构；
- LLM 失败重试 1 次 → 降级 stats 有 + narrative null + degraded true；
- 已删除/归档回复排除；未登录 401。
"""
from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Form, FormResponse, User


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """临时 SQLite 元数据库 + 测试客户端（与 test_ai.py 同款隔离模式）。"""
    meta_db = tmp_path / "meta.db"
    monkeypatch.setenv("DATASAIL_DATABASE_URL", f"sqlite:///{meta_db}")
    monkeypatch.setenv("DATASAIL_JWT_SECRET", "test-secret")

    from app import db as db_module

    db_module.configure(f"sqlite:///{meta_db}")
    db_module.init_db()

    from app.main import app

    return TestClient(app)


@pytest.fixture()
def auth_token(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture()
def db_session(client):
    """直连 DB 会话，用于造表单/回复数据。"""
    from app import db as db_module

    with db_module.SessionLocal() as session:
        yield session


# ---------- Fake httpx.Client（替换 app.routers.ai.Client，对齐 test_ai.py） ----------


class _FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def json(self):
        import json as _json

        return _json.loads(self.text)


class _FakeClient:
    """按顺序返回预设响应的假 Client；耗尽后重复最后一个。"""

    responses: list[_FakeResponse] = []
    calls: list[dict] = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url: str, **kwargs):
        _FakeClient.calls.append({"url": url, "headers": kwargs.get("headers"), "json": kwargs.get("json")})
        if len(_FakeClient.responses) <= 1:
            return _FakeClient.responses[0]
        return _FakeClient.responses.pop(0)


def _completion(content: str) -> str:
    import json as _json

    return _json.dumps({"choices": [{"message": {"content": content}}]})


def _json_dumps(obj) -> str:
    import json as _json

    return _json.dumps(obj, ensure_ascii=False)


AI_OK = {
    "field_analyses": [
        {
            "field_id": "f_text",
            "label": "改进建议",
            "sentiment": {"positive": 1, "neutral": 0, "negative": 1},
            "keywords": ["界面", "速度"],
            "categories": ["功能建议", "性能问题"],
        }
    ],
    "overall_summary": "用户整体反馈偏中性，主要关注界面易用性与加载速度两类问题。",
}


@pytest.fixture(autouse=True)
def _fake_ai(monkeypatch):
    """默认注入假 httpx.Client，并启用 AI 配置（各测试按需改写 responses）。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "test-key")
    monkeypatch.setattr(settings, "ai_base_url", "http://fake-ai/v1")
    monkeypatch.setattr(settings, "ai_model", "fake-model")
    _FakeClient.responses = []
    _FakeClient.calls = []
    monkeypatch.setattr("app.routers.ai.Client", _FakeClient)


# ---------- 种子数据 ----------

FIELDS = [
    {"id": "f_text", "type": "text", "label": "改进建议", "config": {}},
    {"id": "f_area", "type": "textarea", "label": "详细描述", "config": {}},
    {"id": "f_num", "type": "number", "label": "评分", "config": {}},
]


def _seed_form(db: Session, owner_id: int = 1, fields: list[dict] | None = None) -> Form:
    form = Form(
        name=f"ai-analysis-{owner_id}-{id(fields)}",
        title="AI 分析测试表单",
        definition={"fields": fields or FIELDS, "layout": {}},
        status="published",
        owner_id=owner_id,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    return form


def _add_responses(db: Session, form_id: int, answers_list: list[dict]) -> list[int]:
    ids = []
    for answers in answers_list:
        r = FormResponse(form_id=form_id, answers=answers, status="submitted")
        db.add(r)
        db.commit()
        db.refresh(r)
        ids.append(r.id)
    return ids


# ---------- 用例 ----------

def test_ai_analysis_unconfigured_501(client, auth_token, db_session, monkeypatch):
    """未配置 AI_API_KEY → 501，文案与 generate-flow 对齐。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    form = _seed_form(db_session)
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 501, r.text
    assert "AI 未配置" in r.json()["detail"]
    assert "AI_API_KEY" in r.json()["detail"]


def test_ai_analysis_valid_structure(client, auth_token, db_session):
    """正常路径：sentiment 数字之和 = 有效文本条数；prompt 带字段分组文本与 JSON 约束。"""
    db = db_session
    form = _seed_form(db)
    _add_responses(
        db,
        form.id,
        [
            {"f_text": "界面很好用", "f_area": "", "f_num": 5},
            {"f_text": "加载太慢了", "f_area": "希望优化性能"},
        ],
    )
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(AI_OK)))]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    # f_text 有 2 条有效文本（第 2 条回复的 f_area 才有 textarea 内容）
    fa = data["field_analyses"][0]
    assert fa["field_id"] == "f_text"
    assert sum(fa["sentiment"].values()) == 2
    assert data["analyzed_count"] == 2
    assert data["skipped_fields"] == []
    assert "界面" in data["overall_summary"] or data["overall_summary"]
    # prompt 组装：system 带 JSON 结构约束，user 带字段标签 + 文本内容
    call = _FakeClient.calls[-1]
    assert call["url"] == "http://fake-ai/v1/chat/completions"
    sys_msg = call["json"]["messages"][0]["content"]
    user_msg = call["json"]["messages"][1]["content"]
    assert '"field_analyses"' in sys_msg and "overall_summary" in sys_msg
    assert "【字段 f_text】" in user_msg and "改进建议" in user_msg
    assert "界面很好用" in user_msg and "加载太慢了" in user_msg
    assert "【字段 f_area】" in user_msg and "希望优化性能" in user_msg
    # number 字段不进 prompt
    assert "【字段 f_num】" not in user_msg


def test_ai_analysis_invalid_json_retry_then_502(client, auth_token, db_session):
    """LLM 返回非 JSON → 回退重试 1 次，仍失败 → 502 友好文案（共调用 2 次 LLM）。"""
    db = db_session
    form = _seed_form(db)
    _add_responses(db, form.id, [{"f_text": "还行"}])
    _FakeClient.responses = [_FakeResponse(200, _completion("抱歉，我无法分析"))]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 502, r.text
    assert "AI 分析暂不可用" in r.json()["detail"]
    assert len(_FakeClient.calls) == 2  # 重试 1 次生效
    assert "重新输出完整 JSON" in _FakeClient.calls[1]["json"]["messages"][1]["content"]


def test_ai_analysis_retry_then_valid(client, auth_token, db_session):
    """首次非法、回退重试合法 → 200（回退重试生效）。"""
    db = db_session
    form = _seed_form(db)
    _add_responses(db, form.id, [{"f_text": "还不错"}])
    _FakeClient.responses = [
        _FakeResponse(200, _completion("这不是 JSON")),
        _FakeResponse(200, _completion(_json_dumps(AI_OK))),
    ]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    assert len(_FakeClient.calls) == 2
    assert r.json()["field_analyses"][0]["field_id"] == "f_text"


def test_ai_analysis_fenced_json(client, auth_token, db_session):
    """模型输出 markdown 围栏包裹的 JSON 也能解析（复用 _strip_code_fence）。"""
    db = db_session
    form = _seed_form(db)
    _add_responses(db, form.id, [{"f_text": "可以"}])
    _FakeClient.responses = [_FakeResponse(200, _completion("```json\n" + _json_dumps(AI_OK) + "\n```"))]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["field_analyses"][0]["keywords"] == ["界面", "速度"]


def test_ai_analysis_too_many_responses_400(client, auth_token, db_session):
    """显式指定超过 200 条 response_ids → 400 提示。"""
    db = db_session
    form = _seed_form(db)
    ids = list(range(1, 202))
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={"response_ids": ids},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 400, r.text
    assert "200" in r.json()["detail"]
    assert _FakeClient.calls == []  # 校验前置，不调 LLM


def test_ai_analysis_no_text_fields_skipped(client, auth_token, db_session):
    """field_ids 全部是非文本字段 → 200 + skipped_fields 清单，且不调 LLM。"""
    db = db_session
    form = _seed_form(db)
    _add_responses(db, form.id, [{"f_num": 3}])
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={"field_ids": ["f_num", "f_missing"]},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data["skipped_fields"]) == {"f_num", "f_missing"}
    assert data["field_analyses"] == []
    assert data["analyzed_count"] == 1
    assert _FakeClient.calls == []  # 无有效文本短路，未调 LLM


def test_ai_analysis_default_recent_50(client, auth_token, db_session):
    """缺省入参 = 最近 50 条 × 全部文本类字段。"""
    db = db_session
    form = _seed_form(db)
    for i in range(55):
        _add_responses(db, form.id, [{"f_text": f"反馈{i}"}])
    # 同一时刻写入时也必须能稳定取到最新 50 条。
    db.query(FormResponse).filter_by(form_id=form.id).update({"created_at": datetime(2026, 1, 1)})
    db.commit()
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(AI_OK)))]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["analyzed_count"] == 50
    user_msg = _FakeClient.calls[-1]["json"]["messages"][1]["content"]
    # 最近 50 条 = 反馈54（最新）… 反馈5；反馈4 及更早的不进 prompt
    assert "50. 反馈5" in user_msg
    f_text_section = user_msg.split("【字段 f_area】")[0]
    assert "反馈4\n" not in f_text_section  # 第 51 新的反馈4 被排除
    assert "1. 反馈54" in f_text_section


def test_ai_analysis_not_owner_404_and_unauthorized_401(client, auth_token, db_session, monkeypatch):
    """鉴权：非表单 owner（非 admin）→ 404（不泄露存在性）；未登录 → 401。"""
    from app.security import hash_password

    db = db_session
    other = User(username="someone", password_hash=hash_password("pass123456"), is_admin=False)
    db.add(other)
    db.commit()
    db.refresh(other)
    form = _seed_form(db, owner_id=other.id)
    # admin 是超管可见全部；用 other 自己的 token 访问别人（admin=1）的表单才走 404
    login = client.post("/api/auth/login", json={"username": "someone", "password": "pass123456"})
    assert login.status_code == 200, login.text
    other_token = login.json()["access_token"]
    admin_form = _seed_form(db, owner_id=1)
    _add_responses(db, admin_form.id, [{"f_text": "内容"}])
    r = client.post(
        f"/api/forms/{admin_form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert r.status_code == 404, r.text
    r2 = client.post(f"/api/forms/{form.id}/responses/ai-analysis", json={})
    assert r2.status_code == 401, r2.text


def test_ai_analysis_deleted_and_archived_excluded(client, auth_token, db_session):
    """已删除/已归档的回复不参与分析（与回复列表同口径）。"""
    from datetime import datetime, timezone

    db = db_session
    form = _seed_form(db)
    ids = _add_responses(db, form.id, [{"f_text": "正常"}, {"f_text": "已删除"}, {"f_text": "已归档"}])
    db.query(FormResponse).filter(FormResponse.id == ids[1]).update({"deleted_at": datetime.now(timezone.utc)})
    db.query(FormResponse).filter(FormResponse.id == ids[2]).update({"archived_at": datetime.now(timezone.utc)})
    db.commit()
    _FakeClient.responses = [_FakeResponse(200, _completion(_json_dumps(AI_OK)))]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-analysis",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["analyzed_count"] == 1


# ===========================================================================
# P10-5：AI 总结报告（ai-report）用例
# ===========================================================================

REPORT_FIELDS = [
    {
        "id": "r_channel",
        "type": "select",
        "label": "来源渠道",
        "config": {
            "options": [
                {"label": "线上广告", "value": "ad"},
                {"label": "朋友推荐", "value": "ref"},
            ]
        },
    },
    {"id": "r_score", "type": "number", "label": "评分", "config": {}},
    {"id": "r_text", "type": "text", "label": "备注", "config": {}},
]

REPORT_OK = {
    "title": "近 30 天回复分析报告",
    "summary": "共收集回复若干条，整体呈上升趋势，主要来源为朋友推荐，评分均值良好。",
    "highlights": ["朋友推荐占比最高", "评分均值稳定"],
    "field_insights": [{"field_id": "r_channel", "label": "来源渠道", "insight": "朋友推荐是主要来源渠道"}],
    "recommendations": ["继续加大推荐激励"],
}


def _report_ai_json() -> str:
    return _completion(_json_dumps(REPORT_OK))


def test_compute_report_stats_pure():
    """纯函数单测：趋势计数 + 分布 top3（选项映射 label）+ 数字摘要 + 文本计数。"""
    from datetime import datetime, timezone

    from app.routers.form_response_ai import compute_report_stats

    class _R:
        def __init__(self, day, answers):
            self.created_at = datetime(2026, 8, day, 12, 0, tzinfo=timezone.utc)
            self.answers = answers

    responses = [
        _R(1, {"r_channel": "ad", "r_score": 4, "r_text": "不错"}),
        _R(1, {"r_channel": ["ref"], "r_score": 5}),
        _R(2, {"r_channel": "ref", "r_text": ""}),
        _R(2, {}),
    ]
    stats = compute_report_stats(responses, REPORT_FIELDS)  # type: ignore[arg-type]

    assert stats["total_responses"] == 4
    # 趋势：按 UTC 日期聚合
    assert stats["daily_trend"] == {"2026-08-01": 2, "2026-08-02": 2}
    # select 分布：值 ad/ref 映射为选项 label；top3 排序正确
    channel = stats["fields"]["r_channel"]
    assert channel["total_answers"] == 3
    assert [t["value"] for t in channel["top3"]][:2] == ["朋友推荐", "线上广告"]
    assert channel["top3"][0]["count"] == 2 and channel["top3"][1]["count"] == 1
    # number 字段附数字摘要
    score = stats["fields"]["r_score"]
    assert score["avg"] == 4.5 and score["min"] == 4 and score["max"] == 5
    # text 计数：空串不计
    assert stats["fields"]["r_text"]["total_answers"] == 1
    assert stats["text_responses_count"] == 1


def test_compute_report_stats_empty():
    """纯函数：空输入 → 零骨架。"""
    from app.routers.form_response_ai import compute_report_stats

    stats = compute_report_stats([], REPORT_FIELDS)
    assert stats["total_responses"] == 0
    assert stats["daily_trend"] == {}
    assert stats["text_responses_count"] == 0
    assert set(stats["fields"].keys()) == {"r_channel", "r_score", "r_text"}
    assert all(f["top3"] == [] for f in stats["fields"].values())


def test_ai_report_unconfigured_501(client, auth_token, db_session, monkeypatch):
    """无 AI Key → 501（本地统计骨架也不出，前端隐藏入口）。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    form = _seed_form(db_session)
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-report",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 501, r.text
    assert "AI 未配置" in r.json()["detail"]


def test_ai_report_days_out_of_range_400(client, auth_token, db_session):
    """days 越界（>365 / <1）→ 400 档校验错误。"""
    form = _seed_form(db_session)
    headers = {"Authorization": f"Bearer {auth_token}"}
    r1 = client.post(
        f"/api/forms/{form.id}/responses/ai-report", json={"days": 366}, headers=headers
    )
    assert r1.status_code in (400, 422), r1.text
    r2 = client.post(
        f"/api/forms/{form.id}/responses/ai-report", json={"days": 0}, headers=headers
    )
    assert r2.status_code in (400, 422), r2.text


def test_ai_report_valid_structure(client, auth_token, db_session):
    """LLM 正常 → 200 完整结构：stats + narrative + generated_at，prompt 带统计摘要。"""
    db = db_session
    form = Form(
        name="ai-report-1",
        title="报告测试表单",
        definition={"fields": REPORT_FIELDS, "layout": {}},
        status="published",
        owner_id=1,
    )
    db.add(form)
    db.commit()
    db.refresh(form)
    _add_responses(
        db,
        form.id,
        [
            {"r_channel": "ad", "r_score": 4, "r_text": "界面不错"},
            {"r_channel": "ref", "r_score": 5},
            {"r_channel": "ref"},
        ],
    )
    _FakeClient.responses = [_FakeResponse(200, _report_ai_json())]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-report",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["degraded"] is False
    assert data["responses_in_window"] == 3
    assert data["range_days"] == 30  # 缺省 days
    assert data["generated_at"]
    # 本地统计底稿
    assert data["stats"]["total_responses"] == 3
    assert data["stats"]["fields"]["r_channel"]["top3"][0]["value"] == "朋友推荐"
    # LLM 叙事
    assert data["narrative"]["title"] == REPORT_OK["title"]
    assert len(data["narrative"]["highlights"]) <= 6
    assert len(data["narrative"]["recommendations"]) <= 5
    # prompt 组装：system 带 JSON 结构约束，user 带统计数字
    sys_msg = _FakeClient.calls[-1]["json"]["messages"][0]["content"]
    user_msg = _FakeClient.calls[-1]["json"]["messages"][1]["content"]
    assert '"field_insights"' in sys_msg and "recommendations" in sys_msg
    assert "总回复数：3" in user_msg
    assert "朋友推荐" in user_msg and "峰值日" in user_msg


def test_ai_report_llm_fail_degrades(client, auth_token, db_session):
    """LLM 失败重试 1 次 → 仍失败不抛错：stats 照常返回 + narrative null + degraded true。"""
    db = db_session
    form = _seed_form(db, fields=REPORT_FIELDS)
    _add_responses(db, form.id, [{"r_channel": "ad"}])
    _FakeClient.responses = [_FakeResponse(200, _completion("抱歉无法生成"))]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-report",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["degraded"] is True
    assert data["narrative"] is None
    assert "暂不可用" in data["degraded_reason"]
    assert data["stats"]["total_responses"] == 1  # 本地统计骨架照常可用
    assert len(_FakeClient.calls) == 2  # 重试 1 次生效
    assert "重新输出完整 JSON" in _FakeClient.calls[1]["json"]["messages"][1]["content"]


def test_ai_report_deleted_archived_and_days_window(client, auth_token, db_session):
    """已删除/归档回复排除；窗口外的旧回复不计入。"""
    from datetime import datetime, timedelta, timezone as tz

    db = db_session
    form = _seed_form(db, fields=REPORT_FIELDS)
    ids = _add_responses(
        db, form.id, [{"r_channel": "ad"}, {"r_channel": "ref"}, {"r_channel": "ad"}]
    )
    now = datetime.now(tz.utc)
    db.query(FormResponse).filter(FormResponse.id == ids[1]).update(
        {"deleted_at": now - timedelta(hours=1)}
    )
    db.query(FormResponse).filter(FormResponse.id == ids[2]).update(
        {"created_at": now - timedelta(days=40)}  # 落在缺省 30 天窗口外
    )
    db.commit()
    _FakeClient.responses = [_FakeResponse(200, _report_ai_json())]
    r = client.post(
        f"/api/forms/{form.id}/responses/ai-report",
        json={},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["stats"]["total_responses"] == 1
    assert data["responses_in_window"] == 1
    assert list(data["stats"]["daily_trend"].values()) == [1]


def test_ai_report_unauthorized_401(client, db_session):
    """未登录访问 ai-report → 401。"""
    form = _seed_form(db_session)
    r = client.post(f"/api/forms/{form.id}/responses/ai-report", json={})
    assert r.status_code == 401, r.text
