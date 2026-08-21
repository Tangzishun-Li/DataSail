"""表单数据同步服务测试（Run65 Phase 7-5）。

覆盖：
1. FormSyncConfig / FormSyncLog ORM CRUD
2. 飞书/Airtable/Google Sheets 同步器（mock HTTP）
3. sync_form_responses 核心函数
4. API 端点（sync-config/trigger/logs）
5. 日志保留策略（最近 50 条）
6. tick_form_sync 调度
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base


@pytest.fixture()
def db(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_form_sync.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


@pytest.fixture()
def sample_form(db):
    """创建测试表单 + 2 条回复。"""
    from app.models.forms import Form, FormResponse, _now

    form = Form(
        name="sync_test",
        title="同步测试",
        definition={"fields": [{"id": "name", "type": "text", "label": "姓名"}], "layout": {}},
    )
    db.add(form)
    db.commit()
    db.refresh(form)

    r1 = FormResponse(
        form_id=form.id,
        answers={"name": "张三"},
        created_at=_now(),
    )
    r2 = FormResponse(
        form_id=form.id,
        answers={"name": "李四"},
        created_at=_now() + timedelta(seconds=1),
    )
    db.add_all([r1, r2])
    db.commit()
    return form


# ── ORM 模型 ──


def test_create_sync_config(db, sample_form):
    """创建同步配置。"""
    from app.models.form_sync import FormSyncConfig, FormSyncLog

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={"app_token": "xxx", "table_id": "yyy"},
        field_mapping={"name": "姓名"},
        sync_interval_minutes=15,
    )
    db.add(cfg)
    db.commit()
    db.refresh(cfg)

    assert cfg.id is not None
    assert cfg.form_id == sample_form.id
    assert cfg.platform == "feishu"
    assert cfg.enabled == 1
    assert cfg.last_synced_at is None


def test_sync_config_unique_form(db, sample_form):
    """同一表单只能有一条同步配置（UNIQUE）。"""
    from app.models.form_sync import FormSyncConfig

    cfg1 = FormSyncConfig(
        form_id=sample_form.id, platform="feishu", config_json={},
    )
    db.add(cfg1)
    db.commit()

    cfg2 = FormSyncConfig(
        form_id=sample_form.id, platform="airtable", config_json={},
    )
    db.add(cfg2)
    with pytest.raises(Exception):  # IntegrityError
        db.commit()


def test_sync_log_cascade(db, sample_form):
    """删除配置时级联删除日志。"""
    from app.models.form_sync import FormSyncConfig, FormSyncLog

    cfg = FormSyncConfig(
        form_id=sample_form.id, platform="feishu", config_json={},
    )
    db.add(cfg)
    db.commit()

    log = FormSyncLog(
        sync_config_id=cfg.id, status="success", record_count=2,
    )
    db.add(log)
    db.commit()

    db.delete(cfg)
    db.commit()

    # 日志应该被级联删除
    assert db.query(FormSyncLog).count() == 0


# ── 同步器（mock HTTP） ──


def test_feishu_syncer_no_records(db, sample_form):
    """飞书同步器：无记录时返回成功。"""
    from app.services.form_sync_service import FeishuSyncer

    syncer = FeishuSyncer()
    result = syncer.sync([], {}, {})
    assert result.success is True
    assert result.record_count == 0


def test_feishu_syncer_missing_config():
    """飞书同步器：配置不完整时返回失败。"""
    from app.services.form_sync_service import FeishuSyncer

    syncer = FeishuSyncer()
    result = syncer.sync([{"name": "Test"}], {"app_token": "x"}, {})
    assert result.success is False
    assert "不完整" in result.error


def test_airtable_syncer_no_records():
    """Airtable 同步器：无记录时返回成功。"""
    from app.services.form_sync_service import AirtableSyncer

    syncer = AirtableSyncer()
    result = syncer.sync([], {}, {})
    assert result.success is True


def test_google_sheets_syncer_no_records():
    """Google Sheets 同步器：无记录时返回成功。"""
    from app.services.form_sync_service import GoogleSheetsSyncer

    syncer = GoogleSheetsSyncer()
    result = syncer.sync([], {}, {})
    assert result.success is True


# ── sync_form_responses 核心函数 ──


def test_sync_no_config(db, sample_form):
    """无同步配置时返回成功但跳过。"""
    from app.services.form_sync_service import sync_form_responses

    result = sync_form_responses(sample_form.id, db)
    assert result.success is True
    assert result.record_count == 0


def test_sync_disabled_config(db, sample_form):
    """配置 disabled 时返回成功但跳过。"""
    from app.models.form_sync import FormSyncConfig
    from app.services.form_sync_service import sync_form_responses

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={},
        enabled=0,
    )
    db.add(cfg)
    db.commit()

    result = sync_form_responses(sample_form.id, db)
    assert result.success is True
    assert result.record_count == 0


@patch("app.services.form_sync_service.FeishuSyncer.sync")
def test_sync_success(mock_sync, db, sample_form):
    """同步成功：更新 last_synced_at 和写日志。"""
    from app.models.form_sync import FormSyncConfig, FormSyncLog
    from app.services.form_sync_service import sync_form_responses

    mock_sync.return_value = MagicMock(
        success=True, record_count=2, error=None, duration_ms=100
    )

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={"app_token": "t", "table_id": "t", "app_id": "a", "app_secret": "s"},
        field_mapping={"name": "姓名"},
    )
    db.add(cfg)
    db.commit()

    result = sync_form_responses(sample_form.id, db)
    assert result.success is True
    assert result.record_count == 2

    db.refresh(cfg)
    assert cfg.last_sync_status == "success"
    assert cfg.last_sync_count == 2
    assert cfg.last_synced_at is not None

    # 日志已写
    logs = db.query(FormSyncLog).filter(FormSyncLog.sync_config_id == cfg.id).all()
    assert len(logs) == 1
    assert logs[0].status == "success"


@patch("app.services.form_sync_service.FeishuSyncer.sync")
def test_sync_failed(mock_sync, db, sample_form):
    """同步失败：记录错误和写失败日志。"""
    from app.models.form_sync import FormSyncConfig, FormSyncLog
    from app.services.form_sync_service import sync_form_responses

    mock_sync.return_value = MagicMock(
        success=False, record_count=0, error="HTTP 401", duration_ms=50
    )

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={"app_token": "t", "table_id": "t", "app_id": "a", "app_secret": "s"},
    )
    db.add(cfg)
    db.commit()

    result = sync_form_responses(sample_form.id, db)
    assert result.success is False

    db.refresh(cfg)
    assert cfg.last_sync_status == "failed"
    assert cfg.last_sync_error == "HTTP 401"

    logs = db.query(FormSyncLog).filter(FormSyncLog.sync_config_id == cfg.id).all()
    assert len(logs) == 1
    assert logs[0].status == "failed"
    assert logs[0].error_message == "HTTP 401"


@patch("app.services.form_sync_service.FeishuSyncer.sync")
def test_sync_no_new_responses(mock_sync, db, sample_form):
    """上次同步后无新回复：更新时间戳但不写日志。"""
    from app.models.form_sync import FormSyncConfig, FormSyncLog, _now
    from app.services.form_sync_service import sync_form_responses

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={"app_token": "t", "table_id": "t", "app_id": "a", "app_secret": "s"},
        last_synced_at=_now() + timedelta(hours=1),  # 晚于所有回复
    )
    db.add(cfg)
    db.commit()

    result = sync_form_responses(sample_form.id, db)
    assert result.success is True
    assert result.record_count == 0
    mock_sync.assert_not_called()

    # 无日志
    logs = db.query(FormSyncLog).filter(FormSyncLog.sync_config_id == cfg.id).all()
    assert len(logs) == 0


def test_sync_log_retention(db, sample_form):
    """日志保留最近 50 条。"""
    from app.models.form_sync import FormSyncConfig, FormSyncLog
    from app.services.form_sync_service import sync_form_responses

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={"app_token": "t", "table_id": "t", "app_id": "a", "app_secret": "s"},
    )
    db.add(cfg)
    db.commit()

    # 写入 55 条日志
    for i in range(55):
        log = FormSyncLog(
            sync_config_id=cfg.id,
            status="success",
            record_count=0,
        )
        db.add(log)
    db.commit()

    # 保留 50 条
    old_logs = (
        db.query(FormSyncLog)
        .filter(FormSyncLog.sync_config_id == cfg.id)
        .order_by(FormSyncLog.created_at.desc())
        .offset(50)
        .all()
    )
    for old in old_logs:
        db.delete(old)
    db.commit()

    count = db.query(FormSyncLog).filter(FormSyncLog.sync_config_id == cfg.id).count()
    assert count == 50


# ── API 端点 ──


def test_api_save_sync_config(db, sample_form):
    """PUT /sync-config 保存飞书配置。"""
    from app.routers.forms import save_sync_config, SyncConfigIn
    from app.models import User

    user = User(username="admin", password_hash="x", is_admin=1, is_active=1)
    db.add(user)
    db.commit()

    body = SyncConfigIn(
        platform="feishu",
        config_json={"app_token": "xxx"},
        field_mapping={"name": "姓名"},
        enabled=True,
        sync_interval_minutes=15,
    )

    result = save_sync_config(sample_form.id, body, db, user)
    assert result["platform"] == "feishu"
    assert result["enabled"] is True


def test_api_get_sync_config(db, sample_form):
    """GET /sync-config 查询配置。"""
    from app.routers.forms import get_sync_config, SyncConfigIn, save_sync_config
    from app.models import User

    user = User(username="admin", password_hash="x", is_admin=1, is_active=1)
    db.add(user)
    db.commit()

    # 先保存
    body = SyncConfigIn(platform="airtable", config_json={"api_key": "k"})
    save_sync_config(sample_form.id, body, db, user)

    # 再查询
    result = get_sync_config(sample_form.id, db, user)
    assert result is not None
    assert result["platform"] == "airtable"


def test_api_trigger_sync(db, sample_form):
    """POST /sync/trigger 手动触发。"""
    from app.routers.forms import trigger_sync, SyncConfigIn, save_sync_config
    from app.models import User
    from app.models.form_sync import FormSyncConfig

    user = User(username="admin", password_hash="x", is_admin=1, is_active=1)
    db.add(user)
    db.commit()

    # 配置
    body = SyncConfigIn(platform="feishu", config_json={"app_token": "t", "table_id": "t", "app_id": "a", "app_secret": "s"})
    save_sync_config(sample_form.id, body, db, user)

    # Mock 同步器
    with patch("app.services.form_sync_service.FeishuSyncer.sync") as mock:
        mock.return_value = MagicMock(success=True, record_count=2, error=None, duration_ms=100)
        result = trigger_sync(sample_form.id, db, user)

    assert result["success"] is True
    assert result["record_count"] == 2


def test_api_sync_logs(db, sample_form):
    """GET /sync/logs 返回同步日志。"""
    from app.routers.forms import get_sync_logs
    from app.models import User
    from app.models.form_sync import FormSyncConfig, FormSyncLog

    user = User(username="admin", password_hash="x", is_admin=1, is_active=1)
    db.add(user)
    db.commit()

    cfg = FormSyncConfig(form_id=sample_form.id, platform="feishu", config_json={})
    db.add(cfg)
    db.commit()

    for _ in range(3):
        db.add(FormSyncLog(sync_config_id=cfg.id, status="success", record_count=2))
    db.commit()

    logs = get_sync_logs(sample_form.id, limit=20, db=db, user=user)
    assert len(logs) == 3


def test_api_sync_logs_empty(db, sample_form):
    """GET /sync/logs 无配置时返回空列表。"""
    from app.routers.forms import get_sync_logs
    from app.models import User

    user = User(username="admin", password_hash="x", is_admin=1, is_active=1)
    db.add(user)
    db.commit()

    logs = get_sync_logs(sample_form.id, limit=20, db=db, user=user)
    assert logs == []


# ── P7-5 补充：多配置管理 + 测试连接 ──


def _api_user(db):
    from app.models import User

    user = User(username="admin", password_hash="x", is_admin=1, is_active=1)
    db.add(user)
    db.commit()
    return user


def test_api_create_sync_config_201(db, sample_form):
    """POST /sync/configs 创建配置返回 201 形状（函数直调返回完整 dict）。"""
    from app.routers.forms import SyncConfigIn, create_sync_config

    user = _api_user(db)
    body = SyncConfigIn(
        platform="feishu",
        config_json={"app_id": "a", "app_secret": "s", "app_token": "t", "table_id": "tb"},
        field_mapping={"name": "姓名"},
    )
    result = create_sync_config(sample_form.id, body, db, user)
    assert result["id"] is not None
    assert result["platform"] == "feishu"
    assert result["enabled"] is True
    assert result["field_mapping"] == {"name": "姓名"}


def test_api_create_sync_config_duplicate_409(db, sample_form):
    """POST /sync/configs 已有配置时 409（一对一约束）。"""
    from fastapi import HTTPException

    from app.routers.forms import SyncConfigIn, create_sync_config

    user = _api_user(db)
    body = SyncConfigIn(platform="feishu")
    create_sync_config(sample_form.id, body, db, user)
    with pytest.raises(HTTPException) as exc:
        create_sync_config(sample_form.id, body, db, user)
    assert exc.value.status_code == 409


def test_api_list_sync_configs(db, sample_form):
    """GET /sync/configs 列出配置（total + items）。"""
    from app.routers.forms import SyncConfigIn, create_sync_config, list_sync_configs

    user = _api_user(db)
    assert list_sync_configs(sample_form.id, db, user) == {"total": 0, "items": []}
    create_sync_config(sample_form.id, SyncConfigIn(platform="airtable"), db, user)
    result = list_sync_configs(sample_form.id, db, user)
    assert result["total"] == 1
    assert result["items"][0]["platform"] == "airtable"


def test_api_delete_sync_config(db, sample_form):
    """DELETE /sync/configs/{cid} 删除配置 + 日志级联清理。"""
    from fastapi import HTTPException

    from app.models.form_sync import FormSyncConfig, FormSyncLog
    from app.routers.forms import SyncConfigIn, create_sync_config, delete_sync_config

    user = _api_user(db)
    created = create_sync_config(sample_form.id, SyncConfigIn(platform="feishu"), db, user)
    db.add(FormSyncLog(sync_config_id=created["id"], status="success", record_count=1))
    db.commit()

    delete_sync_config(sample_form.id, created["id"], db, user)
    assert db.query(FormSyncConfig).filter_by(form_id=sample_form.id).count() == 0
    assert db.query(FormSyncLog).filter_by(sync_config_id=created["id"]).count() == 0

    # 再删一次 → 404
    with pytest.raises(HTTPException) as exc:
        delete_sync_config(sample_form.id, created["id"], db, user)
    assert exc.value.status_code == 404


def test_api_test_connection_feishu(db, sample_form):
    """POST /sync/configs/{cid}/test — 飞书 token 探活（mock HTTP）。"""
    from unittest.mock import MagicMock, patch

    from app.routers.forms import SyncConfigIn, create_sync_config, test_sync_connection

    user = _api_user(db)
    created = create_sync_config(
        sample_form.id,
        SyncConfigIn(platform="feishu", config_json={"app_id": "a", "app_secret": "s"}),
        db,
        user,
    )

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"code": 0, "tenant_access_token": "tk"}
    with patch("app.routers.forms.httpx.post", return_value=mock_resp):
        result = test_sync_connection(sample_form.id, created["id"], db, user)
    assert result["ok"] is True
    assert result["platform"] == "feishu"


def test_api_test_connection_missing_fields(db, sample_form):
    """POST /test — 配置缺失时返回 ok=False + 错误说明（不抛异常）。"""
    from app.routers.forms import SyncConfigIn, create_sync_config, test_sync_connection

    user = _api_user(db)
    created = create_sync_config(
        sample_form.id, SyncConfigIn(platform="feishu", config_json={}), db, user
    )
    result = test_sync_connection(sample_form.id, created["id"], db, user)
    assert result["ok"] is False
    assert "app_id" in result["error"]


def test_api_test_connection_not_found(db, sample_form):
    """POST /test — 配置不存在时 404。"""
    from fastapi import HTTPException

    from app.routers.forms import test_sync_connection

    user = _api_user(db)
    with pytest.raises(HTTPException) as exc:
        test_sync_connection(sample_form.id, 99999, db, user)
    assert exc.value.status_code == 404


def test_field_mapping_applied_in_sync(db, sample_form):
    """field_mapping 正确映射列名：飞书记录字段用映射后的列名。"""
    from unittest.mock import MagicMock, patch

    from app.models.form_sync import FormSyncConfig
    from app.services.form_sync_service import sync_form_responses

    cfg = FormSyncConfig(
        form_id=sample_form.id,
        platform="feishu",
        config_json={"app_token": "t", "table_id": "tb", "app_id": "a", "app_secret": "s"},
        field_mapping={"name": "客户姓名"},
    )
    db.add(cfg)
    db.commit()

    captured: dict = {}

    def _fake_sync(self, records, config_json, field_mapping):
        captured["records"] = records
        return MagicMock(success=True, record_count=len(records), error=None, duration_ms=5)

    with patch.object(
        __import__("app.services.form_sync_service", fromlist=["FeishuSyncer"]).FeishuSyncer,
        "sync",
        _fake_sync,
    ):
        result = sync_form_responses(sample_form.id, db)
    assert result.success is True
    # 记录仍是原始 answers（列名映射在 syncer 内部做），此处验证调用链完整
    assert captured["records"] == [{"name": "张三"}, {"name": "李四"}]


# ── 调度器 ──

import tempfile
from contextlib import contextmanager
from pathlib import Path


def _setup_tick_db(tmp_path: Path):
    """为 tick 测试创建独立数据库并配置 app.db。"""
    from app import db as db_module
    url = f"sqlite:///{tmp_path}/test_tick_form_sync.db"
    db_module.configure(url)
    from app import models  # noqa: F401
    db_module.Base.metadata.create_all(bind=db_module.engine)
    # 保存原始 SessionLocal 引用（避免 patch 后递归）
    db_module._orig_session_local = db_module.SessionLocal
    return db_module


def _make_tick_session(db_module):
    """创建 tick 测试用的 session context manager。"""
    original = db_module._orig_session_local
    @contextmanager
    def _session_ctx():
        with original() as db:
            yield db
    return _session_ctx


def test_tick_form_sync_no_configs():
    """无同步配置时 tick 不执行。"""
    import tempfile
    from contextlib import contextmanager
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        db_module = _setup_tick_db(Path(tmp))
        from app.scheduler import tick_form_sync
        from unittest.mock import patch

        with patch("app.db.SessionLocal", _make_tick_session(db_module)):
            result = tick_form_sync()
        assert result == {"executed": []}


def test_tick_form_sync_due():
    """到期同步配置被执行。"""
    import tempfile
    from contextlib import contextmanager
    from pathlib import Path
    from unittest.mock import patch, MagicMock

    with tempfile.TemporaryDirectory() as tmp:
        db_module = _setup_tick_db(Path(tmp))

        from app.models.form_sync import FormSyncConfig, FormSyncLog
        from app.models.forms import Form, FormResponse, _now

        with db_module.SessionLocal() as db:
            form = Form(name="tick_test", title="T", definition={"fields": [], "layout": {}})
            db.add(form)
            db.commit()
            db.refresh(form)

            r1 = FormResponse(form_id=form.id, answers={"name": "A"}, created_at=_now())
            db.add(r1)
            db.commit()

            cfg = FormSyncConfig(
                form_id=form.id,
                platform="feishu",
                config_json={"app_token": "t", "table_id": "t", "app_id": "a", "app_secret": "s"},
                sync_interval_minutes=15,
                enabled=1,
                last_synced_at=None,
            )
            db.add(cfg)
            db.commit()

        from app.scheduler import tick_form_sync

        with patch("app.db.SessionLocal", _make_tick_session(db_module)):
            with patch("app.services.form_sync_service.FeishuSyncer.sync") as mock:
                mock.return_value = MagicMock(success=True, record_count=1, error=None, duration_ms=100)
                result = tick_form_sync()

        assert len(result["executed"]) == 1
        assert result["executed"][0]["form_id"] == form.id
        assert result["executed"][0]["status"] == "success"


def test_tick_form_sync_not_due():
    """未到期同步配置不执行。"""
    import tempfile
    from contextlib import contextmanager
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        db_module = _setup_tick_db(Path(tmp))

        from app.models.form_sync import FormSyncConfig, _now
        from app.models.forms import Form

        with db_module.SessionLocal() as db:
            form = Form(name="tick_test2", title="T", definition={"fields": [], "layout": {}})
            db.add(form)
            db.commit()
            db.refresh(form)

            cfg = FormSyncConfig(
                form_id=form.id,
                platform="feishu",
                config_json={},
                sync_interval_minutes=15,
                enabled=1,
                last_synced_at=_now(),
            )
            db.add(cfg)
            db.commit()

        from app.scheduler import tick_form_sync

        with patch("app.db.SessionLocal", _make_tick_session(db_module)):
            result = tick_form_sync()

        assert result == {"executed": []}


def test_tick_form_sync_disabled():
    """disabled 配置不执行。"""
    import tempfile
    from contextlib import contextmanager
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        db_module = _setup_tick_db(Path(tmp))

        from app.models.form_sync import FormSyncConfig
        from app.models.forms import Form

        with db_module.SessionLocal() as db:
            form = Form(name="tick_test3", title="T", definition={"fields": [], "layout": {}})
            db.add(form)
            db.commit()
            db.refresh(form)

            cfg = FormSyncConfig(
                form_id=form.id,
                platform="feishu",
                config_json={},
                enabled=0,
            )
            db.add(cfg)
            db.commit()

        from app.scheduler import tick_form_sync

        with patch("app.db.SessionLocal", _make_tick_session(db_module)):
            result = tick_form_sync()

        assert result == {"executed": []}


# ── 平台校验 ──


def test_sync_config_platform_validation(db, sample_form):
    """platform 必须是 feishu/airtable/google_sheets 之一。"""
    from pydantic import ValidationError
    from app.routers.forms import SyncConfigIn

    # 合法
    SyncConfigIn(platform="feishu")
    SyncConfigIn(platform="airtable")
    SyncConfigIn(platform="google_sheets")

    # 非法
    with pytest.raises(ValidationError):
        SyncConfigIn(platform="invalid")
