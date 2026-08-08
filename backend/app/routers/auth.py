"""认证：JWT 登录 + 当前用户信息 + 登出（审计留痕）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import User
from ..schemas import LoginRequest, TokenResponse, UserOut
from ..security import create_access_token, verify_password
from .deps import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    user = db.query(User).filter(User.username == body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        # 登录失败同样留痕（密码值不落库，只记用户名与原因）
        write_audit(
            db, user, "login_failed", "auth",
            detail={"username": body.username, "reason": "bad_credentials"}, ip=ip,
        )
        db.commit()
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if not user.is_active:
        write_audit(
            db, user, "login_failed", "auth",
            detail={"username": body.username, "reason": "disabled"}, ip=ip,
        )
        db.commit()
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")
    write_audit(db, user, "login", "auth", detail={"username": user.username}, ip=ip)
    db.commit()
    return TokenResponse(
        access_token=create_access_token(user.id, user.username, user.is_admin)
    )


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """登出留痕：前端先调本接口再清本地 token（尽力而为，失败不影响退出）。"""
    write_audit(db, user, "logout", "auth", detail={"username": user.username}, ip=client_ip(request))
    db.commit()


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    """当前登录用户信息（前端登录态展示：用户名 / 角色）。"""
    return user
