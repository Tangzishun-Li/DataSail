"""P0 修复回归：Fernet 密钥持久化（t_39ad8b22）。

覆盖：
- 未显式配置 DATASAIL_SECRET_KEY 时仍自动生成可用密钥（本地/测试现状不破坏）；
- 显式配置时使用配置值，且不落盘 .secret_key 文件；
- 生产环境（environment=production / database_url=postgres）未配置密钥时启动告警一次，
  本地/测试（development + SQLite）不告警。

隔离约定：所有用例 monkeypatch _SECRET_FILE 指向 tmp_path，绝不触碰仓库
backend/.secret_key（自动生成用例若污染真实文件会改变后续测试的密钥取值）。
"""
from __future__ import annotations

import logging

from cryptography.fernet import Fernet


def test_auto_generates_usable_key_when_unconfigured(monkeypatch, tmp_path):
    """未显式配置 DATASAIL_SECRET_KEY：仍自动生成可用密钥并落盘隔离文件。"""
    from app import config

    secret_file = tmp_path / ".secret_key"
    monkeypatch.setattr(config, "_SECRET_FILE", secret_file)
    monkeypatch.setattr(config.settings, "secret_key", "")
    monkeypatch.delenv("DATASAIL_SECRET_KEY", raising=False)

    key = config.get_fernet_key()

    # 合法 Fernet 密钥，可加解密往返
    assert Fernet(key)
    assert Fernet(key).decrypt(Fernet(key).encrypt(b"p@ss:wo/rd")) == b"p@ss:wo/rd"
    # 自动生成路径：写入隔离文件，而不是仓库 backend/.secret_key
    assert secret_file.exists()
    assert secret_file.read_bytes().strip() == key


def test_explicit_key_wins_and_skips_file(monkeypatch, tmp_path):
    """显式配置 DATASAIL_SECRET_KEY：使用配置值，且不生成 .secret_key 文件。"""
    from app import config

    secret_file = tmp_path / ".secret_key"
    monkeypatch.setattr(config, "_SECRET_FILE", secret_file)
    explicit = Fernet.generate_key().decode()
    monkeypatch.setattr(config.settings, "secret_key", explicit)

    assert config.get_fernet_key() == explicit.encode()
    assert not secret_file.exists(), "显式配置时不应生成 .secret_key 文件"


def test_production_env_missing_key_logs_warning(caplog, monkeypatch):
    """environment=production 且未配置密钥：启动打印一次醒目警告。"""
    from app import config

    monkeypatch.setattr(config.settings, "secret_key", "")
    monkeypatch.setattr(config.settings, "environment", "production")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        config.warn_if_secret_key_missing()

    assert any("未配置 DATASAIL_SECRET_KEY" in r.message for r in caplog.records)
    assert any("容器重建后数据源密码将不可解密" in r.message for r in caplog.records)


def test_postgres_url_missing_key_logs_warning(caplog, monkeypatch):
    """database_url 指向 PostgreSQL（docker 生产形态）且未配置密钥：同样告警。"""
    from app import config

    monkeypatch.setattr(config.settings, "secret_key", "")
    monkeypatch.setattr(config.settings, "environment", "development")
    monkeypatch.setattr(
        config.settings, "database_url", "postgresql+psycopg://u:p@db:5432/datasail"
    )

    with caplog.at_level(logging.WARNING, logger="app.config"):
        config.warn_if_secret_key_missing()

    assert any("未配置 DATASAIL_SECRET_KEY" in r.message for r in caplog.records)


def test_dev_sqlite_missing_key_no_warning(caplog, monkeypatch):
    """本地/测试（development + SQLite）未配置密钥：不告警，保持自动生成现状。"""
    from app import config

    monkeypatch.setattr(config.settings, "secret_key", "")
    monkeypatch.setattr(config.settings, "environment", "development")
    monkeypatch.setattr(config.settings, "database_url", "sqlite:///./datasail.db")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        config.warn_if_secret_key_missing()

    assert not [r for r in caplog.records if "未配置 DATASAIL_SECRET_KEY" in r.message]


def test_production_with_explicit_key_no_warning(caplog, monkeypatch):
    """生产环境已配置密钥：不告警。"""
    from app import config

    monkeypatch.setattr(config.settings, "secret_key", Fernet.generate_key().decode())
    monkeypatch.setattr(config.settings, "environment", "production")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        config.warn_if_secret_key_missing()

    assert not [r for r in caplog.records if "未配置 DATASAIL_SECRET_KEY" in r.message]
