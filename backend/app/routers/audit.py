"""审计日志查询（仅管理员，D4/E2）+ 全量导出（O3）+ 手动清理（Run36-D）。

GET /api/admin/audit-logs?user=&action=&resource=&keyword=&start_at=&end_at=&page=&page_size=
- user：按用户名过滤（精确匹配；同时匹配 detail 中冗余的 username，用户被删除后仍可查）
- action：操作类型精确匹配；resource：资源类型精确匹配
- keyword：自由文本关键词，LIKE 子串匹配 username / action / resource_type /
  detail（含资源名称与冗余 username，用户被删后仍可查）；%/_ 转义按字面匹配，
  参数化查询防注入。与 user/action/resource 叠加（AND）
- start_at/end_at：时间范围筛选（S2，t_fb2a1596）。ISO 时间串或 "YYYY-MM-DD" 日期串
  （日期串补 00:00:00 / 23:59:59 边界），naive UTC 口径与库中 created_at 存储一致；
  解析失败 422 带 detail。与 user/action/resource 叠加（AND）
- 时间倒序（id desc），分页返回

GET /api/admin/audit-logs/export?user=&action=&resource=&keyword=&max_rows=
- 过滤条件与列表接口完全一致（同 query 参数），不分页：按 id 倒序全量导出
- 返回 CSV（StreamingResponse，utf-8-sig BOM 与 runs.py 运行结果导出同口径，Excel 中文兼容）
- 列：id, time(ISO), username, action, resource_type, resource_id, detail(JSON 文本), ip；
  detail 经 _export_cell 处理（None→空串、对象→JSON 文本），单元格逗号/引号由 csv 模块转义
- 超大导出保护：max_rows（默认 50000，上限 100 万）截断，截断时响应头
  X-DataSail-Export-Truncated=true，实际行数见 X-DataSail-Export-Rows

DELETE /api/admin/audit-logs?before=&after=&user=&action=
- Run36-D（t_3b6f240c）：手动批量清理（如清空某段时间的敏感操作记录、腾空间）。
  条件语义与列表接口一致（user 精确匹配含匿名 detail 兜底、action 精确匹配、
  before/after 宽松解析含边界），可组合（AND）。
- 必须至少指定一个条件（before/after/user/action），禁止无条件下清理——防止误清空全表；
  时间窗口为空（before 早于 after）也拒绝。
- 返回 {"deleted": N}；删除后落一条 action=audit_purge 自审（resource_type=audit_log，
  detail 含 deleted 与生效条件），自审在删除之后写入、不被本轮删除。
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timezone
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import String, and_, cast, or_, select
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..models import AuditLog, User
from .deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])

# 导出行数上限（防超大导出拖垮内存/客户端）：默认 5 万，可显式调大，上限 100 万
DEFAULT_EXPORT_MAX_ROWS = 50000
EXPORT_MAX_ROWS_LIMIT = 1_000_000


def _escape_like(s: str) -> str:
    """LIKE 通配符转义：%/_/\\ 按字面匹配（配合 like(..., escape='\\\\')）。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _detail_like_patterns(kw: str) -> list[str]:
    """detail JSON 文本的 LIKE 子串模式（keyword 用）。

    库中 detail 以 SQLAlchemy 默认 JSON 序列化存储（SQLite 下 ensure_ascii=True，
    中文存为 \\\\uXXXX 转义），也可能出现原始 UTF-8 形态——两种形态都生成模式；
    %/_/\\\\ 一律按字面转义，防通配符注入。
    """
    raw = _escape_like(kw.strip())
    esc = _escape_like(json.dumps(kw.strip(), ensure_ascii=True)[1:-1])
    pats = [f"%{raw}%"]
    if esc and esc != raw:
        pats.append(f"%{esc}%")
    return pats


