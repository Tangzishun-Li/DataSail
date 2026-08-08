"""数据源管理：CRUD + 测试连接。密码 Fernet 加密存储（审计日志不落密码）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..datasource import test_connection
from ..db import get_db
from ..models import DataSource, User
from ..schemas import DataSourceCreate, DataSourceOut
from ..security import encrypt_secret
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/datasources", tags=["datasources"])


@router.get("", response_model=list[DataSourceOut])
def list_datasources(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    q = db.query(DataSource)
    if not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    return q.order_by(DataSource.id).all()


@router.post("", response_model=DataSourceOut, status_code=201)
def create_datasource(
    body: DataSourceCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ds = DataSource(
        name=body.name,
        db_type=body.db_type,
        host=body.host,
        port=body.port,
        database=body.database,
        username=body.username,
        password_encrypted=encrypt_secret(body.password) if body.password else "",
        options=body.options,
        owner_id=user.id,
    )
    db.add(ds)
    db.flush()
    write_audit(
        db, user, "create", "datasource", ds.id,
        {"name": ds.name, "db_type": ds.db_type}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(ds)
    return ds


@router.delete("/{ds_id}", status_code=204)
def delete_datasource(
    ds_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    name = ds.name
    db.delete(ds)
    write_audit(db, user, "delete", "datasource", ds.id, {"name": name}, ip=client_ip(request))
    db.commit()


@router.post("/{ds_id}/test")
def test_ds(ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    ok, msg = test_connection(ds)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}
