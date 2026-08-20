"""认证：JWT 登录 + 两步验证（Run41-A TOTP / Run42-B 一次性恢复码）+ 我的活跃会话 + 当前用户 + 登出。

安全设计（Run41-A）：
- 登录密码正确且用户已启用 2FA → 只发 5 分钟临时票据（purpose=2fa），
  不直接发正式 token；POST /api/auth/2fa/verify 用验证码换发正式 token；
- 临时票据不是正式凭证：get_current_user / resolve_open_caller 见
  purpose=2fa 一律 401（deps.py 双入口拦截）；
- 验证码校验带 ±1 窗口容差（±30s 时钟漂移），失败计入登录失败锁定
  （5 次触发账号锁定，防 6 位验证码暴力枚举）；
- 活跃会话：每个正式 token 对应 user_sessions 一行（JWT 带 sid claim），
  登出/自助下线删行即该设备立即失效；管理员强制下线（token_version+1）
  语义不变，顺带清空该用户全部会话行。

Run42-B 一次性恢复码（用户丢失验证器设备的自助兜底）：
- POST /2fa/backup-codes：已启用 2FA 时生成 8 个 xxxx-xxxx 明文码（仅本
  响应返回一次，库中只存 sha256 哈希；重新生成整体作废旧码）；GET 同路径
  只回数量与是否生成（哈希不可逆）；
- 2fa/verify 时 TOTP 未命中则尝试恢复码：命中 → 校验通过 + 该码即删
  （一次性）；未命中与验证码同语义计入登录失败锁定（防枚举）；
- 解绑 2FA 时恢复码一并作废（无 2FA 则恢复码失去意义）。
"""
from __future__ import annotations

import hashlib
import logging
import math
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..audit import RESOURCE_AUTH, client_ip, write_audit
from ..db import get_db
from ..login_guard import check_locked, clear_username, record_failure
from ..models import User, UserSession
from ..schemas import (
    BackupCodesOut,
    BackupCodesStatusOut,
    FirstRunOut,
    LoginRequest,
    TotpCodeRequest,
    TotpSetupOut,
    TwoFAVerifyRequest,
    UserOut,
    UserSessionOut,
)
from ..security import (
    create_2fa_setup_temp_token,
    create_2fa_temp_token,
    create_access_token,
    decode_token,
    verify_password,
)
from ..settings_store import (
    get_login_fail_limit,
    get_login_lock_minutes,
    get_password_min_length,
    get_password_require_complex,
    get_require_2fa,
)
from ..totp import (
    BACKUP_CODE_COUNT,
    generate_backup_codes,
    generate_totp_secret,
    hash_backup_code,
    otpauth_url,
    verify_totp,
)
from .deps import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])

# 锁定期间统一文案：不区分账号/IP 维度，避免暴露限速策略细节；
# 分钟数按剩余秒数向上取整，与 body 中的 retry_after_seconds 呼应
_LOCKED_DETAIL_FMT = "尝试过于频繁，账号已锁定，请 {minutes} 分钟后再试"

logger = logging.getLogger(__name__)


def _locked_detail(retry_after_seconds: int) -> str:
    """锁定文案：剩余秒数 → 分钟（至少 1 分钟，避免「0 分钟后再试」）。"""
    return _LOCKED_DETAIL_FMT.format(minutes=max(1, math.ceil(retry_after_seconds / 60)))


def _issue_token_with_session(db: Session, user: User, request: Request) -> str:
    """创建会话行 + 签发携带 sid 的正式 token（同一事务，由调用方 commit）。

    先落行取 id（JWT 的 sid claim 需要），签发后再回填 token 哈希（仅 sha256，
    不落明文），与 Run36-A tv claim 同事务保证「token 有效 ⇒ 会话行存在」。
    """
    row = UserSession(
        user_id=user.id,
        ip=client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:256],
        session_token_hash="",
    )
    db.add(row)
    db.flush()
    token = create_access_token(
        user.id, user.username, user.is_admin, db=db,
        token_version=user.token_version, session_id=row.id,
    )
    row.session_token_hash = hashlib.sha256(token.encode()).hexdigest()
    return token


