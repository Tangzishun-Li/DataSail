"""认证：JWT 登录 + 当前用户信息。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import FirstRunOut, LoginRequest, TokenResponse, UserOut
from ..security import create_access_token, verify_password
from .deps import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])

logger = logging.getLogger(__name__)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        # W11 与 W9 审计呼应：只记用户名与失败原因，绝不记录密码原文
        logger.warning("login failed user=%s reason=bad_credentials", body.username)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if not user.is_active:
        logger.warning("login failed user=%s reason=disabled", body.username)
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")
    logger.info("login success user=%s", body.username)
    return TokenResponse(
        access_token=create_access_token(user.id, user.username, user.is_admin)
    )


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    """当前登录用户信息（前端登录态展示：用户名 / 角色）。"""
    return user


@router.get("/first-run", response_model=FirstRunOut)
def first_run(response: Response, db: Session = Depends(get_db)):
    """首次启动判断：系统尚无任何用户时返回 first_run=true。

    登录页据此仅在首次部署时展示默认账号提示（输入框不预填、正常状态下不泄露凭据）。
    """
    # no-store：该状态必须实时（用户表变化后提示应立即消失），不可被浏览器缓存
    response.headers["Cache-Control"] = "no-store"
    return FirstRunOut(first_run=db.query(User).count() == 0)
