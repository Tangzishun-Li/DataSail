"""FastAPI 入口。"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .db import init_db
from .logging_config import setup_logging
from .routers import (
    apikeys,
    auth,
    datasources,
    files,
    flows,
    open as open_router,
    runs,
    schedules,
    shares,
    stats,
    testcases,
    users,
    webhooks,
)

setup_logging()  # W11：console + 轮转文件双写（logs/app.log），进程启动即生效

app = FastAPI(
    title="DataSail 数帆",
    description="面向数据库处理的低代码平台：连接数据源 → 可视化编排 → 发布为开放 API",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(datasources.router)
app.include_router(files.router)
app.include_router(flows.router)
app.include_router(apikeys.router)
app.include_router(open_router.router)
app.include_router(shares.router)
app.include_router(runs.router)
app.include_router(schedules.router)
app.include_router(stats.router)
app.include_router(testcases.router)
app.include_router(webhooks.router)


@app.on_event("startup")
def _startup():
    init_db()


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "DataSail"}