def _current_session_id(request: Request) -> int | None:
    """当前请求 token 的 sid（无 sid 的旧格式 token 返回 None，兼容放行）。"""
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return None
    payload = decode_token(auth[7:])
    if not payload:
        return None
    return payload.get("sid")


def _consume_backup_code(user: User, code: str) -> bool:
    """恢复码校验（Run42-B）：命中哈希 → 从列表删除该码（一次性）→ 返回 True。

    失败语义与验证码一致：未命中返回 False，由调用方计入登录失败锁定
    （防枚举）；命中后由调用方统一 commit（删除随换发成功事务落库）。
    """
    hashes = list(user.totp_backup_codes or [])
    if not hashes:
        return False
    digest = hash_backup_code(code)
    if digest not in hashes:
        return False
    # 注意：必须复制列表后再删除并重新赋值——SQLAlchemy 对 JSON 列的变更
    # 检测基于对象比较，原地改同一 list 对象再赋回会被视为「未变更」而不落库
    hashes.remove(digest)
    user.totp_backup_codes = hashes
    return True


@router.post("/login")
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
        # 423 Locked + 剩余秒数（body 携带 retry_after_seconds，前端展示剩余时间）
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
    if user.totp_enabled:
        # Run41-A：密码正确但已启用两步验证 → 只发短时临时票据，不发正式 token；
        # 登录成功留痕推迟到 2fa/verify 换发成功时（同一语义：成功才留痕）
        db.commit()  # 仅提交可能的 login_unlocked 解除留痕
        logger.info("login need_2fa user=%s", body.username)
        return {
            "need_2fa": True,
            "temp_token": create_2fa_temp_token(user.id, user.username),
            "username": user.username,
        }
    # Run45-D：强制 2FA 策略——未绑定用户密码正确也拒绝签发正式 token。
    # 403 专用语义（detail=2fa_required + code）供前端识别引导；响应携带
    # 5 分钟绑定临时票据（purpose=2fa_setup，仅 2fa/setup + 2fa/enable 接受），
    # 用户完成绑定后重新登录即恢复正常（已绑定用户不受影响，走上方 need_2fa）。
    if get_require_2fa(db):
        logger.info("login blocked user=%s reason=2fa_required", body.username)
        write_audit(
            db, user, "login_2fa_required", RESOURCE_AUTH,
            detail={"username": body.username, "reason": "2fa_required"}, ip=ip,
        )
        db.commit()
        return JSONResponse(
            status_code=403,
            content={
                "detail": "2fa_required",
                "code": "2fa_required",
                "username": user.username,
                "temp_token": create_2fa_setup_temp_token(user.id, user.username),
            },
        )
    # 登录成功：清零账号维度计数与锁定（IP 维度保留），并留痕
    clear_username(db, body.username)
    logger.info("login success user=%s", body.username)
    # W2 用户零登录追踪：登录成功打点最近登录时间（仅 UPDATE 列，不动响应结构，
    # 与 O4 在飞卡的 must_change_password 标志互不重叠）
    # Run30-D 最后登录来源 IP：与时间同点写入（失败来源由 audit 记录，此处不留脏数据）
    user.last_login_at = datetime.now(timezone.utc)
    user.last_login_ip = ip
    write_audit(db, user, "login", RESOURCE_AUTH, detail={"username": user.username}, ip=ip)
    token = _issue_token_with_session(db, user, request)
    db.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "must_change_password": user.must_change_password,
    }


