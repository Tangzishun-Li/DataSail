"""用户管理（仅管理员）：创建用户 / 重置密码 / 改角色 / 禁用启用。审计不落密码。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import User
from ..schemas import UserCreate, UserOut, UserPatch
from ..security import hash_password
from .deps import require_admin

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _=Depends(require_admin)):
    return db.query(User).order_by(User.id).all()


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="用户名不能为空")
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(
        username=username,
        password_hash=hash_password(body.password),
        is_admin=body.is_admin,
    )
    db.add(user)
    db.flush()
    # 密码值不落审计：只记用户名与角色
    write_audit(
        db, admin, "create", "user", user.id,
        {"username": username, "is_admin": body.is_admin}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(user)
    return user


@router.patch("/{user_id}", response_model=UserOut)
def patch_user(
    user_id: int,
    body: UserPatch,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """重置密码 / 改角色 / 禁用启用。不可对自己降权或禁用（防止锁死系统）。"""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == admin.id and (body.is_admin is False or body.is_active is False):
        raise HTTPException(status_code=400, detail="不能对自己降权或禁用")
    changed: list[str] = []
    if body.password is not None:
        user.password_hash = hash_password(body.password)
        # O4：管理员重置密码【不】清强制改密标志——重置后的密码由管理员选定并传达，
        # 被重置者下次登录仍需自行改密，避免「管理员知晓的密码」长期有效。
        changed.append("password")
    if body.is_admin is not None:
        user.is_admin = body.is_admin
        changed.append("is_admin")
    if body.is_active is not None:
        user.is_active = body.is_active
        changed.append("is_active")
    # 密码只记「是否被重置」，值不落库
    write_audit(
        db, admin, "update", "user", user.id,
        {"username": user.username, "changed": changed}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(user)
    return user
