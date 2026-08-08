"""数据源管理：CRUD + 测试连接。密码 Fernet 加密存储。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..datasource import list_table_structure, test_connection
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
    db.commit()
    db.refresh(ds)
    return ds


@router.delete("/{ds_id}", status_code=204)
def delete_datasource(
    ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    db.delete(ds)
    db.commit()


@router.post("/{ds_id}/test")
def test_ds(ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    ok, msg = test_connection(ds)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}


@router.get("/{ds_id}/tables")
def list_tables(ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """列出数据源的表结构（表 → 字段/类型/主键/可空/行数），供 SQL 编辑器「表结构」侧栏使用。"""
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    try:
        tables = list_table_structure(ds)
    except Exception as exc:  # noqa: BLE001 —— 连接失败等统一转 400
        raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
    return {"tables": tables}