@router.post("/2fa/verify")
def verify_2fa(body: TwoFAVerifyRequest, request: Request, db: Session = Depends(get_db)):
    """2FA 换发：临时票据 + 验证码 → 正式 token（含会话行与 token_version）。

    安全细节：
    - 临时票据必须带 purpose=2fa（其它 token 一律拒绝）；
    - 验证码错误计入登录失败锁定（账号维度），连续失败触发锁定（防枚举）；
    - 用户在这 5 分钟内解绑/被踢 → 换发拒绝（totp_enabled/tv 以此刻 DB 为准）。
    """
    ip = client_ip(request)
    payload = decode_token(body.temp_token)
    if not payload or payload.get("purpose") != "2fa":
        raise HTTPException(status_code=401, detail="临时票据无效或已过期，请重新登录")
    try:
        user = db.get(User, int(payload["sub"]))
    except (TypeError, ValueError):
        user = None
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="临时票据无效或已过期，请重新登录")
    if not user.totp_enabled or not user.totp_secret:
        raise HTTPException(status_code=401, detail="两步验证未启用，请直接登录")

    retry_after, unlocked = check_locked(db, user.username, ip)
    if unlocked:
        write_audit(
            db, None, "login_unlocked", RESOURCE_AUTH,
            detail={"username": user.username, "reason": "expired"}, ip=ip,
        )
        db.flush()
    if retry_after > 0:
        write_audit(
            db, None, "login_failed", RESOURCE_AUTH,
            detail={"username": user.username, "reason": "locked"}, ip=ip,
        )
        db.commit()
        return JSONResponse(
            status_code=423,
            content={
                "detail": _locked_detail(retry_after),
                "retry_after_seconds": retry_after,
            },
        )
    if not verify_totp(user.totp_secret, body.code) and not _consume_backup_code(user, body.code):
        locked_now = record_failure(db, user.username, ip)
        logger.warning("login failed user=%s reason=bad_2fa_code", user.username)
        write_audit(
            db, user, "login_failed", RESOURCE_AUTH,
            detail={"username": user.username, "reason": "bad_2fa_code"}, ip=ip,
        )
        if locked_now:
            write_audit(
                db, user, "login_locked", RESOURCE_AUTH,
                detail={
                    "username": user.username,
                    "limit": get_login_fail_limit(db),
                    "lock_minutes": get_login_lock_minutes(db),
                },
                ip=ip,
            )
        db.commit()
        raise HTTPException(status_code=401, detail="验证码不正确，请重试")

    # 换发成功：与普通登录成功同语义（清锁定、最近登录、审计、会话行、正式 token）
    clear_username(db, user.username)
    user.last_login_at = datetime.now(timezone.utc)
    user.last_login_ip = ip
    write_audit(db, user, "login", RESOURCE_AUTH, detail={"username": user.username}, ip=ip)
    token = _issue_token_with_session(db, user, request)
    db.commit()
    logger.info("login success user=%s via_2fa", user.username)
    return {
        "access_token": token,
        "token_type": "bearer",
        "must_change_password": user.must_change_password,
    }


def get_current_user_or_2fa_setup(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    """当前用户解析：正式登录 token 或 2FA 绑定临时票据（Run45-D）。

    - 正常登录态：完整走 get_current_user 全量校验（禁用/tv/sid 等）；
    - purpose=2fa_setup 临时票据：仅密码已验证的未绑定用户在登录被强制
      2FA 策略拦截时获得（5 分钟），只允许完成 /2fa/setup + /2fa/enable
      绑定；已绑定（totp_enabled）或已禁用 → 401（绑定完成即不可再用）。
    """
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    payload = decode_token(authorization[7:])
    if not payload:
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    if payload.get("purpose") == "2fa_setup":
        try:
            user = db.get(User, int(payload["sub"]))
        except (TypeError, ValueError):
            user = None
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="临时票据无效或已过期，请重新登录")
        if user.totp_enabled:
            raise HTTPException(status_code=401, detail="两步验证已启用，请直接登录")
        return user
    return get_current_user(authorization=authorization, db=db)


