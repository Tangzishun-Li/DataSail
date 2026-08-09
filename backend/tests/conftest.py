"""pytest fixtures：SQLite 模拟外部数据库 + 引擎实例。"""
from __future__ import annotations

import os
import sqlite3
import tempfile

import pytest
from sqlalchemy import create_engine

# W11：测试期日志落盘重定向到临时目录（setup_logging 在 app.main 导入时执行），
# 避免测试运行污染仓库 backend/logs/。个别测试可再覆盖该环境变量并重配。
os.environ.setdefault("DATASAIL_LOG_DIR", tempfile.mkdtemp(prefix="datasail-test-logs-"))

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
