"""FastAPI 入口。"""
from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import APP_VERSION, settings
from .db import init_db
from .logging_config import setup_logging
from .routers import (
    department,
    form_push,
    admin,
    ai,
    apikeys,
    audit,
    auth,
    backup,
    datasources,
    devices,
    events,
    files,
    flows,
    form_analytics,
    form_anomaly,
    form_clone,
    form_data_api,
    form_ai,
    form_archive,
    form_approval,
    form_openapi,
    form_public,
    form_qrcode,
    form_response_ai,
    form_templates,
    form_usage,
    form_webhook_receive,
    form_webhooks,
    forms,
    form_trash,
    me,
    meta,
    notifications,
    open as open_router,
    orgs,
    runs,
    schedules,
    settings as settings_router,
    shares,
    sso,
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
    expose_headers=["X-DataSail-Export-Meta", "X-DataSail-Export-Rows", "X-DataSail-Export-Truncated"],
)

app.include_router(auth.router)
app.include_router(me.router)
app.include_router(devices.router)  # orgspace P3-I：GET/DELETE /api/me/devices（会话的设备视角）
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
app.include_router(form_response_ai.router)  # P10-2：须在 forms.router 之前（同 prefix 路由先注册先匹配）
app.include_router(form_analytics.router)
app.include_router(form_anomaly.router)  # P10-4：异常回复检测（须在 forms.router 的 /{form_id} 通配之前）
app.include_router(form_data_api.form_apikeys_router)
app.include_router(form_data_api.form_open_data_router)
app.include_router(form_openapi.router)
app.include_router(form_webhooks.router)
# P10-1：AI 生成表单——必须先于 forms.router 注册，避免被 /api/forms/{form_id} 动态路由截胡
app.include_router(form_ai.router)
# P11-4：表单回收站——必须紧挨 forms.router 之前，否则 /api/forms/trash 被 /{form_id} 抢为 form_id="trash" 422
app.include_router(form_trash.router)
# P11-2：表单克隆——同 prefix 先注册先匹配，须在 forms.router 之前
app.include_router(form_clone.router)
# P11-3：表单使用统计——同 prefix 先注册先匹配，须在 forms.router 之前
app.include_router(form_usage.router)
app.include_router(forms.router)
app.include_router(form_archive.router)
app.include_router(form_qrcode.router)
app.include_router(form_templates.router)
app.include_router(form_webhook_receive.router)
app.include_router(form_approval.router)
app.include_router(department.router)
app.include_router(orgs.router)
app.include_router(orgs.invites_router)
app.include_router(sso.router)
app.include_router(form_push.router)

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
    _seed_system_templates()
    _start_retention_cleanup()
    _start_trash_purge()  # P11-4：进程启动时清理一次已过期的回收站表单


def _start_trash_purge():
    """P11-4：进程启动时清理一次已过期的回收站表单（purge_at <= now）。

    与 retention_service 同款调度风格——一次性清理，不长期驻留循环
    （到期表单靠 API purge 触发，启动钩子只清历史积压，保证当日立即可见）。"""
    from .services.trash_service import run_trash_purge

    try:
        purged = run_trash_purge()
        if purged > 0:
            logger.info("Trash purge on startup: %d forms permanently deleted", purged)
    except Exception:
        logger.exception("Trash purge on startup failed")


def _start_retention_cleanup():
    """启动后台数据保留清理任务（每日运行一次）。"""
    from .services.retention_service import retention_cleanup_loop

    loop = asyncio.get_event_loop()
    loop.create_task(retention_cleanup_loop(interval_hours=24))
    logger.info("Retention cleanup background task registered (24h interval)")


def _seed_system_templates():
    """Insert 6 system templates if form_templates table is empty of system rows."""
    from sqlalchemy import text
    from .db import SessionLocal
    from .models.forms import FormTemplate

    db = SessionLocal()
    try:
        count = db.query(FormTemplate).filter(FormTemplate.is_system == 1).count()
        if count > 0:
            return
        templates = _SYSTEM_TEMPLATES()
        db.add_all(templates)
        db.commit()
        logger.info("Seeded %d system form templates", len(templates))
    except Exception:
        db.rollback()
    finally:
        db.close()