@router.post("/2fa/setup", response_model=TotpSetupOut)
def setup_2fa(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user_or_2fa_setup)):
    """2FA 绑定第一步：生成新 secret 并展示 otpauth URI（设置页安全区）。

    - 已启用时拒绝（409）：防止持有登录态的会话悄悄替换在用密钥；
      更换密钥必须先解绑（解绑需验证当前验证码）再重新绑定；
    - secret 先落库（未启用），enable 用验证码确认后才生效；
    - Run45-D：强制 2FA 策略拦截后，登录响应携带的绑定临时票据
      （purpose=2fa_setup）同样可走本端点完成绑定（密码已验证）。
    """
    if user.totp_enabled:
        raise HTTPException(status_code=409, detail="两步验证已启用，如需更换请先解绑")
    secret = generate_totp_secret()
    user.totp_secret = secret
    write_audit(
        db, user, "2fa_setup", RESOURCE_AUTH,
        detail={"username": user.username}, ip=client_ip(request),
    )
    db.commit()
    return TotpSetupOut(secret=secret, otpauth_url=otpauth_url(secret, user.username))


@router.post("/2fa/enable")
def enable_2fa(body: TotpCodeRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user_or_2fa_setup)):
    """2FA 绑定第二步：验证码确认后置位生效（此后登录需两步验证）。

    Run45-D：绑定临时票据（purpose=2fa_setup）同样可完成本步骤；启用后
    该票据即失效（totp_enabled 校验），重新走正式登录。
    """
    if user.totp_enabled:
        raise HTTPException(status_code=409, detail="两步验证已启用")
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="请先获取绑定密钥（/api/auth/2fa/setup）")
    if not verify_totp(user.totp_secret, body.code):
        raise HTTPException(status_code=400, detail="验证码不正确，请重试")
    user.totp_enabled = True
    write_audit(
        db, user, "2fa_enable", RESOURCE_AUTH,
        detail={"username": user.username}, ip=client_ip(request),
    )
    db.commit()
    return {"ok": True}


