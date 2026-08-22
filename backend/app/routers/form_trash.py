"""表单回收站 API（Run65-P11-4）。

删除的表单进回收站（Form.deleted_at 非空），30 天后由启动钩子/手动 purge
彻底删除。四个端点：
  GET    /api/forms/trash                      — 列表（含剩余天数）
  POST   /api/forms/trash/{form_id}/restore    — 恢复（重名自动加「(恢复)」后缀）
  DELETE /api/forms/trash/{form_id}            — 彻底删除（ORM 级联）
  POST   /api/forms/trash/purge                — 手动清理到期表单

注意路由顺序：/purge 是静态段，FastAPI 按注册顺序匹配，必须先于
/{form_id} 注册（本文件内 purge 定义在前）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..models.forms import Form, FormResponse, _now
from ..services.audit_service import log_action as log_form_audit
from ..services.trash_service import purge_due_trash
from .deps import can_access, get_current_user

router = APIRouter(prefix="/api/forms/trash", tags=["form-trash"])

RESTORE_SUFFIX = "(恢复)"


def _get_trashed_or_404(db: Session, form_id: int, user: User) -> Form:
    """取回收站中的表单并校验归属；不存在/无权/未软删统一 404。"""
    form = db.get(Form, form_id)
    if (
        not form
        or form.deleted_at is None
        or not can_access(user, form)
    ):
        raise HTTPException(status_code=404, detail="资源不存在")
    return form


def _resolve_restore_name(db: Session, form: Form) -> tuple[str, bool]:
    """恢复时的名称解析：与现存表单（含回收站）撞名则追加「(恢复)」后缀。

    注意：forms.name 有数据库层 UNIQUE 约束，正常 API 流程下撞名不可能发生
    （软删表单仍占名，新建/改名均被 409 拦截）；此分支是防御性兜底——
    万一未来约束放宽或数据被手工修改，恢复也永远成功。返回 (最终名称, 是否改名)。
    """
    def _taken(name: str) -> bool:
        return (
            db.query(Form.id)
            .filter(Form.name == name, Form.id != form.id)
            .first()
            is not None
        )

    if not _taken(form.name):
        return form.name, False
    base = f"{form.name}{RESTORE_SUFFIX}"
    candidate = base
    i = 2
    while _taken(candidate):
        candidate = f"{base}_{i}"
        i += 1
    return candidate, True


def _trash_item(f: Form, db: Session) -> dict:
    """回收站列表项：id/名称/删除时间/清除时间/回复数/剩余天数。"""
    resp_count = (
        db.query(FormResponse.id)
        .filter(FormResponse.form_id == f.id)
        .count()
    )
    days_left = 0
    if f.purge_at is not None:
        # SQLite 存 naive datetime；_now() 是 UTC aware → 统一剥离 tzinfo 避免减法 TypeError
        purge = f.purge_at.replace(tzinfo=None) if f.purge_at.tzinfo else f.purge_at
        now = _now().replace(tzinfo=None)
        delta = purge - now
        days_left = max(0, int(delta.total_seconds() // 86400))
    return {
        "id": f.id,
        "name": f.name,
        "title": f.title,
        "status": f.status,
        "deleted_at": f.deleted_at.isoformat() if f.deleted_at else None,
        "purge_at": f.purge_at.isoformat() if f.purge_at else None,
        "response_count": resp_count or 0,
        "days_left": days_left,
    }


@router.post("/purge")
def purge_trash(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/trash/purge — 手动清理 purge_at 到期的表单。"""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    purged = purge_due_trash(db)
    return {"purged": purged}


@router.get("")
def list_trash(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """GET /api/forms/trash — 回收站列表（owner 本人；管理员可见全部）。"""
    query = db.query(Form).filter(Form.deleted_at.isnot(None))
    if not user.is_admin:
        query = query.filter(Form.owner_id == user.id)
    items = query.order_by(Form.deleted_at.desc()).all()
    return {"total": len(items), "items": [_trash_item(f, db) for f in items]}


@router.post("/{form_id}/restore")
def restore_trash(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """POST /api/forms/trash/{id}/restore — 恢复表单（永远成功）。

    name 与现存表单冲突时自动加「(恢复)」后缀（仍冲突则 _2/_3 递增），
    不报 409。status 恢复为 closed。
    """
    form = _get_trashed_or_404(db, form_id, user)
    new_name, renamed = _resolve_restore_name(db, form)
    form.name = new_name

    form.deleted_at = None
    form.purge_at = None
    form.status = "closed"
    log_form_audit(
        db, form_id=form.id, user_id=user.id, action="restored",
        detail={"name": form.name, "name_renamed": renamed}, ip_address="",
    )
    db.commit()
    db.refresh(form)
    return {"id": form.id, "name_renamed": renamed, "name": form.name}


@router.delete("/{form_id}", status_code=204)
def delete_permanently(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """DELETE /api/forms/trash/{id} — 彻底删除（ORM 级联清除全部子记录）。"""
    form = _get_trashed_or_404(db, form_id, user)
    detail = {"name": form.name, "response_count": (
        db.query(FormResponse.id).filter(FormResponse.form_id == form.id).count()
    )}
    log_form_audit(
        db, form_id=form.id, user_id=user.id, action="purged",
        detail=detail, ip_address="",
    )
    db.delete(form)  # ORM 级联：shares/responses/files/api_keys 等一并删除
    db.commit()
    return Response(status_code=204)
