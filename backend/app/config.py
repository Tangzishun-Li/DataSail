"""应用配置：环境变量驱动，默认值便于本地/测试直接跑。"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
# The portable launcher keeps the database, keys and uploads together on disk.
DATA_DIR = Path(os.getenv("DATASAIL_DATA_DIR") or BASE_DIR)
DATA_DIR.mkdir(parents=True, exist_ok=True)

# 应用元信息（版本号唯一来源：前端 /api/meta、main.py FastAPI version 均从这里读）
APP_NAME = "DataSail"
APP_VERSION = "1.5.0"


class Settings(BaseSettings):
    app_name: str = "DataSail"
    # 运行环境标识（development / production / test），经 /api/meta 暴露给前端
    environment: str = "development"
    # 更新检查源：指向自托管静态目录里的 JSON（{latest_version, notes?}），
    # 留空时 /api/meta/updates 返回 501「未配置更新源」。
    # 发布流程见 docs/update.md。
    update_url: str = ""
    # 元数据库：默认 SQLite（本地/测试），生产用 PostgreSQL
    database_url: str = f"sqlite:///{DATA_DIR}/datasail.db"
    # Fernet 密钥（加密数据源密码）。留空则自动生成并持久化到 .secret_key
    secret_key: str = ""
    # JWT
    jwt_secret: str = "dev-secret-change-me-in-production-please"
    jwt_expire_minutes: int = 60 * 24
    # CORS：逗号分隔的允许来源；留空 = "*"（开发默认）。
    # 生产环境务必设置（如 https://app.example.com），且只有显式来源列表时
    # 才允许携带凭据（cors_allow_credentials 自动推导，见 main.py）
    cors_origins: str = ""
    # Redis（Celery broker + 限流计数）。无 Redis 时限流降级内存
    redis_url: str = "redis://localhost:6379/0"
    # 默认管理员（首次启动自动创建）
    admin_username: str = "admin"
    admin_password: str = "admin123"
    # E4 AI 辅助生成（OpenAI 兼容接口，可选）。未配置 AI_API_KEY 时 AI 入口 501/前端隐藏。
    # 环境变量名不带 DATASAIL_ 前缀（与任务约定一致）：AI_BASE_URL / AI_API_KEY / AI_MODEL
    ai_base_url: str = Field(default="https://api.openai.com/v1", validation_alias="AI_BASE_URL")
    ai_api_key: str = Field(default="", validation_alias="AI_API_KEY")
    ai_model: str = Field(default="gpt-4o-mini", validation_alias="AI_MODEL")
    # I5：开放端口流式输出/CSV 导出的行数上限（超限截断 + 提示）。0 = 不限
    max_stream_rows: int = Field(default=10_000, ge=0)
    # L4：Webhook 触发限流（per-token，60 次/分钟，与 API Key 默认一致）。
    # key=`webhook:{token_hash}`，超限 429 + Retry-After；0 = 不限流
    webhook_rate_per_minute: int = Field(default=60, ge=0)

    # U1：审计日志保留天数（audit_logs 只增不减 → scheduler 每日 tick 删除
    # retention 天数前的记录，见 scheduler.audit_cleanup）。0 = 不清理
    audit_retention_days: int = Field(default=90, ge=0)

    # T2 Webhook 投递日志保留窗口（天）：调度器每日自动清理早于该窗口的
    # webhook_deliveries 记录（投递日志只增不减的兜底）。0 = 关闭自动清理。
    # 环境变量 DATASAIL_WEBHOOK_DELIVERY_RETENTION_DAYS
    webhook_delivery_retention_days: int = Field(default=30, ge=0)

    # Run48-B：数据源测试日志保留窗口（天）：调度器每日自动清理早于该窗口的
    # datasource_test_log 记录（测试连接历史只增不删的兜底；Run42-D 起每次测试
    # 成功/失败都落行，活跃数据源长期运行库无界膨胀）。0 = 关闭自动清理。
    # 环境变量 DATASAIL_DATASOURCE_TEST_LOG_RETENTION_DAYS 可覆盖部署默认
    datasource_test_log_retention_days: int = Field(default=90, ge=0)

    # Q2 数据保留窗口（天）：调度器每日自动清理早于该窗口的运行历史与过期分享。
    # 0 = 关闭自动清理（仅保留手动 cleanup 接口）。环境变量 DATASAIL_DATA_RETENTION_DAYS
    data_retention_days: int = Field(default=90, ge=0)

    # P3：公开触发端点（API Key / Webhook）请求体大小上限（DoS 防护：防止超大
    # 请求体拖垮进程）。0 = 不限。环境变量 DATASAIL_MAX_TRIGGER_BODY_BYTES 可调
    max_trigger_body_bytes: int = Field(default=1 * 1024 * 1024, ge=0)

    # Q1 告警推送：失败/预警事件的外部 Webhook 通道（部署期配置）。
    # - alert_webhook_url：通用 Webhook（POST 结构化 JSON）
    # - alert_wecom_webhook_url：企业微信群机器人（官方 {msgtype:text,text:{content}} 格式）
    # - alert_dingtalk_webhook_url：钉钉群机器人（官方 {msgtype:text,text:{content}} 格式）
    # - alert_feishu_webhook_url：飞书自定义机器人（官方 {msg_type:text,content:{text}} 格式，
    #   键名与企微/钉钉不同，见 open.feishu.cn「自定义机器人 → 发送文本消息」）
    # 任一配置即启用对应通道；全部留空 = 仅站内通知、无外部推送。
    # 管理端「设置 → 告警推送」可运行时覆盖（写入 app_settings，DB 值优先于此处 env），
    # 见 docs/build-docker.md「告警推送配置」。
    alert_webhook_url: str = ""
    alert_wecom_webhook_url: str = ""
    alert_dingtalk_webhook_url: str = ""
    alert_feishu_webhook_url: str = ""

    # Run27-A：多实例运行互斥（roadmap #12）。默认关 = 保持既有进程内互斥行为
    # （默认 uvicorn 单 worker + 调度线程场景）；开启后 acquire_flow_run/release
    # 走 DB 级认领（flow_run_locks 表，以本进程 instance_id 写 claimed_by/claimed_at），
    # uvicorn 多 worker / Docker 多副本 / backend 与 celery worker 跨进程互斥生效。
    # 环境变量 DATASAIL_MULTI_INSTANCE_LOCK
    multi_instance_lock: bool = False

    # DB 认领超时（秒）：claimed_at 超过该时长视为孤儿锁（进程崩溃残留），
    # 启动回收与认领强占均以此为阈值。环境变量 DATASAIL_MULTI_INSTANCE_LOCK_TIMEOUT_SECONDS
    multi_instance_lock_timeout_seconds: int = Field(default=600, ge=1)

    # orgspace X3：邀请二维码内容的前端基址（扫码后浏览器直达 {base}/#/invite/{token}）。
    # 留空 = 用请求自身的 Origin 推导（同源部署零配置）；反向代理/前后端分域部署时
    # 显式设置完整外部地址（如 https://ds.example.com）。环境变量 DATASAIL_PUBLIC_BASE_URL
    public_base_url: str = ""

    class Config:
        env_prefix = "DATASAIL_"
        env_file = ".env"


settings = Settings()

# Fernet 密钥持久化
_SECRET_FILE = DATA_DIR / ".secret_key"


def get_fernet_key() -> bytes:
    if settings.secret_key:
        return settings.secret_key.encode()
    if _SECRET_FILE.exists():
        return _SECRET_FILE.read_bytes().strip()
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    _SECRET_FILE.write_bytes(key)
    return key


def _is_production_like() -> bool:
    """生产环境判定：environment=production，或 database_url 指向 PostgreSQL。"""
    return settings.environment == "production" or settings.database_url.startswith("postgres")


def warn_if_secret_key_missing() -> None:
    """P0 告警：生产环境未显式配置 DATASAIL_SECRET_KEY 时打印一次醒目警告。

    未配置时密钥自动生成并落在容器可写层（/app/.secret_key），容器重建（升级镜像/
    force-recreate）即丢失，已保存的数据源密码将永久不可解密；且 backend 与 worker
    是两个独立容器，各自自动生成会得到两把不同的密钥，worker 解密 backend 加密的
    密码必然失败。本地/测试（development + SQLite）保持自动生成现状，不告警。
    """
    if settings.secret_key or not _is_production_like():
        return
    logger.warning(
        "未配置 DATASAIL_SECRET_KEY，容器重建后数据源密码将不可解密。"
        "请生成 Fernet 密钥并写入 .env（生成方法与 JWT_SECRET 的区别见 "
        "docs/build-docker.md「密钥持久化」小节）。"
    )


# 启动即告警一次（进程内不再重复）
warn_if_secret_key_missing()
