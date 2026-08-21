"""表单数据保留策略服务（Run65-P6-2）。

每个表单的 settings JSON 中可配置 retention_days（数据保留天数）：
  - 0 = 永久保留（默认）
  - N > 0 = N 天后自动清理过期回复（软删除，status 设为 'expired'）

后台定时任务每日运行一次，遍历所有 retention_days > 0 的表单，
将超过保留期限的回复标记为 expired。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models.forms import Form, FormResponse

logger = logging.getLogger("datasail.retention")


def cleanup_expired_responses(db: Session) -> int:
    """清理所有设置了 retention_days > 0 的表单中的过期回复。

    返回被标记为 expired 的回复数量。
    """
    now = datetime.now(timezone.utc)
    total_expired = 0

    # 查询所有表单（settings 中可能包含 retention_days）
    forms = db.query(Form).all()

    for form in forms:
        settings = form.settings if isinstance(form.settings, dict) else {}
        retention_days = settings.get("retention_days", 0)

        # retention_days == 0 或未设置 → 永久保留，跳过
        if not retention_days or retention_days <= 0:
            continue

        # 计算过期时间点
        cutoff = now - timedelta(days=retention_days)

        # 查找该表单中 created_at 早于 cutoff 且 status 不是 expired 的回复
        expired_responses = (
            db.query(FormResponse)
            .filter(
                FormResponse.form_id == form.id,
                FormResponse.created_at < cutoff,
                FormResponse.status != "expired",
            )
            .all()
        )

        for resp in expired_responses:
            resp.status = "expired"
            total_expired += 1

        if expired_responses:
            logger.info(
                "Form %d (retention_days=%d): marked %d responses as expired",
                form.id,
                retention_days,
                len(expired_responses),
            )

    if total_expired > 0:
        db.commit()
        logger.info("Total responses marked expired: %d", total_expired)

    return total_expired


def run_retention_cleanup() -> int:
    """创建独立数据库会话执行清理（供后台任务调用）。"""
    db = SessionLocal()
    try:
        count = cleanup_expired_responses(db)
        return count
    except Exception:
        logger.exception("Retention cleanup failed")
        db.rollback()
        raise
    finally:
        db.close()


async def retention_cleanup_loop(interval_hours: int = 24) -> None:
    """后台定时清理循环：每 interval_hours 小时运行一次。

    启动时立即执行一次，然后按间隔重复。
    """
    logger.info(
        "Retention cleanup loop started (interval=%dh)", interval_hours
    )

    while True:
        try:
            count = run_retention_cleanup()
            if count > 0:
                logger.info("Retention cleanup completed: %d responses expired", count)
            else:
                logger.debug("Retention cleanup completed: no responses expired")
        except Exception:
            logger.exception("Retention cleanup iteration failed")

        await asyncio.sleep(interval_hours * 3600)
