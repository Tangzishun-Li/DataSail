"""数据源管理：CRUD + 测试连接 + 引用查询。密码 Fernet 加密存储。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..datasource import test_connection
from ..db import get_db
from ..models import DataSource, Flow, User
from ..schemas import DataSourceCreate, DataSourceOut
from ..security import encrypt_secret
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/datasources", tags=["datasources"])


def _dsl_references(dsl, ds_id: int) -> bool:
    """递归扫描 DSL（{nodes, edges} JSON）中任意层级的 datasource_id 字段是否等于 ds_id。

    兼容字符串/数字两种存法（导入文件可能把 id 写成字符串）。
    """
    if isinstance(dsl, dict):
        for k, v in dsl.items():
            if k == "datasource_id" and (v == ds_id or str(v) == str(ds_id)):
                return True
            if _dsl_references(v, ds_id):
                return True
    elif isinstance(dsl, list):
        return any(_dsl_references(item, ds_id) for item in dsl)
    return False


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


@router.get("/{ds_id}/refs")
def datasource_refs(
    ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """删除前引用查询：扫描可见流程的 DSL，返回引用该数据源的流程名列表。

    管理员扫描全部流程；普通用户仅自己创建的流程（与数据源可见范围一致）。
    已归档流程同样计入（归档不代表永久弃用，删除后恢复即失效）。
    """
    get_owned_or_404(db, DataSource, ds_id, user)
    q = db.query(Flow)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    refs = [
        {"id": flow.id, "name": flow.name}
        for flow in q.order_by(Flow.id).all()
        if _dsl_references(flow.dsl, ds_id)
    ]
    return {"total": len(refs), "flows": refs}


@router.delete("/{ds_id}", status_code=204)
def delete_datasource(
    ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    db.delete(ds)
    db.commit()


@router.post("/{ds_id}/test")
def test_datasource(ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    ok, msg = test_connection(ds)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}
