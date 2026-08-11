"""应用级运行时设置（Run22-B）：DB 键值表存储，未设置时回落到 config/env 默认。

config.py 是 pydantic-settings env 只读（进程启动即定格），因此需要运行时
可改的配置必须走 DB 键值表（app_settings）。数据保留策略三项统一由本模块读写：

- runs_retention_days        flow_runs 保留天数，未设置默认 0（不清理，保持既有行为）
- notifications_retention_days  notifications 保留天数，未设置默认 0（不清理）
- audit_retention_days       audit_logs 保留天数，未设置回落到 config.audit_retention_days
                            （env DATASAIL_AUDIT_RETENTION_DAYS 可覆盖，默认 90）

0 = 不清理（与 scheduler 各 *_cleanup 语义一致）。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .config import settings
from .models import AppSetting

# 数据保留策略键（唯一来源：前端 /api/settings/retention 与 scheduler 清理共用）
RETENTION_KEYS: tuple[str, ...] = (
    "runs_retention_days",
    "notifications_retention_days",
    "audit_retention_days",
)

# runs/notifications 未设置时的默认（0 = 不清理，与引入本功能前的行为一致）
_DEFAULT_RETENTION_DAYS = 0


def _parse(value: str, fallback: int) -> int:
    """字符串 → int，非法值回落（DB 值只经 PUT 校验写入，防御脏数据）。"""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return fallback


def get_retention_days(db: Session, key: str) -> int:
    """单项保留天数：DB 覆盖 → 否则 audit 回落 config/env，runs/notifications 默认 0。"""
    row = db.get(AppSetting, key)
    if row is not None and row.value != "":
        return _parse(row.value, _DEFAULT_RETENTION_DAYS)
    if key == "audit_retention_days":
        return settings.audit_retention_days
    return _DEFAULT_RETENTION_DAYS


def get_retention_settings(db: Session) -> dict:
    """全量保留策略（GET /api/settings/retention 与前端展示）。"""
    return {key: get_retention_days(db, key) for key in RETENTION_KEYS}


def set_retention_settings(db: Session, values: dict) -> dict:
    """写入保留策略覆盖值（key 白名单过滤 + int 归一化），返回全量最新值。

    调用方负责事务提交与审计日志；只写入出现在 values 里的键（支持部分更新）。
    """
    for key, raw in values.items():
        if key not in RETENTION_KEYS:
            continue
        value = int(raw)  # 非法值由调用方 schema 校验拦截（ge=0）
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=str(value)))
        else:
            row.value = str(value)
    # autoflush=False 的 session 下，pending 写入需 flush 后同事务内才能读到
    db.flush()
    return get_retention_settings(db)
