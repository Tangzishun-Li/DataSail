"""P10-1 AI 生成表单测试：mock httpx 响应（对齐 test_ai.py 的 FakeClient 模式）。

覆盖：
- 未配置 AI_API_KEY → 501 明确提示；
- 合法定义 → 200，返回 definition / fields_summary / warnings，字段 id 已规范化；
- 首次非法、重试合法 → 200（证明回退重试生效）；
- 重试后仍非法 → 422 逐条列出错误；
- markdown 围栏包裹的 JSON 也能解析；
- 未知字段类型 → 回退重试后仍 422 拒绝。
"""
from __future__ import annotations

import json as _json

import pytest
from fastapi.testclient import TestClient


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


def _login(client) -> str:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------- Fake httpx.Client（替换 app.routers.ai.Client；_call_chat 从 ai.py
# 导入后其 __globals__ 仍是 ai 模块，故 patch ai.Client 对 form_ai 同样生效） ----------

VALID_DEFINITION = {
    "fields": [
        {"id": "f_name", "type": "text", "label": "姓名", "required": True, "config": {"max_length": 50}},
        {"id": "f_phone", "type": "phone", "label": "手机号", "required": True, "config": {"format": "cn"}},
        {
            "id": "f_satis",
            "type": "radio",
            "label": "满意度",
            "required": True,
            "config": {"options": [{"label": "满意", "value": "满意"}, {"label": "不满意", "value": "不满意"}]},
        },
    ],
    "layout": {"columns": 1, "submit_text": "提交", "success_message": "感谢您的填写！"},
}

UNKNOWN_TYPE_DEFINITION = {
    "fields": [
        {"id": "f_a", "type": "text", "label": "姓名"},
        {"id": "f_b", "type": "star_rating_widget", "label": "评分"},
    ],
    "layout": {},
}


class _FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def json(self):
        return _json.loads(self.text)


class _FakeClient:
    """按顺序返回预设响应的假 Client；耗尽后重复最后一个（与 test_ai.py 一致）。"""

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
    return _json.dumps({"choices": [{"message": {"content": content}}]})


def _defn_json(defn: dict) -> str:
    return _json.dumps(defn, ensure_ascii=False)


