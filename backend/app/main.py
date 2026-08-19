"""FastAPI 入口。"""
from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import APP_VERSION, settings
from .db import init_db
from .logging_config import setup_logging
from .routers import (
    admin,
    ai,
    apikeys,
    audit,
    auth,
    backup,
    datasources,
    events,
    files,
    flows,
    form_public,
    forms,
    me,
    meta,
    notifications,
    open as open_router,
    runs,
    schedules,
    settings as settings_router,
    shares,
    stats,
    testcases,
    users,
    webhooks,
)

setup_logging()  # W11：console + 轮转文件双写（logs/app.log），进程启动即生效

logger = logging.getLogger("datasail")

app = FastAPI(
    title="DataSail 数帆",
    description="面向数据库处理的低代码平台：连接数据源 → 可视化编排 → 发布为开放 API",
    version=APP_VERSION,
)


def _cors_config() -> tuple[list[str], bool]:
    """CORS 白名单与是否允许凭据。

    规则：cors_origins 为空/仅 "*" → 放行所有来源，但不得携带凭据
    （浏览器规范禁止 * + credentials 组合）；显式来源列表 → 允许凭据。
    """
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if not origins or origins == ["*"]:
        return ["*"], False
    return origins, True


_cors_origins, _cors_credentials = _cors_config()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(me.router)
app.include_router(meta.router)
app.include_router(backup.router)
app.include_router(notifications.router)
app.include_router(users.router)
app.include_router(audit.router)
app.include_router(admin.router)
app.include_router(datasources.router)
app.include_router(events.router)
app.include_router(files.router)
app.include_router(flows.router)
app.include_router(ai.router)
app.include_router(apikeys.router)
app.include_router(apikeys.batch_router)
app.include_router(open_router.router)
app.include_router(shares.router)
app.include_router(shares.admin_router)
app.include_router(runs.router)
app.include_router(schedules.router)
app.include_router(settings_router.router)
app.include_router(stats.router)
app.include_router(testcases.router)
app.include_router(webhooks.router)
app.include_router(form_public.router)
app.include_router(forms.router)

# 默认凭据只在开发环境安全：用默认值启动时打醒目警告
if settings.jwt_secret == "dev-secret-change-me-in-production-please":
    logger.warning(
        "JWT 使用默认密钥（dev-secret-change-me-in-production-please），"
        "生产环境必须设置 DATASAIL_JWT_SECRET"
    )
if settings.admin_password == "admin123":
    logger.warning(
        "默认管理员使用默认密码 admin123，生产环境必须设置 DATASAIL_ADMIN_PASSWORD"
    )


@app.on_event("startup")
def _startup():
    init_db()


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "DataSail"}