def _apply_filters(db: Session, user: str, action: str, resource: str, keyword: str = "") -> SAQuery:
    """列表/导出共用的过滤查询（user/action/resource/keyword 四条件与列表接口完全一致）。"""
    q = db.query(AuditLog).outerjoin(User, AuditLog.user_id == User.id)
    if user:
        # 优先按关联用户精确匹配；匿名条目（user_id 为空，如登录失败尝试不存在的用户）
        # 才走 detail 兜底——避免把「操作对象」误当成「操作者」命中。
        # detail 可能是 \\uXXXX 转义存储（非 ASCII 用户名），两种形态都匹配
        user_pats = [f'%"{user}"%']
        esc_user = json.dumps(user, ensure_ascii=True)[1:-1]
        if esc_user and esc_user != user:
            user_pats.append(f'%"{esc_user}"%')
        q = q.filter(
            or_(
                User.username == user,
                and_(
                    AuditLog.user_id.is_(None),
                    or_(*[cast(AuditLog.detail, String).like(p) for p in user_pats]),
                ),
            )
        )
    if action:
        q = q.filter(AuditLog.action == action)
    if resource:
        q = q.filter(AuditLog.resource_type == resource)
    if keyword and keyword.strip():
        # 自由文本关键词（Run31-B，t_3ec21a69）：LIKE 子串匹配用户名/操作/资源类型/
        # 详情（detail JSON 文本含资源名称与冗余 username，用户被删后仍可查）。
        # 参数化 + %/_ 转义，通配符按字面匹配，防 SQL 注入。
        pats = _detail_like_patterns(keyword)
        conds = [
            User.username.like(pats[0], escape="\\"),
            AuditLog.action.like(pats[0], escape="\\"),
            AuditLog.resource_type.like(pats[0], escape="\\"),
        ]
        for p in pats:
            conds.append(cast(AuditLog.detail, String).like(p, escape="\\"))
        q = q.filter(or_(*conds))
    return q


# ---------- S2 时间范围筛选（t_fb2a1596） ----------
def _parse_bound(raw: str, *, upper: bool = False) -> datetime:
    """宽松解析 start_at/end_at 边界。

    - "YYYY-MM-DD" 日期串 → 补边界：开始 00:00:00，结束 23:59:59；
    - ISO 时间串（如 "2026-08-01T10:30:00"，带 Z/偏移也可）→ 原样，统一转 naive UTC；
    - naive UTC 口径与库中 created_at 存储一致（参考 stats.py 宽松下限写法）。
    解析失败抛 ValueError（路由层转 422 带 detail）。
    """
    s = raw.strip()
    try:
        d = date.fromisoformat(s)
        if upper:
            return datetime(d.year, d.month, d.day, 23, 59, 59)
        return datetime(d.year, d.month, d.day)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError(
            f"无效的时间参数 {raw!r}：支持 YYYY-MM-DD 日期串或 ISO 时间串"
        ) from e
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _export_cell(v) -> str:
    """CSV 单元格：None → 空串；对象 → JSON 文本（与 runs.py 运行结果导出同口径）。"""
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def _csv_stream(rows: list[AuditLog]) -> Iterator[str]:
    """审计行 → CSV 文本流：BOM + 表头先行，随后按 ~64KB 分块 yield。"""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "time", "username", "action", "resource_type", "resource_id", "detail", "ip"])
    yield "\ufeff" + buf.getvalue()
    buf.seek(0)
    buf.truncate(0)
    for r in rows:
        w.writerow(
            [
                r.id,
                r.created_at.isoformat() if r.created_at else "",
                (r.user.username if r.user else "") or (r.detail or {}).get("username", ""),
                r.action,
                r.resource_type,
                _export_cell(r.resource_id),
                _export_cell(r.detail),
                r.ip or "",
            ]
        )
        if buf.tell() > 64 * 1024:
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)
    if buf.tell():
        yield buf.getvalue()


