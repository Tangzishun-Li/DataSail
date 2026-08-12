"""认证：JWT 登录 + 当前用户信息 + 登出（审计留痕；W9→Run29-A 登录失败锁定；W11：日志留痕）。"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..audit import RESOURCE_AUTH, client_ip, write_audit
from ..db import get_db
from ..login_guard import check_locked, clear_username, record_failure
from ..models import User
from ..schemas import FirstRunOut, LoginRequest, TokenResponse, UserOut
from ..security import create_access_token, verify_password
from ..settings_store import get_login_fail_limit, get_login_lock_minutes
from .deps import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])

# 锁定期间统一文案：不区分账号/IP 维度，避免暴露限速策略细节；
# 分钟数按剩余秒数向上取整，与 body 中的 retry_after_seconds 呼应
_LOCKED_DETAIL_FMT = "尝试过于频繁，账号已锁定，请 {minutes} 分钟后再试"

logger = logging.getLogger(__name__)


def _locked_detail(retry_after_seconds: int) -> str:
    """锁定文案：剩余秒数 → 分钟（至少 1 分钟，避免「0 分钟后再试」）。"""
    return _LOCKED_DETAIL_FMT.format(minutes=max(1, math.ceil(retry_after_seconds / 60)))


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    # 锁定检查前置：锁定期内直接拒绝（423 + 剩余秒数），不执行查询/校验
    retry_after, unlocked = check_locked(db, body.username, ip)
    if unlocked:
        # 锁定期满自动解锁：解除动作留痕后继续正常校验
        write_audit(
            db, None, "login_unlocked", RESOURCE_AUTH,
            detail={"username": body.username, "reason": "expired"}, ip=ip,
        )
        db.flush()
    if retry_after > 0:
        write_audit(
            db, None, "login_failed", RESOURCE_AUTH,
            detail={"username": body.username, "reason": "locked"}, ip=ip,
        )
        db.commit()
        # 423 Locked + 剩余秒数（body 携带 retry_after_seconds，前端展示剩余时间）；
        # return Response 直接透传，绕过 response_model=TokenResponse 的 2xx 校验
        return JSONResponse(
            status_code=423,
            content={
                "detail": _locked_detail(retry_after),
                "retry_after_seconds": retry_after,
            },
        )
    user = db.query(User).filter(User.username == body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        locked_now = record_failure(db, body.username, ip)
        # W11 与 W9 审计呼应：只记用户名与失败原因，绝不记录密码原文
        logger.warning("login failed user=%s reason=bad_credentials", body.username)
        write_audit(
            db, user, "login_failed", RESOURCE_AUTH,
            detail={"username": body.username, "reason": "bad_credentials"}, ip=ip,
        )
        if locked_now:
            # 本次失败触发锁定：单独留痕（阈值/时长取当前生效配置，不落敏感值）
            write_audit(
                db, user, "login_locked", RESOURCE_AUTH,
                detail={
                    "username": body.username,
                    "limit": get_login_fail_limit(db),
                    "lock_minutes": get_login_lock_minutes(db),
                },
                ip=ip,
            )
        db.commit()
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if not user.is_active:
        record_failure(db, body.username, ip)
        logger.warning("login failed user=%s reason=disabled", body.username)
        write_audit(
            db, user, "login_failed", RESOURCE_AUTH,
            detail={"username": body.username, "reason": "disabled"}, ip=ip,
        )
        db.commit()
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")
    # 登录成功：清零账号维度计数与锁定（IP 维度保留），并留痕
    clear_username(db, body.username)
    logger.info("login success user=%s", body.username)
    # W2 用户零登录追踪：登录成功打点最近登录时间（仅 UPDATE 列，不动响应结构，
    # 与 O4 在飞卡的 must_change_password 标志互不重叠）
    # Run30-D 最后登录来源 IP：与时间同点写入（失败来源由 audit 记录，此处不留脏数据）
    user.last_login_at = datetime.now(timezone.utc)
    user.last_login_ip = ip
    write_audit(db, user, "login", RESOURCE_AUTH, detail={"username": user.username}, ip=ip)
    db.commit()
    return TokenResponse(
        access_token=create_access_token(
            user.id, user.username, user.is_admin, db=db,
            token_version=user.token_version,  # Run36-A：签发时版本，强制下线校验用
        ),
        must_change_password=user.must_change_password,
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


@router.get("/first-run", response_model=FirstRunOut)
def first_run(response: Response, db: Session = Depends(get_db)):
    """首次启动判断：系统尚无任何用户时返回 first_run=true。

    登录页据此仅在首次部署时展示默认账号提示（输入框不预填、正常状态下不泄露凭据）。
    """
    # no-store：该状态必须实时（用户表变化后提示应立即消失），不可被浏览器缓存
    response.headers["Cache-Control"] = "no-store"
    return FirstRunOut(first_run=db.query(User).count() == 0)
