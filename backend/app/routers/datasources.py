"""数据源管理：CRUD + 测试连接。密码 Fernet 加密存储。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..datasource import test_connection
from ..db import get_db
from ..models import DataSource
from ..schemas import DataSourceCreate, DataSourceOut
from ..security import encrypt_secret
from .deps import get_current_user

router = APIRouter(prefix="/api/datasources", tags=["datasources"])


@router.get("", response_model=list[DataSourceOut])
def list_datasources(db: Session = Depends(get_db), _=Depends(get_current_user)):
    return db.query(DataSource).order_by(DataSource.id).all()


@router.post("", response_model=DataSourceOut, status_code=201)
def create_datasource(
    body: DataSourceCreate, db: Session = Depends(get_db), _=Depends(get_current_user)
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
    )
    db.add(ds)
    db.commit()
    db.refresh(ds)
    return ds


@router.delete("/{ds_id}", status_code=204)
def delete_datasource(ds_id: int, db: Session = Depends(get_db), _=Depends(get_current_user)):
    ds = db.get(DataSource, ds_id)
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    db.delete(ds)
    db.commit()


@router.post("/{ds_id}/test")
def test_ds(ds_id: int, db: Session = Depends(get_db), _=Depends(get_current_user)):
    ds = db.get(DataSource, ds_id)
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    ok, msg = test_connection(ds)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}