@router.get("/audit-logs")
def list_audit_logs(
    user: str = Query(default=""),
    action: str = Query(default=""),
    resource: str = Query(default=""),
    keyword: str = Query(default="", description="自由文本关键词：LIKE 子串匹配用户名/操作/资源类型/详情（%/_ 按字面）"),
    start_at: str = Query(default="", description="起始时间（YYYY-MM-DD 或 ISO 时间串，naive UTC）"),
    end_at: str = Query(default="", description="结束时间（YYYY-MM-DD 或 ISO 时间串，naive UTC）"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = _apply_filters(db, user, action, resource, keyword)

    # ---------- S2 时间范围筛选（start_at/end_at，naive UTC 口径，与上叠加 AND） ----------
    try:
        start = _parse_bound(start_at) if start_at else None
        end = _parse_bound(end_at, upper=True) if end_at else None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if start is not None:
        q = q.filter(AuditLog.created_at >= start)
    if end is not None:
        q = q.filter(AuditLog.created_at <= end)

    total = q.count()
    rows = (
        q.order_by(AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "user_id": r.user_id,
                "username": (r.user.username if r.user else "")
                or (r.detail or {}).get("username", ""),
                "action": r.action,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "detail": r.detail or {},
                "ip": r.ip,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/audit-logs/export")
def export_audit_logs(
    user: str = Query(default=""),
    action: str = Query(default=""),
    resource: str = Query(default=""),
    keyword: str = Query(default="", description="自由文本关键词：LIKE 子串匹配用户名/操作/资源类型/详情（%/_ 按字面）"),
    max_rows: int = Query(
        default=DEFAULT_EXPORT_MAX_ROWS,
        ge=1,
        le=EXPORT_MAX_ROWS_LIMIT,
        description="导出行数上限，超出截断（响应头 X-DataSail-Export-Truncated=true）",
    ),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """审计日志全量导出（CSV，仅管理员；合规留档/安全事件调查/交接用）。

    取舍说明：过滤条件与列表接口完全一致；按 id 倒序、不分页一次性导出。
    max_rows 兜底防超大导出（默认 5 万行，可显式调大至 100 万）——超出即截断，
    截断标志走 X-DataSail-Export-Truncated 响应头（文件本身保持纯数据，Excel 可直接打开）。
    """
    q = _apply_filters(db, user, action, resource, keyword)
    rows = q.order_by(AuditLog.id.desc()).limit(max_rows + 1).all()
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    headers = {
        "Content-Disposition": (
            f'attachment; filename="audit_logs_{datetime.now():%Y%m%d_%H%M%S}.csv"'
        ),
        "X-DataSail-Export-Rows": str(len(rows)),
    }
    if truncated:
        headers["X-DataSail-Export-Truncated"] = "true"
    return StreamingResponse(
        _csv_stream(rows),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


# ---------- Run36-D 手动批量清理（t_3b6f240c） ----------

@router.delete("/audit-logs")
def purge_audit_logs(
    request: Request,
    before: str = Query(default="", description="删除该时间点及之前的记录（YYYY-MM-DD 日期串按当天 23:59:59 含边界；naive UTC）"),
    after: str = Query(default="", description="删除该时间点及之后的记录（YYYY-MM-DD 日期串按当天 00:00:00 含边界；naive UTC）"),
    user: str = Query(default="", description="按用户名精确匹配删除（语义与列表 user 参数一致，含匿名 detail 兜底）"),
    action: str = Query(default="", description="按操作类型精确匹配删除"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """手动批量清理审计日志（仅管理员）。

    运维场景：清空某段时间的敏感操作记录、腾空间。条件语义与列表接口一致
    （user 精确匹配含 detail 兜底、action 精确匹配、before/after 宽松解析含边界），
    多个条件 AND 叠加。

    安全护栏：
    - 必须至少指定一个条件（before/after/user/action），否则 422——防止误清空全表
      （前端弹窗同样强制至少一个条件 + 二次确认）；
    - 时间窗口为空（before 早于 after）422；
    - 删除后落一条 audit_purge 自审（deleted + 生效条件 + 操作者/IP）；自审在删除
      之后写入同一事务，不会被本轮删除；即便 deleted=0 也记录（手动操作留痕，
      区别于 scheduler 的 30s 空转——手动 purge 是低频显式行为）。
    """
    if not any([before, after, user, action]):
        raise HTTPException(
            status_code=422,
            detail="必须至少指定一个清理条件（before/after/user/action），禁止无条件下清理",
        )
    try:
        upper = _parse_bound(before, upper=True) if before else None
        lower = _parse_bound(after) if after else None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if upper is not None and lower is not None and upper < lower:
        raise HTTPException(status_code=422, detail="时间范围为空：before 早于 after")

    q = _apply_filters(db, user, action, resource="")
    if upper is not None:
        q = q.filter(AuditLog.created_at <= upper)
    if lower is not None:
        q = q.filter(AuditLog.created_at >= lower)

    # _apply_filters 可能带 outerjoin（user/keyword 过滤），Query.delete() 不允许 join
    # 查询——先取匹配 id 子查询，再对纯 AuditLog 表删除（SQLite 兼容，语义等价）。
    match_ids = q.with_entities(AuditLog.id).subquery()
    deleted = (
        db.query(AuditLog)
        .filter(AuditLog.id.in_(select(match_ids.c.id)))
        .delete(synchronize_session=False)
    )

    conditions: dict = {}
    if before:
        conditions["before"] = before
    if after:
        conditions["after"] = after
    if user:
        conditions["user"] = user
    if action:
        conditions["action"] = action
    write_audit(
        db,
        admin,
        action="audit_purge",
        resource_type="audit_log",
        detail={"deleted": deleted, **conditions},
        ip=client_ip(request),
    )
    db.commit()
    return {"deleted": deleted}
