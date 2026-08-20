"""SSO 管理与认证端点（P9-3 企业 SSO 集成）。

管理端点（admin only）：CRUD 配置。
认证端点：登录发起 → IdP 重定向 → 回调处理 → JWT 签发。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..db import get_db
from ..models import User
from ..models.sso_config import SSOConfig
from ..routers.deps import require_admin
from ..schemas import SSOConfigCreate, SSOConfigOut, SSOConfigUpdate
from ..services.sso_service import (
    encrypt_secret,
    find_or_create_user,
    generate_oidc_state,
    get_oidc_authorize_url,
    get_user_info,
    exchange_code_for_tokens,
    verify_oidc_state,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/sso", tags=["sso"])


# ── 管理端点（admin only）──

@router.get("/configs", response_model=list[SSOConfigOut])
async def list_configs(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[SSOConfigOut]:
    """列出所有 SSO 配置。"""
    rows = db.query(SSOConfig).order_by(SSOConfig.id).all()
    return [_row_to_out(r) for r in rows]


@router.post("/configs", response_model=SSOConfigOut, status_code=201)
async def create_config(
    body: SSOConfigCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SSOConfigOut:
    """创建 SSO 配置。"""
    row = SSOConfig(
        provider_name=body.provider_name,
        provider_type=body.provider_type,
        client_id=body.client_id,
        client_secret_encrypted=encrypt_secret(body.client_secret),
        issuer_url=body.issuer_url,
        authorize_url=body.authorize_url,
        token_url=body.token_url,
        userinfo_url=body.userinfo_url,
        jwks_url=body.jwks_url,
        redirect_uri=body.redirect_uri,
        scopes=body.scopes,
        is_active=body.is_active,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    write_audit(db, admin, "create", "sso_config", resource_id=row.id, detail={"name": row.provider_name})
    db.commit()
    return _row_to_out(row)


@router.put("/configs/{config_id}", response_model=SSOConfigOut)
async def update_config(
    config_id: int,
    body: SSOConfigUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SSOConfigOut:
    """更新 SSO 配置。"""
    row = db.get(SSOConfig, config_id)
    if not row:
        raise HTTPException(status_code=404, detail="SSO 配置不存在")
    data = body.model_dump(exclude_unset=True)
    if "client_secret" in data and data["client_secret"]:
        data["client_secret_encrypted"] = encrypt_secret(data.pop("client_secret"))
    elif "client_secret" in data:
        data.pop("client_secret")
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    write_audit(db, admin, "update", "sso_config", resource_id=row.id, detail={"name": row.provider_name})
    db.commit()
    return _row_to_out(row)


@router.delete("/configs/{config_id}")
async def delete_config(
    config_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """删除 SSO 配置。"""
    row = db.get(SSOConfig, config_id)
    if not row:
        raise HTTPException(status_code=404, detail="SSO 配置不存在")
    write_audit(db, admin, "delete", "sso_config", resource_id=row.id, detail={"name": row.provider_name})
    db.delete(row)
    db.commit()
    return {"detail": "已删除"}


# ── 认证端点 ──

@router.get("/login/{config_id}")
async def sso_login(
    config_id: int,
    db: Session = Depends(get_db),
    next: str = "/",
) -> RedirectResponse:
    """发起 SSO 登录：生成 state → 重定向到 IdP authorize_url。"""
    config = db.get(SSOConfig, config_id)
    if not config or not config.is_active:
        raise HTTPException(status_code=404, detail="SSO 配置不存在或已禁用")
    state = generate_oidc_state(config_id)
    url = get_oidc_authorize_url(config, state, next)
    return RedirectResponse(url, status_code=302)


@router.get("/callback/{config_id}")
async def sso_callback(
    config_id: int,
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """处理 IdP 回调：验证 state → 换 token → 获取 userinfo → 签发 JWT。"""
    # 错误处理
    if error:
        return _sso_error_html(f"SSO 登录失败：{error}")
    if not code or not state:
        return _sso_error_html("SSO 回调参数缺失")

    # 验证 state（CSRF）
    resolved_config_id = verify_oidc_state(state)
    if resolved_config_id is None or resolved_config_id != config_id:
        return _sso_error_html("SSO state 校验失败（可能已过期）")

    config = db.get(SSOConfig, config_id)
    if not config or not config.is_active:
        return _sso_error_html("SSO 配置不存在或已禁用")

    try:
        # 换 token
        token_data = await exchange_code_for_tokens(config, code)
        access_token = token_data.get("access_token", "")
        if not access_token:
            return _sso_error_html("未能获取 access_token")

        # 获取用户信息
        userinfo = await get_user_info(config, access_token)

        # 查找或创建本地用户
        user = find_or_create_user(db, userinfo, config)
        if not user.is_active:
            return _sso_error_html("账号已被禁用，请联系管理员")

        # 签发 JWT + 会话行
        from ..routers.auth import _issue_token_with_session
        token = _issue_token_with_session(db, user, request)
        db.commit()

        # 用 JS 设置 localStorage 并跳转
        html = f"""<!DOCTYPE html>
<html><head><title>SSO 登录中…</title></head>
<body>
<script>
try {{
  localStorage.setItem('datasail_token', '{token}');
}} catch(e) {{}}
window.location.href = '/#/dashboard';
</script>
</body></html>"""
        return HTMLResponse(content=html, status_code=200)
    except Exception as e:
        logger.exception("SSO callback error")
        return _sso_error_html(f"SSO 处理异常：{type(e).__name__}")


@router.get("/discovery/{config_id}")
async def sso_discovery(
    config_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """返回 OIDC discovery 文档摘要（供前端/调试用）。"""
    config = db.get(SSOConfig, config_id)
    if not config:
        raise HTTPException(status_code=404, detail="SSO 配置不存在")
    return {
        "issuer": config.issuer_url,
        "authorization_endpoint": config.authorize_url,
        "token_endpoint": config.token_url,
        "userinfo_endpoint": config.userinfo_url,
        "jwks_uri": config.jwks_url,
        "scopes_supported": config.scopes,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
    }


def _row_to_out(row: SSOConfig) -> SSOConfigOut:
    """模型行 → 响应 DTO（client_secret 脱敏）。"""
    return SSOConfigOut(
        id=row.id,
        provider_name=row.provider_name,
        provider_type=row.provider_type,
        client_id=row.client_id,
        client_secret_set=bool(row.client_secret_encrypted),
        issuer_url=row.issuer_url,
        authorize_url=row.authorize_url,
        token_url=row.token_url,
        userinfo_url=row.userinfo_url,
        jwks_url=row.jwks_url,
        redirect_uri=row.redirect_uri,
        scopes=row.scopes or ["openid", "profile", "email"],
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _sso_error_html(message: str) -> HTMLResponse:
    """生成 SSO 错误页面。"""
    html = f"""<!DOCTYPE html>
<html><head><title>SSO 登录失败</title></head>
<body style="font-family:system-ui;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;background:#0f172a;color:#e2e8f0;">
<div style="text-align:center;padding:2rem;">
<h2 style="color:#f87171;">SSO 登录失败</h2>
<p>{message}</p>
<a href="/login" style="color:#60a5fa;text-decoration:underline;">返回登录页</a>
</div>
</body></html>"""
    return HTMLResponse(content=html, status_code=200)
