"""组织事件广播封装（orgspace X2）：member.joined / member.left / resource.changed。

设计（卡面铁律）：
- 本模块是 publish_org_event 的唯一合法调用方——业务层经 emit_* 触发，
  不直接触碰 SSE 总线；发射异常绝不外抛（事件故障不得影响业务主流程）；
- 挂钩落点最小化：成员增删在 org_service 的 accept_invite / remove_member
  咽喉点各一行（改角色/邀请撤销等权限动作不广播，change_log 已留痕）；
  资源变更不逐路由挂钩——services/change_log.record_change 尾部统一转发，
  六路由写路径（P2-E 已挂 record_change）免费获得广播；
- payload 契约（卡面冻结）：org_id / entity_type / entity_id / actor 摘要，
  member.* 另含 role；resource.changed 的 summary 为人话摘要可直展。

投递语义见 app/events.publish_org_event：user_id=None + data.org_id 归属标记，
SSE 流按订阅者的组织成员关系过滤（非成员收不到，超管不隐式获得组织角色）。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from ..events import publish_org_event
from ..models import User

logger = logging.getLogger(__name__)


def _actor_brief(actor: User | None, fallback_id: int | None = None) -> dict:
    """actor 摘要：{id, username, nickname}；None（匿名/系统身份）回退 id。"""
    if actor is not None:
        return {
            "id": actor.id,
            "username": actor.username,
            "nickname": actor.nickname or "",
        }
    return {"id": fallback_id if fallback_id is not None else 0,
            "username": "", "nickname": ""}


def emit_member_joined(
    db: Session, *, org_id: int, user: User, role: str, actor: User | None = None,
) -> None:
    """成员入组广播（accept_invite 正常入组后触发）。"""
    try:
        publish_org_event(
            "member.joined",
            org_id=org_id,
            data={
                "user": {"id": user.id, "username": user.username,
                         "nickname": user.nickname or ""},
                "role": role,
                "actor": _actor_brief(actor or user),
            },
        )
    except Exception:  # noqa: BLE001 — 广播失败不影响入组主流程
        logger.exception("emit member.joined failed org_id=%s", org_id)


def emit_member_left(
    db: Session, *, org_id: int, user_id: int, actor: User | None = None,
) -> None:
    """成员离组广播（remove_member 移除后触发）。user_id 先行捕获（行已删除）。"""
    try:
        publish_org_event(
            "member.left",
            org_id=org_id,
            data={
                "user_id": user_id,
                "actor": _actor_brief(actor, fallback_id=user_id),
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception("emit member.left failed org_id=%s", org_id)


def emit_resource_changed(
    db: Session, *, org_id: int, entity_type: str, entity_id: int,
    action: str, summary: str, actor: User | None = None,
) -> None:
    """资源变更广播（change_log.record_change 组织内动作转发）。"""
    try:
        publish_org_event(
            "resource.changed",
            org_id=org_id,
            data={
                "entity_type": entity_type,
                "entity_id": int(entity_id),
                "action": action,
                "summary": (summary or "")[:256],
                "actor": _actor_brief(actor),
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "emit resource.changed failed org_id=%s entity=%s/%s",
            org_id, entity_type, entity_id,
        )