@router.post("/2fa/disable")
def disable_2fa(body: TotpCodeRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """2FA 解绑：需验证当前验证码（防持有登录态的会话直接关掉安全措施）。"""
    if not user.totp_enabled:
        raise HTTPException(status_code=400, detail="两步验证未启用")
    if not user.totp_secret or not verify_totp(user.totp_secret, body.code):
        raise HTTPException(status_code=400, detail="验证码不正确，无法解绑")
    user.totp_secret = None
    user.totp_enabled = False
    # Run42-B：解绑同时作废全部恢复码（无 2FA 则恢复码失去意义，不留死码）
    user.totp_backup_codes = []
    write_audit(
        db, user, "2fa_disable", RESOURCE_AUTH,
        detail={"username": user.username}, ip=client_ip(request),
    )
    db.commit()
    return {"ok": True}


@router.get("/2fa/backup-codes", response_model=BackupCodesStatusOut)
def backup_codes_status(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """恢复码状态（Run42-B）：只给数量与是否生成过，明文不可再查（哈希不可逆）。

    count=0 且 generated=false 表示「未生成或已全部用尽」（哈希列表为空即无
    可用码，两种状态对用户等价）——前端统一提示重新生成。
    """
    hashes = user.totp_backup_codes or []
    return BackupCodesStatusOut(generated=bool(hashes), count=len(hashes))


@router.post("/2fa/backup-codes", response_model=BackupCodesOut)
def generate_backup_codes_endpoint(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """生成一次性恢复码（Run42-B）：8 个明文码仅本响应返回一次，库中只存 sha256。

    - 需已登录 + 已启用 2FA（未启用 409：恢复码依附于两步验证存在）；
    - 重新生成整体替换旧码（旧码全部作废）——前端二次确认弹窗提示；
    - 审计 action=2fa_backup_codes_generated（只记数量与用户名，不落明文）。
    """
    if not user.totp_enabled:
        raise HTTPException(status_code=409, detail="两步验证未启用，请先开启")
    codes = generate_backup_codes(BACKUP_CODE_COUNT)
    user.totp_backup_codes = [hash_backup_code(c) for c in codes]
    write_audit(
        db, user, "2fa_backup_codes_generated", RESOURCE_AUTH,
        detail={"username": user.username, "count": len(codes)},
        ip=client_ip(request),
    )
    db.commit()
    return BackupCodesOut(codes=codes)


@router.get("/sessions", response_model=list[UserSessionOut])
def list_sessions(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """我的活跃会话：按登录时间倒序，当前设备 current=true（前端据此隐藏下线按钮）。"""
    current_sid = _current_session_id(request)
    rows = (
        db.query(UserSession)
        .filter(UserSession.user_id == user.id)
        .order_by(UserSession.created_at.desc())
        .all()
    )
    return [
        UserSessionOut(
            id=r.id, ip=r.ip, user_agent=r.user_agent,
            created_at=r.created_at, last_seen_at=r.last_seen_at,
            current=(r.id == current_sid),
        )
        for r in rows
    ]


@router.post("/sessions/{session_id}/revoke")
def revoke_session(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """下线本人指定设备：删会话行即该 token 立即失效（含当前设备——自下线场景）。

    只允许操作自己的会话行（越权/不存在统一 404，不泄露存在性）；
    审计 action=session_revoke。管理员强制下线（revoke_user_sessions）不走本端点。
    """
    row = (
        db.query(UserSession)
        .filter(UserSession.id == session_id, UserSession.user_id == user.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="会话不存在")
    db.delete(row)
    write_audit(
        db, user, "session_revoke", RESOURCE_AUTH,
        detail={"username": user.username, "session_id": session_id},
        ip=client_ip(request),
    )
    db.commit()
    return {"ok": True}


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """登出留痕 + 删除本会话行：前端先调本接口再清本地 token（尽力而为，失败不影响退出）。

    Run41-A：携带 sid 的新 token 登出即删行（该设备下线）；无 sid 的旧格式
    token 只留痕（无行可删，token 仍按自然过期）。
    """
    write_audit(db, user, "logout", "auth", detail={"username": user.username}, ip=client_ip(request))
    sid = _current_session_id(request)
    if sid is not None:
        db.query(UserSession).filter(
            UserSession.id == sid, UserSession.user_id == user.id
        ).delete()
    db.commit()


@router.get("/me", response_model=UserOut)
def me(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """当前登录用户信息（前端登录态展示：用户名 / 角色 / 两步验证状态）。

    Run45-D：附加强制 2FA 策略状态（require_2fa），普通用户设置页安全区
    据此展示「系统要求开启两步验证」提示条（/settings/security 仅管理员可读）。
    Run46-D：附加密码复杂度策略当前生效值（password_min_length /
    password_require_complex），改密页与建号表单按此动态展示规则提示——
    普通用户无需可写权限即可读到「当前规则」。
    """
    out = UserOut.model_validate(user)
    out.require_2fa = get_require_2fa(db)
    out.password_min_length = get_password_min_length(db)
    out.password_require_complex = get_password_require_complex(db)
    return out


@router.get("/first-run", response_model=FirstRunOut)
def first_run(response: Response, db: Session = Depends(get_db)):
    """首次启动判断：系统尚无任何用户时返回 first_run=true。

    登录页据此仅在首次部署时展示默认账号提示（输入框不预填、正常状态下不泄露凭据）。
    """
    # no-store：该状态必须实时（用户表变化后提示应立即消失），不可被浏览器缓存
    response.headers["Cache-Control"] = "no-store"
    return FirstRunOut(first_run=db.query(User).count() == 0)


# P9-3：登录页可用 SSO 列表
@router.get("/sso-list")
def sso_list(db: Session = Depends(get_db)) -> list[dict]:
    """返回所有启用的 SSO 配置（登录页显示企业登录按钮）。"""
    from ..models.sso_config import SSOConfig
    rows = db.query(SSOConfig).filter(SSOConfig.is_active == True).all()  # noqa: E712
    return [{"id": r.id, "provider_name": r.provider_name, "authorize_url": r.authorize_url} for r in rows]
