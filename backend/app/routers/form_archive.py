"""回复数据归档管理路由（Run65 P5-6）。

3 个端点：
  POST   /api/forms/{id}/archive           — 执行归档（导出 JSON + 标记）
  GET    /api/forms/{id}/archives           — 列出所有归档文件
  DELETE /api/forms/{id}/archives/{filename} — 删除归档文件

参照 01-轨道文本.md 第四节 API 契约。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, User
from ..services.archive_service import (
    ARCHIVE_DIR,
    archive_and_cleanup,
    archive_responses,
    delete_archive,
    list_archives,
)
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-archive"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class ArchiveRequest(BaseModel):
    """归档请求体。"""
    date_before: str  # ISO 日期，如 "2026-01-01"
    cleanup: bool = False  # True = 归档后物理删除


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/{form_id}/archive")
def do_archive(
    form_id: int,
    body: ArchiveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/{id}/archive — 执行归档。

    body: { date_before: "2026-01-01", cleanup: false }
    返回: { archived_count, file_path, deleted_count? }
    """
    form = get_owned_or_404(db, Form, form_id, user)

    # 校验日期格式
    from datetime import datetime as _dt
    try:
        _dt.fromisoformat(body.date_before)
    except ValueError:
        raise HTTPException(422, "date_before 格式无效，需 ISO 8601 日期（如 2026-01-01）")

    if body.cleanup:
        result = archive_and_cleanup(db, form.id, body.date_before)
    else:
        result = archive_responses(db, form.id, body.date_before)

    return result


@router.get("/{form_id}/archives")
def get_archives(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/{id}/archives — 列出所有归档文件。"""
    form = get_owned_or_404(db, Form, form_id, user)
    archives = list_archives(form.id)
    return {"items": archives}


@router.delete("/{form_id}/archives/{filename}")
def remove_archive(
    form_id: int,
    filename: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/forms/{id}/archives/{filename} — 删除归档文件。"""
    form = get_owned_or_404(db, Form, form_id, user)
    if not delete_archive(form.id, filename):
        raise HTTPException(404, "归档文件不存在")
