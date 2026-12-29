"""Serve the production Web build with an isolated local workspace for screen recording."""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import sys
import threading
import time
from contextlib import chdir, contextmanager
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def preview(directory: Path, password: str, *, environment: str = "demo"):
    """Only serve a new loopback instance. Never seed the developer's running API."""
    sys.path.insert(0, str(ROOT / "backend"))
    for key in list(os.environ):
        if key.startswith(("DATASAIL_", "AI_")) or key == "ENCRYPTION_KEY":
            del os.environ[key]
    os.environ.update(
        DATASAIL_ENVIRONMENT=environment,
        DATASAIL_DATABASE_URL=f"sqlite:///{directory.as_posix()}/demo.db",
        DATASAIL_LOG_DIR=str(directory / "logs"),
        DATASAIL_DATA_DIR=str(directory),
        DATASAIL_JWT_SECRET=secrets.token_urlsafe(32),
        DATASAIL_SECRET_KEY=Fernet.generate_key().decode(),
        DATASAIL_ADMIN_USERNAME="demo",
        DATASAIL_ADMIN_PASSWORD=password,
        DATASAIL_REDIS_URL="",
    )
    # Settings reads .env relative to the current directory.
    with chdir(directory), socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        from app import db
        from app.preview import app

        server = uvicorn.Server(uvicorn.Config(
            app, log_config=None, log_level="warning", access_log=False, timeout_graceful_shutdown=8,
        ))

        def serve():
            if sys.platform == "win32":
                # 仅演示用的 HTTP 线程。录屏切换页面会中止进度流，Windows 的
                # Proactor 在关闭这类套接字时可能再次调用 shutdown 并报 10054。
                with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                    runner.run(server.serve(sockets=[sock]))
            else:
                server.run(sockets=[sock])

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Preview server did not start")
                time.sleep(0.05)
            yield origin
        finally:
            server.should_exit = True
            thread.join(timeout=12)
            if thread.is_alive():
                raise RuntimeError("Preview server did not stop")
            # Release SQLite and log handles before removing the temp folder on Windows.
            db.engine.dispose()
            logging.shutdown()
