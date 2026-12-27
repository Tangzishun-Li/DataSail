"""日志落盘 + 轮转：console（保持 uvicorn 现状）+ RotatingFileHandler 到 logs/app.log。

运维基本盘：业务日志不再只走控制台——Docker/NAS 部署下进程重启日志即丢，
排障只能靠猜。落盘路径相对 backend/（默认 BASE_DIR/logs/app.log），启动时自动 mkdir。

轮转：单文件默认 5MB，保留 3 个备份（app.log.1/2/3），长期运行不会撑爆磁盘。

环境变量（全部可覆盖，测试用小体积快速触发轮转）：
- DATASAIL_LOG_DIR           日志目录，默认 backend/logs
- DATASAIL_LOG_MAX_BYTES     单文件上限（字节），默认 5 * 1024 * 1024
- DATASAIL_LOG_BACKUP_COUNT  备份数，默认 3
- DATASAIL_LOG_LEVEL         根日志级别，默认 INFO
"""
from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path

from .config import DATA_DIR

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 5MB
_DEFAULT_BACKUP_COUNT = 3

# 本模块挂到 root logger 的 handler 引用：重复 setup 先摘旧再挂新（幂等，
# 支持测试用不同参数重配 / uvicorn --reload 子进程重复导入）。
_OUR_HANDLERS: list[logging.Handler] = []


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def setup_logging() -> Path:
    """配置根 logger（console + 轮转文件双写），返回日志文件路径。可重复调用。"""
    log_dir = Path(os.environ.get("DATASAIL_LOG_DIR", "") or (DATA_DIR / "logs"))
    max_bytes = _env_int("DATASAIL_LOG_MAX_BYTES", _DEFAULT_MAX_BYTES)
    backup_count = _env_int("DATASAIL_LOG_BACKUP_COUNT", _DEFAULT_BACKUP_COUNT)

    level = logging.getLevelName(os.environ.get("DATASAIL_LOG_LEVEL", "INFO").upper())
    if not isinstance(level, int):
        level = logging.INFO

    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"

    root = logging.getLogger()
    for handler in _OUR_HANDLERS:
        root.removeHandler(handler)
    _OUR_HANDLERS.clear()

    fmt = logging.Formatter(_LOG_FORMAT, _DATE_FORMAT)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.setLevel(level)
    root.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    file_handler.setLevel(level)
    root.addHandler(file_handler)

    root.setLevel(level)
    _OUR_HANDLERS.extend([console, file_handler])
    return log_file
