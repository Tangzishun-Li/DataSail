"""应用配置：环境变量驱动，默认值便于本地/测试直接跑。"""
from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    app_name: str = "DataSail"
    # 元数据库：默认 SQLite（本地/测试），生产用 PostgreSQL
    database_url: str = f"sqlite:///{BASE_DIR}/datasail.db"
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

    class Config:
        env_prefix = "DATASAIL_"
        env_file = ".env"


settings = Settings()

# Fernet 密钥持久化
_SECRET_FILE = BASE_DIR / ".secret_key"


def get_fernet_key() -> bytes:
    if settings.secret_key:
        return settings.secret_key.encode()
    if _SECRET_FILE.exists():
        return _SECRET_FILE.read_bytes().strip()
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    _SECRET_FILE.write_bytes(key)
    return key
