"""pytest fixtures：SQLite 模拟外部数据库 + 引擎实例。"""
from __future__ import annotations

import os
import sqlite3
import tempfile

import pytest
from sqlalchemy import create_engine

# 集成测试只使用临时目录和内存限流，避免读写正在开发的工作区及 Redis。
_test_data = tempfile.TemporaryDirectory(prefix="datasail-tests-", ignore_cleanup_errors=True)
os.environ["DATASAIL_DATA_DIR"] = _test_data.name
os.environ["DATASAIL_DATABASE_URL"] = f"sqlite:///{_test_data.name}/tests.db"
os.environ["DATASAIL_LOG_DIR"] = os.path.join(_test_data.name, "logs")
os.environ["DATASAIL_REDIS_URL"] = ""

from app.engine import Engine


@pytest.fixture()
def external_db(tmp_path):
    """创建一个小型 SQLite 外部库，模拟用户要连的业务库。"""
    db_path = tmp_path / "external.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            amount REAL,
            status TEXT,
            region TEXT
        );
        INSERT INTO orders (user_id, amount, status, region) VALUES
            (1, 199.0, 'PAID', 'east'),
            (1, 50.0, 'REFUNDED', 'east'),
            (2, 999.0, 'PAID', 'west'),
            (3, 120.5, 'PAID', 'north'),
            (3, 300.0, 'PAID', 'north');
        """
    )
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture()
def engine(external_db):
    """引擎绑定到一个 datasource_id -> sqlalchemy engine 的解析器。"""

    def provider(datasource_id: int):
        assert datasource_id == 1
        return create_engine(f"sqlite:///{external_db}")

    return Engine(provider)


@pytest.fixture(autouse=True)
def _clean_login_guard():
    """每个测试后清空登录失败限速状态（内存 + Redis 双路径），防测试间污染。

    登录限速计数是模块级全局：失败尝试会跨测试累积，导致后续测试被 429 误伤。
    """
    yield
    from app import login_guard

    login_guard.reset()


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    """每个测试后清空内存限流/节流计数（Run32-D：开放端口调用审计节流同款通道）。

    审计节流（write_audit_throttled）复用 ratelimit 内存滑动窗口：同一
    key+flow 每分钟 1 条的上限语义会跨测试累积（各测试独立临时库，key/flow
    id 都从 1 起），不清理则后跑的测试首条调用就会被节流吞掉。Redis 计数器
    带 TTL 自过期，无需处理。
    """
    yield
    from app import ratelimit

    ratelimit.reset_rate_limits()
