"""表单回收站服务（Run65-P11-4）。

软删除的表单在 purge_at（deleted_at + 30 天）到期后彻底删除。
purge_due_trash 供两处调用：
  - main.py startup 钩子（进程启动时清一次积压）
  - POST /api/forms/trash/purge（手动触发）
彻底删除走 ORM 级联（db.delete(form)），回复/分享/文件等子记录一并清除。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models.forms import Form

logger = logging.getLogger("datasail.trash")


def purge_due_trash(db: Session, *, now=None) -> int:
    """彻底删除 purge_at <= now 的软删除表单，返回清除数量。

    只碰已到期（purge_at 非空且 <= now）的行；未到期/未软删的表单不动。
    """
    from ..models.forms import _now

    now = now or _now()
    # SQLite 存 naive datetime；统一剥离 tzinfo 避免比较 TypeError
    now_naive = now.replace(tzinfo=None) if now.tzinfo else now
    due = (
        db.query(Form)
        .filter(Form.deleted_at.isnot(None), Form.purge_at.isnot(None))
        .filter(Form.purge_at <= now_naive)
        .all()
    )
    for form in due:
        logger.info(
            "Purging trashed form %d (name=%s, deleted_at=%s, purge_at=%s)",
            form.id, form.name, form.deleted_at, form.purge_at,
        )
        db.delete(form)  # ORM 级联：shares/responses/files 等子记录一并删除
    if due:
        db.commit()
    return len(due)


def run_trash_purge() -> int:
    """创建独立数据库会话执行清理（供启动钩子/后台调用，复用 retention_service 调度风格）。"""
    db = SessionLocal()
    try:
        return purge_due_trash(db)
    except Exception:
        logger.exception("Trash purge failed")
        db.rollback()
        raise
    finally:
        db.close()
