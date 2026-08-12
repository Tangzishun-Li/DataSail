"""审计日志写入辅助（D4/E2）。

在 routers 的关键写操作处显式调用（不做全局中间件——避免误伤开放端口调用）。
写入与业务操作共用同一事务：操作成功即随业务一起 commit，失败则一并回滚。
"""

from __future__ import annotations

from fastapi import Request
from sqlalchemy.orm import Session

from .models import AuditLog, User

# 资源类型常量（与前端筛选下拉一致）
RESOURCE_AUTH = "auth"
RESOURCE_FLOW = "flow"
RESOURCE_FLOW_SHARE = "flow_share"
RESOURCE_DATASOURCE = "datasource"
RESOURCE_API_KEY = "api_key"
RESOURCE_USER = "user"
RESOURCE_SCHEDULE = "schedule"
# Q1 告警推送配置（全局设置，仅管理员可改）
RESOURCE_ALERT_CONFIG = "alert_config"
# Run48-E：文件资产（上传的 Excel/CSV BLOB，批量清理无引用文件留痕用）
RESOURCE_FILE = "file"
# Run32-D：开放端口调用（/api/open/...，外部系统直连的唯一入口）
RESOURCE_OPEN = "open"


def client_ip(request: Request | None) -> str:
    """优先取 X-Forwarded-For（nginx 反代场景），否则直连地址。"""
    if request is None:
        return ""
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


def write_audit(
    db: Session,
    user: User | None,
    action: str,
    resource_type: str,
    resource_id: int | None = None,
    detail: dict | None = None,
    ip: str = "",
) -> None:
    """追加一条审计日志（不主动 commit，由调用方事务统一提交）。

    安全约定：detail 只允许名称/ID 级别信息，调用方不得传入密码、
    API Key 明文、参数值等敏感内容；此处会兜底补 username（匿名场景
    取 detail 中已有的 username，如登录失败尝试的用户名）。
    """
    d = dict(detail or {})
    d.setdefault("username", user.username if user else "")
    db.add(
        AuditLog(
            user_id=user.id if user else None,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=d,
            ip=ip,
        )
    )


def write_audit_throttled(
    db: Session,
    *,
    bucket: str,
    user: User | None,
    action: str,
    resource_type: str,
    resource_id: int | None = None,
    detail: dict | None = None,
    ip: str = "",
    per_minute: int = 1,
) -> bool:
    """带节流的审计写入（Run32-D 开放端口高频调用场景）：同 bucket 每分钟最多 1 条。

    复用 ratelimit.check_rate_limit 的 Redis/内存双通道计数器（key 前缀 audit:，
    与请求限流互不干扰；Redis 计数器 120s TTL 自清理，内存通道由
    ratelimit.reset_rate_limits 在测试间清理）。返回是否实际写入；
    被节流跳过时调用方无需任何处理（本分钟已有同故事审计行，可去 flow_runs 下钻明细）。
    """
    from .ratelimit import check_rate_limit

    allowed, _ = check_rate_limit(f"audit:{bucket}", per_minute)
    if not allowed:
        return False
    write_audit(db, user, action, resource_type, resource_id, detail, ip=ip)
    return True