@pytest.fixture(autouse=True)
def _fake_ai(monkeypatch):
    """默认注入假 httpx.Client 并启用 AI 配置（各测试按需改写 responses）。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "test-key")
    monkeypatch.setattr(settings, "ai_base_url", "http://fake-ai/v1")
    monkeypatch.setattr(settings, "ai_model", "fake-model")
    _FakeClient.responses = []
    _FakeClient.calls = []
    monkeypatch.setattr("app.routers.ai.Client", _FakeClient)


# ---------- 未配置 ----------

def test_generate_form_unconfigured_501(client, monkeypatch):
    """未配置 AI_API_KEY → 501，detail 明确提示去 .env 配置（与 generate-flow 同口径）。"""
    from app.config import settings

    monkeypatch.setattr(settings, "ai_api_key", "")
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": "做一个满意度调查表单"}, headers=_auth(token))
    assert r.status_code == 501, r.text
    assert "AI 未配置" in r.json()["detail"]
    assert "AI_API_KEY" in r.json()["detail"]


# ---------- 合法定义 ----------

def test_generate_form_valid_definition(client):
    """合法定义 → 200；返回 definition/fields_summary；请求载荷正确。"""
    _FakeClient.responses = [_FakeResponse(200, _completion(_defn_json(VALID_DEFINITION)))]
    token = _login(client)
    r = client.post(
        "/api/forms/ai/generate",
        json={"prompt": "做一个培训反馈表单，含姓名、手机号、满意度", "form_title": "培训反馈"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["definition"]["fields"][0]["id"] == "f_name"
    assert len(data["fields_summary"]) == 3
    assert data["fields_summary"][0] == {"type": "text", "label": "姓名"}
    assert data["warnings"] is None
    # 请求正确携带了 OpenAI 兼容载荷 + system prompt 关键约束
    call = _FakeClient.calls[-1]
    assert call["url"] == "http://fake-ai/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "fake-model"
    assert call["json"]["messages"][0]["role"] == "system"
    assert "只输出一个 JSON 对象" in call["json"]["messages"][0]["content"]
    assert "表单标题：培训反馈" in call["json"]["messages"][1]["content"]


def test_generate_form_normalizes_ids(client):
    """AI 给出重复/非 f_ 前缀 id → 200 且 id 已规范化为 f_ 前缀唯一。"""
    raw = {
        "fields": [
            {"id": "name", "type": "text", "label": "姓名"},
            {"id": "name", "type": "phone", "label": "手机号"},
            {"id": "", "type": "textarea", "label": "建议"},
        ],
        "layout": {},
    }
    _FakeClient.responses = [_FakeResponse(200, _completion(_defn_json(raw)))]
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": "反馈表单"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    ids = [f["id"] for f in data["definition"]["fields"]]
    assert ids == ["name", "f_ai1", "f_ai2"]
    assert data["warnings"] and "f_ai1" in data["warnings"][0]


# ---------- 回退重试 ----------

def test_generate_form_retry_after_invalid(client):
    """首次非法（缺 label）、重试合法 → 200，证明回退重试把错误清单拼回了 user msg。"""
    bad = {"fields": [{"id": "f_x", "type": "text", "label": ""}], "layout": {}}
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_defn_json(bad))),
        _FakeResponse(200, _completion(_defn_json(VALID_DEFINITION))),
    ]
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": "报名表"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["definition"]["fields"][0]["id"] == "f_name"
    # 第二次调用的 user msg 携带了上次的错误清单
    assert len(_FakeClient.calls) == 2
    retry_msg = _FakeClient.calls[-1]["json"]["messages"][1]["content"]
    assert "未通过校验" in retry_msg
    assert "label" in retry_msg


def test_generate_form_invalid_after_retry_422_lines(client):
    """重试后仍非法 → 422，detail 逐条列出错误。"""
    bad1 = {"fields": [{"id": "f_x", "type": "text", "label": ""}], "layout": {}}
    bad2 = {"fields": [{"id": "f_y", "type": "text"}, {"id": "", "type": "text", "label": "a"}], "layout": {}}
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_defn_json(bad1))),
        _FakeResponse(200, _completion(_defn_json(bad2))),
    ]
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": "登记表"}, headers=_auth(token))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "表单定义校验失败" in detail
    assert "- " in detail  # 逐条列出
    assert len(_FakeClient.calls) == 2


# ---------- markdown 围栏 ----------

def test_generate_form_fenced_json(client):
    """模型输出 markdown 围栏包裹的 JSON 也能解析。"""
    fenced = "```json\n" + _defn_json(VALID_DEFINITION) + "\n```"
    _FakeClient.responses = [_FakeResponse(200, _completion(fenced))]
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": "签到表"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["definition"]["fields"][1]["type"] == "phone"


# ---------- 未知字段类型 ----------

def test_generate_form_unknown_type_rejected(client):
    """未知字段类型（star_rating_widget）→ 回退重试后仍非法 → 422 拒绝并指出类型。"""
    _FakeClient.responses = [
        _FakeResponse(200, _completion(_defn_json(UNKNOWN_TYPE_DEFINITION))),
        _FakeResponse(200, _completion(_defn_json(UNKNOWN_TYPE_DEFINITION))),
    ]
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": "评分表"}, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "未知字段类型" in r.json()["detail"]
    assert "star_rating_widget" in r.json()["detail"]


# ---------- 入参校验 ----------

def test_generate_form_prompt_required(client):
    """prompt 为空串 → 422（pydantic min_length）。"""
    token = _login(client)
    r = client.post("/api/forms/ai/generate", json={"prompt": ""}, headers=_auth(token))
    assert r.status_code == 422, r.text