def _SYSTEM_TEMPLATES() -> list:
    """6 预置表单模板（Run65 P4-1）。"""
    from .models.forms import FormTemplate, _now

    now = _now()

    def _tpl(name: str, desc: str, icon: str, fields: list[dict]) -> FormTemplate:
        return FormTemplate(
            name=name,
            description=desc,
            category="system",
            icon=icon,
            definition={"fields": fields, "layout": {}},
            is_system=1,
            created_at=now,
        )

    return [
        _tpl(
            "客户满意度调查",
            "收集客户对产品/服务的满意度评价",
            "⭐",
            [
                {"id": "f_name", "type": "text", "label": "姓名", "required": True},
                {"id": "f_email", "type": "email", "label": "邮箱"},
                {"id": "f_rating", "type": "rating", "label": "满意度", "config": {"max_rating": 5}},
                {"id": "f_feedback", "type": "textarea", "label": "产品评价", "placeholder": "请描述您的使用体验"},
                {"id": "f_suggestion", "type": "textarea", "label": "建议", "placeholder": "您的建议对我们很重要"},
            ],
        ),
        _tpl(
            "活动报名表",
            "线下/线上活动参与者报名登记",
            "📝",
            [
                {"id": "f_name", "type": "text", "label": "姓名", "required": True},
                {"id": "f_phone", "type": "phone", "label": "手机号", "config": {"format": "cn"}},
                {"id": "f_email", "type": "email", "label": "邮箱"},
                {"id": "f_company", "type": "text", "label": "公司"},
                {"id": "f_count", "type": "number", "label": "参与人数", "config": {"min": 1}},
                {"id": "f_note", "type": "textarea", "label": "备注"},
            ],
        ),
        _tpl(
            "客户反馈表",
            "收集客户反馈、投诉和建议",
            "💬",
            [
                {"id": "f_contact", "type": "text", "label": "联系方式", "required": True},
                {"id": "f_type", "type": "select", "label": "反馈类型", "config": {
                    "options": [
                        {"label": "产品问题", "value": "product"},
                        {"label": "服务建议", "value": "service"},
                        {"label": "投诉", "value": "complaint"},
                        {"label": "其他", "value": "other"},
                    ]
                }},
                {"id": "f_desc", "type": "textarea", "label": "问题描述", "required": True},
                {"id": "f_attachment", "type": "file", "label": "附件"},
            ],
        ),
        _tpl(
            "质量巡检表",
            "生产/服务现场质量巡检记录",
            "🔍",
            [
                {"id": "f_date", "type": "date", "label": "巡检日期", "required": True},
                {"id": "f_inspector", "type": "text", "label": "巡检员", "required": True},
                {"id": "f_area", "type": "text", "label": "巡检区域"},
                {"id": "f_result", "type": "select", "label": "检查项", "config": {
                    "options": [
                        {"label": "合格", "value": "pass"},
                        {"label": "不合格", "value": "fail"},
                        {"label": "待确认", "value": "pending"},
                    ]
                }},
                {"id": "f_issue", "type": "textarea", "label": "问题描述"},
                {"id": "f_sign", "type": "signature", "label": "签名"},
            ],
        ),
        _tpl(
            "物资领用登记",
            "办公物资/设备领用登记",
            "📦",
            [
                {"id": "f_user", "type": "text", "label": "领用人", "required": True},
                {"id": "f_dept", "type": "text", "label": "部门"},
                {"id": "f_item", "type": "text", "label": "物资名称", "required": True},
                {"id": "f_qty", "type": "number", "label": "数量", "required": True, "config": {"min": 1}},
                {"id": "f_spec", "type": "text", "label": "规格型号"},
                {"id": "f_date", "type": "date", "label": "领用日期"},
                {"id": "f_note", "type": "textarea", "label": "备注"},
            ],
        ),
        _tpl(
            "信息采集表",
            "人员基本信息采集",
            "📋",
            [
                {"id": "f_name", "type": "text", "label": "姓名", "required": True},
                {"id": "f_gender", "type": "radio", "label": "性别", "config": {
                    "options": [{"label": "男", "value": "male"}, {"label": "女", "value": "female"}]
                }},
                {"id": "f_idcard", "type": "id_card", "label": "身份证号"},
                {"id": "f_phone", "type": "phone", "label": "手机号", "config": {"format": "cn"}},
                {"id": "f_addr", "type": "address", "label": "地址"},
                {"id": "f_email", "type": "email", "label": "邮箱"},
            ],
        ),
    ]


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "DataSail"}
