"""部门 API（Run65 Phase 9-5）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..routers.deps import get_current_user
from ..services.department_service import (
    create_department, delete_department, get_department_by_id,
    get_department_stats, get_department_tree, sync_departments_from_sso,
    update_department,
)

router = APIRouter(prefix="/api/departments", tags=["departments"])


class DepartmentCreate(BaseModel):
    name: str
    parent_id: int | None = None
    sso_external_id: str | None = None


class DepartmentUpdate(BaseModel):
    name: str | None = None


class SyncRequest(BaseModel):
    department_paths: list[str]


@router.get("")
def list_departments(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    return get_department_tree(db)


@router.get("/{dept_id}")
def get_department(
    dept_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    dept = get_department_by_id(db, dept_id)
    if not dept:
        raise HTTPException(404, "部门不存在")
    return {
        "id": dept.id, "name": dept.name, "parent_id": dept.parent_id,
        "level": dept.level, "path": dept.path,
        "sso_external_id": dept.sso_external_id,
        "created_at": dept.created_at.isoformat() if dept.created_at else None,
    }


@router.post("", status_code=201)
def create_dept(
    body: DepartmentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    if body.parent_id:
        parent = get_department_by_id(db, body.parent_id)
        if not parent:
            raise HTTPException(404, "父部门不存在")
    dept = create_department(db, name=body.name, parent_id=body.parent_id,
                             sso_external_id=body.sso_external_id)
    return {"id": dept.id, "name": dept.name, "parent_id": dept.parent_id,
            "level": dept.level, "path": dept.path}


@router.put("/{dept_id}")
def update_dept(
    dept_id: int, body: DepartmentUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    dept = update_department(db, dept_id, name=body.name)
    if not dept:
        raise HTTPException(404, "部门不存在")
    return {"id": dept.id, "name": dept.name, "parent_id": dept.parent_id,
            "level": dept.level, "path": dept.path}


@router.delete("/{dept_id}")
def delete_dept(
    dept_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    if not user.is_admin:
        raise HTTPException(403, "仅管理员可删除部门")
    if not delete_department(db, dept_id):
        raise HTTPException(404, "部门不存在")
    return {"ok": True}


@router.post("/sync", status_code=200)
def sync_from_sso(
    body: SyncRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    if not user.is_admin:
        raise HTTPException(403, "仅管理员可触发同步")
    count = sync_departments_from_sso(db, body.department_paths)
    return {"synced": count, "total_paths": len(body.department_paths)}


@router.get("/{dept_id}/responses")
def department_responses(
    dept_id: int, form_id: int = Query(...),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    from ..models.forms import FormResponse
    dept = get_department_by_id(db, dept_id)
    if not dept:
        raise HTTPException(404, "部门不存在")
    query = db.query(FormResponse).filter(
        FormResponse.department_id == dept_id, FormResponse.form_id == form_id)
    total = query.count()
    items = query.order_by(FormResponse.created_at.desc()).offset(
        (page - 1) * page_size).limit(page_size).all()
    return {"total": total, "items": [
        {"id": r.id, "answers": r.answers, "status": r.status,
         "created_at": r.created_at.isoformat() if r.created_at else None}
        for r in items]}


@router.get("/{dept_id}/stats")
def department_stats(
    dept_id: int, form_id: int = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    from ..models.forms import FormResponse
    dept = get_department_by_id(db, dept_id)
    if not dept:
        raise HTTPException(404, "部门不存在")
    total = db.query(FormResponse).filter(
        FormResponse.department_id == dept_id, FormResponse.form_id == form_id).count()
    return {"department_id": dept.id, "department_name": dept.name,
            "total_responses": total}
