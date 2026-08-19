"""表单回复 SSE 事件推送测试（Run65 P2-4）。

覆盖：form_response.created 事件发布 + _visible 可见性 + 格式化。
注意：SSE 端点流式测试不适用 TestClient（会缓冲整个响应导致挂起），
改用 test_events.py 的 SseHarness 模式——此处聚焦单元级验证。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.events import _visible, format_sse, publish_form_response, replay_after, reset
from app.models.forms import Form, FormResponse, FormShare
from app.share import hash_token, make_share_token


@pytest.fixture(autouse=True)
def _reset_events():
    """每个测试前重置事件总线。"""
    reset()
    yield
    reset()


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_events.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


def _create_published_form(db: Session, owner_id: int | None = None) -> tuple[Form, str]:
    """创建一个已发布的表单和对应的分享链接，返回 (form, token)。"""
    token, prefix, token_hash = make_share_token()
    form = Form(
        name="test_form",
        title="测试表单",
        definition={
            "fields": [
                {"id": "f1", "type": "text", "label": "姓名", "required": True},
            ],
            "layout": {"columns": 1},
        },
        status="published",
        owner_id=owner_id,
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


# ── 事件发布测试 ──

class TestPublishFormResponse:
    """publish_form_response 函数的单元测试。"""

    def test_publish_creates_event_with_correct_type(self, db_session: Session):
        """发布表单回复事件，验证事件类型为 form_response.created。"""
        form, _ = _create_published_form(db_session, owner_id=1)
        response = FormResponse(
            form_id=form.id,
            answers={"f1": "张三"},
            status="submitted",
        )
        db_session.add(response)
        db_session.commit()
        db_session.refresh(response)

        seq = publish_form_response(form_id=form.id, form_owner_id=1, response=response)
        assert seq is not None
        assert seq > 0

    def test_publish_includes_response_data(self, db_session: Session):
        """发布事件包含完整的 response 数据。"""
        form, _ = _create_published_form(db_session, owner_id=2)
        response = FormResponse(
            form_id=form.id,
            answers={"f1": "测试回答"},
            status="submitted",
        )
        db_session.add(response)
        db_session.commit()
        db_session.refresh(response)

        seq = publish_form_response(form_id=form.id, form_owner_id=2, response=response)
        assert seq is not None

        events = replay_after(None, cutoff=seq, user_id=2, is_admin=False)
        assert len(events) == 1
        ev = events[0]
        assert ev["type"] == "form_response.created"
        assert ev["data"]["response_id"] == response.id
        assert ev["data"]["form_id"] == form.id
        assert ev["data"]["answers"] == {"f1": "测试回答"}
        assert ev["data"]["status"] == "submitted"

    def test_publish_no_owner_visible_to_admin(self, db_session: Session):
        """owner_id 为 None 时，管理员仍可见。"""
        form, _ = _create_published_form(db_session, owner_id=None)
        response = FormResponse(
            form_id=form.id,
            answers={"f1": "匿名"},
            status="submitted",
        )
        db_session.add(response)
        db_session.commit()
        db_session.refresh(response)

        seq = publish_form_response(form_id=form.id, form_owner_id=None, response=response)
        assert seq is not None

        # 管理员可见
        events = replay_after(None, cutoff=seq, user_id=999, is_admin=True)
        assert len(events) == 1
        # 非管理员不可见（user_id 为 None 不匹配）
        events = replay_after(None, cutoff=seq, user_id=999, is_admin=False)
        assert len(events) == 0

    def test_publish_event_format_sse(self, db_session: Session):
        """format_sse 输出合法 SSE 格式。"""
        form, _ = _create_published_form(db_session, owner_id=1)
        response = FormResponse(
            form_id=form.id,
            answers={"f1": "格式测试"},
            status="submitted",
        )
        db_session.add(response)
        db_session.commit()
        db_session.refresh(response)

        seq = publish_form_response(form_id=form.id, form_owner_id=1, response=response)
        events = replay_after(None, cutoff=seq, user_id=1, is_admin=False)
        assert len(events) == 1

        sse_text = format_sse(events[0])
        assert sse_text.startswith(f"id: {seq}\n")
        assert "data: " in sse_text
        assert sse_text.endswith("\n\n")
        # 解析 data 行的 JSON
        for line in sse_text.split("\n"):
            if line.startswith("data: "):
                payload = json.loads(line[6:])
                assert payload["type"] == "form_response.created"
                assert payload["seq"] == seq


# ── 可见性测试 ──

class TestFormResponseVisibility:
    """_visible 对 form_response.* 事件的可见性逻辑。"""

    def test_owner_sees_own_form_response(self):
        """表单 owner 可见自己的 form_response.created 事件。"""
        event = {"type": "form_response.created", "user_id": 1}
        assert _visible(event, user_id=1, is_admin=False) is True

    def test_admin_sees_all_form_responses(self):
        """管理员可见所有 form_response.created 事件。"""
        event = {"type": "form_response.created", "user_id": 1}
        assert _visible(event, user_id=999, is_admin=True) is True

    def test_non_owner_non_admin_cannot_see(self):
        """非 owner 非管理员不可见 form_response.created 事件。"""
        event = {"type": "form_response.created", "user_id": 1}
        assert _visible(event, user_id=999, is_admin=False) is False

    def test_run_events_still_visible_to_admin(self):
        """回归：run.* 事件管理员仍可见。"""
        event = {"type": "run.completed", "user_id": 1}
        assert _visible(event, user_id=999, is_admin=True) is True

    def test_notification_not_visible_to_admin(self):
        """回归：notification 事件管理员不可见（仅本人）。"""
        event = {"type": "notification.created", "user_id": 1}
        assert _visible(event, user_id=999, is_admin=True) is False

    def test_owner_user_id_match(self):
        """事件 user_id 匹配时无论 admin 与否都可见。"""
        event = {"type": "form_response.created", "user_id": 5}
        assert _visible(event, user_id=5, is_admin=False) is True
        assert _visible(event, user_id=5, is_admin=True) is True


# ── 端到端发布+replay 测试 ──

class TestFormResponseE2E:
    """模拟「提交回复 → 事件入缓冲 → SSE 客户端 replay」的完整流程。"""

    def test_submit_then_replay(self, db_session: Session):
        """模拟回复提交后，SSE 客户端通过 replay 获取事件。"""
        form, _ = _create_published_form(db_session, owner_id=10)

        # 模拟 3 条回复提交
        ids = []
        for name in ["Alice", "Bob", "Charlie"]:
            response = FormResponse(
                form_id=form.id,
                answers={"f1": name},
                status="submitted",
            )
            db_session.add(response)
            db_session.commit()
            db_session.refresh(response)
            seq = publish_form_response(form_id=form.id, form_owner_id=10, response=response)
            ids.append((response.id, seq))

        # SSE 客户端 replay（last_event_id=None → 全量补发）
        all_events = replay_after(None, cutoff=ids[-1][1], user_id=10, is_admin=False)
        assert len(all_events) == 3
        assert [e["data"]["answers"]["f1"] for e in all_events] == ["Alice", "Bob", "Charlie"]

        # SSE 客户端断线重连（last_event_id = Bob 的 seq）
        bob_seq = ids[1][1]
        replay_events = replay_after(bob_seq, cutoff=ids[-1][1], user_id=10, is_admin=False)
        assert len(replay_events) == 1
        assert replay_events[0]["data"]["answers"]["f1"] == "Charlie"
