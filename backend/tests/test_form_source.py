"""Run65-P1-5 form_source 引擎节点测试（≥5 条：all 模式/recent/since/fields 投影/filter）。

使用内存 SQLite + SQLAlchemy SessionMock 测试 execute_form_source 函数。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.engine.dsl import DataFrame, FormSourceConfig
from app.engine.nodes.sources import execute_form_source
from app.models import Base
from app.models.forms import FormResponse


# ---------- fixtures ----------

@pytest.fixture()
def db_session():
    """创建内存 SQLite 引擎并初始化 forms 表结构，返回 Session。"""
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


def _insert_response(
    db: Session,
    form_id: int,
    answers: dict,
    created_at: datetime | None = None,
    ip: str = "",
    status: str = "submitted",
) -> int:
    """辅助：插入一条 form_responses 行并返回 id。"""
    resp = FormResponse(
        form_id=form_id,
        answers=answers,
        respondent_ip=ip,
        status=status,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(resp)
    db.commit()
    db.refresh(resp)
    return resp.id


# ---------- 测试用例 ----------


class TestFormSourceAll:
    """all 模式：读取全部回复，展平 answers。"""

    def test_all_mode_basic(self, db_session):
        form_id = 1
        _insert_response(db_session, form_id, {"name": "张三", "score": 85})
        _insert_response(db_session, form_id, {"name": "李四", "score": 92})

        cfg = FormSourceConfig(form_id=form_id, mode="all", include_metadata=False)
        df = execute_form_source(cfg, db_session)

        assert len(df.records) == 2
        names = {r["name"] for r in df.records}
        assert names == {"张三", "李四"}

    def test_all_mode_empty(self, db_session):
        cfg = FormSourceConfig(form_id=999, mode="all")
        df = execute_form_source(cfg, db_session)
        assert df.records == []
        assert df.schema == []


class TestFormSourceRecent:
    """recent 模式：倒序取最近 N 条。"""

    def test_recent_mode(self, db_session):
        form_id = 2
        t1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        t2 = datetime(2026, 1, 2, tzinfo=timezone.utc)
        t3 = datetime(2026, 1, 3, tzinfo=timezone.utc)
        _insert_response(db_session, form_id, {"v": 1}, created_at=t1)
        _insert_response(db_session, form_id, {"v": 2}, created_at=t2)
        _insert_response(db_session, form_id, {"v": 3}, created_at=t3)

        cfg = FormSourceConfig(form_id=form_id, mode="recent", limit=2, include_metadata=False)
        df = execute_form_source(cfg, db_session)

        assert len(df.records) == 2
        # recent 模式倒序：最近的先出现
        assert df.records[0]["v"] == 3
        assert df.records[1]["v"] == 2


class TestFormSourceSince:
    """since 模式：增量读取指定时间之后的回复。"""

    def test_since_mode(self, db_session):
        form_id = 3
        t1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        t2 = datetime(2026, 6, 15, tzinfo=timezone.utc)
        t3 = datetime(2026, 12, 31, tzinfo=timezone.utc)
        _insert_response(db_session, form_id, {"v": 1}, created_at=t1)
        _insert_response(db_session, form_id, {"v": 2}, created_at=t2)
        _insert_response(db_session, form_id, {"v": 3}, created_at=t3)

        cfg = FormSourceConfig(
            form_id=form_id, mode="since", since_time="2026-06-01T00:00:00", include_metadata=False
        )
        df = execute_form_source(cfg, db_session)

        assert len(df.records) == 2
        values = {r["v"] for r in df.records}
        assert values == {2, 3}

    def test_since_mode_invalid_format(self, db_session):
        cfg = FormSourceConfig(
            form_id=1, mode="since", since_time="not-a-date", include_metadata=False
        )
        with pytest.raises(ValueError, match="since 时间格式无效"):
            execute_form_source(cfg, db_session)


class TestFormSourceFields:
    """fields 投影：仅输出指定列。"""

    def test_fields_projection(self, db_session):
        form_id = 4
        _insert_response(db_session, form_id, {"name": "王五", "score": 77, "extra": "x"})

        cfg = FormSourceConfig(
            form_id=form_id, mode="all", fields=["name", "score"], include_metadata=False
        )
        df = execute_form_source(cfg, db_session)

        assert len(df.records) == 1
        assert set(df.records[0].keys()) == {"name", "score"}
        assert df.records[0]["name"] == "王五"
        assert df.records[0]["score"] == 77


class TestFormSourceFilter:
    """filter 过滤：safe_eval 沙箱表达式过滤行。"""

    def test_filter_basic(self, db_session):
        form_id = 5
        _insert_response(db_session, form_id, {"name": "A", "score": 50})
        _insert_response(db_session, form_id, {"name": "B", "score": 90})
        _insert_response(db_session, form_id, {"name": "C", "score": 75})

        cfg = FormSourceConfig(
            form_id=form_id, mode="all", filter="score > 70", include_metadata=False
        )
        df = execute_form_source(cfg, db_session)

        assert len(df.records) == 2
        names = {r["name"] for r in df.records}
        assert names == {"B", "C"}

    def test_filter_with_metadata(self, db_session):
        form_id = 6
        _insert_response(db_session, form_id, {"score": 30}, ip="1.2.3.4")
        _insert_response(db_session, form_id, {"score": 95}, ip="5.6.7.8")

        cfg = FormSourceConfig(form_id=form_id, mode="all", filter="score >= 90")
        df = execute_form_source(cfg, db_session)

        assert len(df.records) == 1
        rec = df.records[0]
        assert rec["score"] == 95
        assert rec["_ip"] == "5.6.7.8"
        assert "_response_id" in rec
        assert "_submitted_at" in rec
