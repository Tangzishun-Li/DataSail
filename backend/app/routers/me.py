"""当前用户自助设置：修改个人资料 / 修改密码（仅能改自己）+ Run41-F 通知按流程订阅。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import RESOURCE_USER, client_ip, write_audit
from ..db import get_db
from ..models import Flow, User
from ..schemas import MePatch, NotifySubscriptionsIn, PasswordChange, UserOut
from ..security import hash_password, verify_password
from ..settings_store import validate_password
from .deps import get_current_user

router = APIRouter(prefix="/api", tags=["me"])


@router.patch("/me", response_model=UserOut)
def update_me(
    body: MePatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """当前用户修改自己的昵称 / 邮箱（PATCH 语义：缺省字段保持不变）。

    - 空字符串视为清除（置 NULL）；
    - 邮箱唯一性应用层校验：与其他用户冲突返回 409。
    """
    if body.nickname is not None:
        user.nickname = body.nickname.strip() or None
    if body.email is not None:
        email = body.email.strip() or None
        if email is not None:
            if "@" not in email or email.count("@") != 1 or "." not in email.split("@")[-1]:
                raise HTTPException(status_code=422, detail="邮箱格式不正确")
            clash = db.query(User).filter(User.email == email, User.id != user.id).first()
            if clash:
                raise HTTPException(status_code=409, detail="邮箱已被其他用户使用")
        user.email = email
    db.commit()
    db.refresh(user)
    return user


@router.post("/me/password")
def change_password(
    body: PasswordChange,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """当前用户修改密码：需验证旧密码；成功后现有 token 继续有效（不强制登出）。

    新密码长度由 PasswordChange 校验（≥6 位，不满足返回 422）；Run46-D：统一密码
    策略校验（最小长度 + 复杂度，schema 的 6 位是硬底，动态策略在此生效）。
    成功/失败均审计留痕（change_password / change_password_failed），
    与 login_failed 先例一致：只记用户名与失败原因，绝不记录密码原文。
    O4：改密成功即清强制改密标志（无论改的是不是默认密码——用户已自证掌握新密码）。
    """
    if not verify_password(body.old_password, user.password_hash):
        write_audit(
            db, user, "change_password_failed", RESOURCE_USER, user.id,
            detail={"username": user.username, "reason": "wrong_old_password"},
            ip=client_ip(request),
        )
        db.commit()
        raise HTTPException(status_code=400, detail="旧密码不正确")
    err = validate_password(db, body.new_password)
    if err:
        raise HTTPException(status_code=422, detail=err)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    write_audit(
        db, user, "change_password", RESOURCE_USER, user.id,
        detail={"username": user.username}, ip=client_ip(request),
    )
    db.commit()
    return {"ok": True}


# ---------- Run41-F 通知按流程订阅 ----------

@router.get("/me/notify-subscriptions")
def get_notify_subscriptions(user: User = Depends(get_current_user)):
    """当前用户的流程通知订阅：flow_id 数组（空数组 = 兼容语义全收，未订阅任何流程的专属通知）。"""
    return {"flow_ids": user.notify_subscriptions or []}


@router.put("/me/notify-subscriptions")
def put_notify_subscriptions(
    body: NotifySubscriptionsIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """保存当前用户的流程通知订阅（只收这些流程的失败通知）。

    - 逐条校验流程存在性 / 归属：不存在 404；存在但不属于当前用户 403；
    - 空数组 = 全收（兼容语义：存量用户行为不变）；
    - 去重保序；写审计留痕（update_notify_subscriptions）。
    """
    ids: list[int] = []
    for flow_id in body.flow_ids:
        if flow_id in ids:
            continue
        flow = db.get(Flow, flow_id)
        if flow is None or flow.deleted_at is not None:
            raise HTTPException(status_code=404, detail=f"流程 {flow_id} 不存在")
        if not user.is_admin and flow.owner_id != user.id:
            raise HTTPException(status_code=403, detail=f"无权订阅流程 {flow_id}")
        ids.append(flow_id)
    user.notify_subscriptions = ids
    write_audit(
        db, user, "update_notify_subscriptions", RESOURCE_USER, user.id,
        detail={"username": user.username, "flow_ids": ids}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(user)
    return {"flow_ids": user.notify_subscriptions or []}
