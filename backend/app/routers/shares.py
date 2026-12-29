"""公开只读分享视图：GET /share/{token}（不鉴权）+ 分享运行 POST /share/{token}/run + 分享管理一览：GET/DELETE /api/shares（鉴权）。

- GET    /share/{token}       公开只读视图（不鉴权）：脱敏流程结构 + start 参数声明；
                               Run52-C：设了密码的分享先回 403 {code: password_required}，
                               校验通过后携带 X-Share-Password 头查看
- POST   /share/{token}/verify 公开密码校验（Run52-C，不鉴权）：{password} → 通过 {ok:true} / 错误 401；
                              成功后后续查看/运行请求携带密码（GET 走 X-Share-Password 头、run 走 body.password）
- POST   /share/{token}/run   公开分享运行（Run35-B，不鉴权）：填参数 → 出结果表；
                              Run37-A 新增 ?format=csv|xlsx → 下载导出（token/访问码/限流校验不变）
- GET    /api/shares          分享一览（仅本人创建；已归档流程隐藏，已过期分享以 remaining_days=0 高亮展示）
- POST   /api/shares/cleanup-expired 批量清理当前用户全部过期分享（Run37-D）→ {deleted: N}
- POST   /api/shares/batch-revoke 批量撤销分享（Run54-E）：{ids: [流程id]} → {revoked, skipped}
- DELETE /api/shares/{flow_id} 撤销指定流程的分享（复用 flows.py 同一套撤销逻辑，幂等 204）
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit import RESOURCE_FLOW_SHARE, client_ip, write_audit
from ..config import settings
from ..db import get_db
from ..export import XLSX_MEDIA_TYPE, records_to_csv, records_to_xlsx
from ..models import Flow, FlowShare, FlowVersion, User
from ..ratelimit import check_rate_limit
from ..run_snapshot import node_outputs_snapshot
from ..run_snapshot import output_preview as build_output_preview
from ..run_snapshot import request_params_snapshot
from ..runner import build_engine, build_flow_model, record_run
from ..runlog import build_snapshot
from ..security import verify_password
from ..services.change_log import record_change
from ..share import (
    hash_access_code,
    hash_token,
    is_expired,
    now_utc,
    revoke_flow_share,
    sanitize_for_share,
)
from .deps import can_access, check_trigger_body, get_current_user, get_owned_or_404

router = APIRouter(prefix="/share", tags=["share"])
admin_router = APIRouter(prefix="/api/shares", tags=["shares"])

# Run35-B：分享运行限流——每 token 每分钟最多 10 次（内存滑动窗口/Redis 双通道）
_SHARE_RUN_RATE_LIMIT = 10

# Run37-A：分享导出（csv/xlsx）与开放端口共用同一行数上限（config 可配，默认 1 万行），
# 超限只导前 N 行并走同一组响应头提示（X-DataSail-Truncated 等）
_MAX_EXPORT_ROWS = settings.max_stream_rows


def _stream_rows(records: list) -> tuple[list, bool]:
    """导出截断保护：超 _MAX_EXPORT_ROWS 只回前 N 行。0 = 不限。返回 (rows, truncated)。"""
    limit = _MAX_EXPORT_ROWS
    if limit <= 0 or len(records) <= limit:
        return records, False
    return records[:limit], True


def _check_share_password(share: FlowShare, password: Any) -> None:
    """Run52-C 密码闸门（公开端点共用语义）：

    - 未设密码 → 直接放行（行为不变）；
    - 设了密码且未带/非字符串 → 403 + {"code": "password_required"}（前端据此渲染密码门；
      用 403 而非 401 区分「需要密码」与「密码错误」，避免泄露链接有效性语义）；
    - 密码错误 → 401（detail=密码错误，不计数）。
    """
    if not share.password_hash:
        return
    if not isinstance(password, str) or not password:
        raise HTTPException(status_code=403, detail={"code": "password_required"})
    if not verify_password(password, share.password_hash):
        raise HTTPException(status_code=401, detail="密码错误")


@router.get("/{token}")
def view_shared_flow(
    token: str,
    request: Request,
    code: str | None = None,
    db: Session = Depends(get_db),
):
    """公开只读分享视图（不鉴权）。Run30-E 访问码保护：

    - 未设访问码 → 行为不变（直接返回脱敏流程视图，view_count +1）；
    - 设了访问码且未带 code → 200 + {"need_code": true, "token_prefix"}（不计数，
      用 200 而非 401 让公开页能把「需要输码」当正常状态渲染，避免泄露链接有效性语义）；
    - 设了访问码且 code 错误 → 401（detail="访问码错误"，不计数）；
    - code 正确 → 正常返回脱敏流程视图（view_count +1，统计仅计成功查看）。

    Run52-C 密码保护（在访问码闸门之前，密码是链接的「锁」、访问码是次级闸门）：
    - 未设密码 → 行为不变；设了密码且未带 X-Share-Password 头 → 403
      {"code": "password_required"}（前端引导输密码，不计数）；
    - 密码错误 → 401（detail="密码错误"，不计数）；密码正确 → 继续访问码闸门。
    """
    share = db.query(FlowShare).filter(FlowShare.token_hash == hash_token(token)).first()
    if share is None or is_expired(share.expires_at):
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    flow = db.get(Flow, share.flow_id)
    # H6：软删除的流程分享按 404 处理（与「不存在/已归档」同一语义）
    if flow is None or flow.archived or flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    # Run52-C 密码闸门：先验密码、再验访问码、最后计数（密码是链接的锁，未解锁不计数）
    _check_share_password(share, request.headers.get("X-Share-Password"))
    # Run30-E 访问码闸门：先验码、再计数（与 Run29-D「成功查看才 +1」语义一致）
    if share.access_code_hash:
        if not code:
            return {"need_code": True, "token_prefix": share.token_prefix}
        if hash_access_code(code.strip()) != share.access_code_hash:
            raise HTTPException(status_code=401, detail="访问码错误")
    dsl, warnings = sanitize_for_share(flow.dsl)
    # Run29-D 访问统计：校验全部通过后 +1（404/过期/归档/未输码/错码均不计数）
    share.view_count = (share.view_count or 0) + 1
    # Run37-D 最后访问时间：与 view_count 同一时刻更新（同一「成功查看」口径）
    share.last_viewed_at = now_utc()
    db.commit()
    return {
        "name": flow.name,
        "description": flow.description,
        "dsl": dsl,
        "current_version": flow.current_version,
        "warnings": warnings,
        # Run35-B：start 节点参数声明列表（{name,type,description,default,required}），
        # 前端据此渲染参数表单；无参数流程为空列表（前端直接显示运行按钮）
        "params": _start_params(dsl),
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        "view_count": share.view_count,
        "last_viewed_at": share.last_viewed_at.isoformat() if share.last_viewed_at else None,
    }


@router.post("/{token}/verify")
def verify_share_password(
    token: str,
    body: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
):
    """公开密码校验（Run52-C，不鉴权）：{password} → 通过 {ok:true}；错误 401；无效/过期 → 404。

    仅做「解锁」校验：不计数、不返回任何流程内容。校验通过后的查看/运行请求
    仍需携带密码（GET 走 X-Share-Password 头、run 走 body.password）——密码只存于
    前端内存态（页面刷新需重输），绝不明文落 URL/库/日志。设了密码但 password
    缺省/非字符串 → 403 {"code": "password_required"}（与 GET 同一语义）。
    """
    share, _flow = _validate_share_token(db, token)
    password = body.get("password") if isinstance(body, dict) else None
    _check_share_password(share, password)
    return {"ok": True}


def _start_params(dsl: dict) -> list[dict]:
    """start 节点参数声明列表（与开放端口 openapi 生成同一口径）。"""
    for n in dsl.get("nodes", []):
        if n.get("type") == "start":
            return list(n.get("config", {}).get("params", []))
    return []


def _remaining_days(expires_at: datetime | None) -> int:
    """距过期剩余整天数（向上取整）：36 小时后过期 → 2 天；无过期时间 → -1。"""
    if expires_at is None:
        return -1
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    seconds = (expires_at - now_utc()).total_seconds()
    if seconds <= 0:
        return 0
    return math.ceil(seconds / 86400)


def _like_pattern(s: str) -> str:
    """LIKE 模糊模式：转义通配符 %/_ 与转义符本身（escape='\\\\'），按字面量匹配。

    Run51-B：与 files.py / runs.py / notifications.py 同款实现——关键词含
    %/_/\\\\ 时按字面匹配，防通配符注入（搜「100%」不会退化成匹配全部）。
    """
    escaped = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Run51-B：分享列表排序白名单（sort 参数），非法值由 FastAPI Literal 校验返回 422
_SHARE_SORT_COLUMNS: dict[str, Any] = {
    "expires_at": FlowShare.expires_at,
    "view_count": FlowShare.view_count,
    "created_at": FlowShare.created_at,
}


def _shares_order_by(sort: str | None, order: str | None) -> tuple[Any, ...]:
    """sort/order → ORDER BY 表达式。默认 expires_at asc（最紧迫在前，无参行为不变）。"""
    col = _SHARE_SORT_COLUMNS[sort or "expires_at"]
    return (col.desc() if order == "desc" else col.asc(),)


@admin_router.get("")
def list_my_shares(
    keyword: str | None = Query(
        default=None,
        max_length=128,
        description="Run51-B 流程名 LIKE 子串匹配（%/_/\\\\ 转义按字面量；空串/纯空白等同不传）",
    ),
    sort: Literal["expires_at", "view_count", "created_at"] | None = Query(
        default=None,
        description="Run51-B 排序字段白名单：expires_at / view_count / created_at（默认 expires_at）",
    ),
    order: Literal["asc", "desc"] | None = Query(
        default=None,
        description="Run51-B 排序方向：asc / desc（默认 asc）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """分享一览：仅本人创建、流程未归档/未删除；按到期时间升序（最紧迫在前）。

    Run51-B：keyword 按流程名 ILIKE 子串过滤（%/_/\\\\ 转义按字面量，防通配符注入），
    sort/order 三键排序（expires_at / view_count / created_at，默认 expires_at asc）——
    无参请求行为与原固定 expires_at.asc() 完全一致。
    Run54-E：已过期分享不再过滤隐藏——原样返回 remaining_days=0（前端橙色「已过期」
    高亮 + 可勾选批量撤销/一键清理；公开链接仍 404，仅治理入口可见）。
    """
    q = (
        db.query(FlowShare)
        .join(Flow, Flow.id == FlowShare.flow_id)
        .filter(FlowShare.created_by == user.id)
        .filter(Flow.archived.is_(False))
        # H6：软删除流程的分享不出现在一览（分享视图已按 404 处理）
        .filter(Flow.deleted_at.is_(None))
    )
    if keyword is not None and keyword.strip():
        q = q.filter(Flow.name.ilike(_like_pattern(keyword.strip()), escape="\\"))
    shares = q.order_by(*_shares_order_by(sort, order)).all()
    items = []
    for s in shares:
        items.append({
            "flow_id": s.flow_id,
            "flow_name": s.flow.name,
            "token_prefix": s.token_prefix,
            "expires_at": s.expires_at.isoformat() if s.expires_at else None,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "remaining_days": _remaining_days(s.expires_at),
            "view_count": s.view_count or 0,
            # Run37-D 最后访问时间：NULL = 从未被成功查看（前端显示「—」）
            "last_viewed_at": s.last_viewed_at.isoformat() if s.last_viewed_at else None,
            # Run30-E 访问码保护：是否已设置访问码（不回传 hash/明文，仅布尔）
            "has_access_code": s.access_code_hash is not None,
            # Run52-C 密码保护：是否已设置访问密码（不回传 hash/明文，仅布尔）
            "has_password": s.password_hash is not None,
        })
    return items


@admin_router.post("/cleanup-expired")
def cleanup_expired_shares(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量清理当前用户的全部过期分享（Run37-D）。

    删除 created_by=当前用户 且 已过期的分享记录（与 list 的过滤口径一致：
    is_expired 处理 SQLite naive datetime），并落一条 share_cleanup 审计
    （deleted 条数 + 操作者/IP，deleted=0 也留痕）。已归档/软删除流程的
    过期分享同样在删除范围（其公开链接本就 404，属待清理残留）。
    长期有效（expires_at=None）与未过期分享不受影响。
    """
    from ..audit import RESOURCE_FLOW_SHARE, write_audit

    candidates = (
        db.query(FlowShare)
        .filter(FlowShare.created_by == user.id)
        .filter(FlowShare.expires_at.is_not(None))
        .all()
    )
    expired = [s for s in candidates if is_expired(s.expires_at)]
    for s in expired:
        db.delete(s)
    write_audit(
        db,
        user,
        "share_cleanup",
        RESOURCE_FLOW_SHARE,
        None,
        {"deleted": len(expired)},
        ip=client_ip(request),
    )
    db.commit()
    return {"deleted": len(expired)}


class BatchShareRevokeBody(BaseModel):
    """Run54-E 批量撤销请求体：ids 为流程 id 数组（非空 ≤100），同请求重复 id 只处理一次。"""

    ids: list[int]


@admin_router.post("/batch-revoke")
def batch_revoke_shares(
    body: BatchShareRevokeBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量撤销分享（Run54-E）：按流程 id 逐条撤销，越权/不存在不整体失败。

    - ids 为流程 id（与 DELETE /api/shares/{flow_id} 同一标识，前端多选行即列表 flow_id），
      非空 ≤100（空/超限 422）；同请求重复 id 只处理一次（同 Run53-B batch-download 去重语义）；
    - 逐条归属校验：流程不存在 → skipped(not_found)、他人流程 → skipped(forbidden)、
      流程存在但无分享 → skipped(no_share)——批量场景不抛 404（否则一条越权毁掉整批），
      与 batch-download / batch-delete 的 skipped 语义一致；
    - 至少撤销 1 条 → 200 {revoked, skipped}；全部被跳过 → 404 带 detail
      （审计仍落一行 count=0 留痕，同 batch-download 全跳过语义）；
    - 审计一行 action=share_revoke_batch / resource=flow_share，detail 记
      count/skipped/flow_ids（仅 ID 级信息，不落 token/前缀等分享凭证）。
    """
    if not body.ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    if len(body.ids) > 100:
        raise HTTPException(status_code=422, detail="一次最多撤销 100 条分享")
    seen: set[int] = set()
    revoked: list[int] = []
    skipped: list[dict[str, Any]] = []
    for flow_id in body.ids:
        if flow_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(flow_id)
        flow = db.get(Flow, flow_id)
        if flow is None:
            skipped.append({"flow_id": flow_id, "reason": "not_found"})
            continue
        if not can_access(user, flow):
            skipped.append({"flow_id": flow_id, "reason": "forbidden"})
            continue
        if flow.share is None:
            skipped.append({"flow_id": flow_id, "reason": "no_share"})
            continue
        db.delete(flow.share)
        revoked.append(flow_id)
    write_audit(
        db,
        user,
        "share_revoke_batch",
        RESOURCE_FLOW_SHARE,
        None,
        {"count": len(revoked), "skipped": len(skipped), "flow_ids": revoked},
        ip=client_ip(request),
    )
    db.commit()
    if not revoked:
        raise HTTPException(
            status_code=404,
            detail="没有可撤销的分享（所选流程均不存在、无权访问或没有分享）",
        )
    return {"revoked": len(revoked), "skipped": skipped}


@admin_router.delete("/{flow_id}", status_code=204)
def revoke_share(
    flow_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """撤销指定流程的分享：token 立即失效（幂等，无分享也返回 204）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    revoke_flow_share(db, flow, user, client_ip(request))


# ============ Run35-B：分享链接参数化运行 ============

def _validate_share_token(db: Session, token: str) -> tuple[FlowShare, Flow]:
    """token → (share, flow)。无效/过期/归档/软删除 → 404（与 GET /{token} 同一语义）。"""
    share = db.query(FlowShare).filter(FlowShare.token_hash == hash_token(token)).first()
    if share is None or is_expired(share.expires_at):
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    flow = db.get(Flow, share.flow_id)
    # H6：软删除的流程分享按 404 处理（与「不存在/已归档」同一语义）
    if flow is None or flow.archived or flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    return share, flow


def _check_share_access_code(share: FlowShare, code: Any) -> None:
    """访问码闸门（复用 GET /{token} 语义）：设了码且未带/带错 → 401。"""
    if share.access_code_hash and hash_access_code((code or "").strip()) != share.access_code_hash:
        raise HTTPException(status_code=401, detail="访问码错误")


def _extract_records(output: Any) -> tuple[list | None, bool]:
    """从流程输出中提取记录列表，兼容两种形状：裸 list，或输出节点的 {records, count}。"""
    if isinstance(output, list):
        return output, False
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return output["records"], True
    return None, False


def _audit_share_run(
    db: Session,
    request: Request,
    share: FlowShare,
    flow: Flow,
    version: str,
    *,
    status: str,
    duration_ms: int,
) -> None:
    """分享运行审计（kind=share_run，resource=flow_share 记录）：IP/流程/版本/状态/耗时。

    限流已把单 token 频率压在 10 次/分钟以内，逐条写审计不会撑表（与开放端口
    高频轮询场景不同，无需节流）。detail 只记状态/耗时/版本，不落参数与输出。
    独立 commit：record_run 已自行提交，路由层审计在返回/抛出后需自行落库。
    """
    write_audit(
        db,
        None,
        "share_run",
        RESOURCE_FLOW_SHARE,
        share.id,
        {
            "flow_id": flow.id,
            "version": version,
            "status": status,
            "duration_ms": duration_ms,
        },
        ip=client_ip(request),
    )
    db.commit()


@router.post("/{token}/run")
def run_shared_flow(
    token: str,
    body: dict[str, Any],
    request: Request,
    db: Session = Depends(get_db),
    fmt: str | None = Query(default=None, alias="format", description="Run37-A 导出格式：csv / xlsx（缺省返回 JSON 结果）"),
):
    """公开分享运行（Run35-B，不鉴权）：凭分享链接执行已发布版本，填参数 → 出结果表。

    请求体 {code?, password?, params}：code 为访问码（设了码的分享必带，语义同 GET 的 ?code=）；
    password 为访问密码（Run52-C：设了密码的分享必带，语义同 GET 的 X-Share-Password 头——
    密码只经请求体传输，绝不明文落 URL/日志）；params 为流程参数（键=start 节点参数名，值为 JSON 类型值）。

    Run37-A 导出：?format=csv|xlsx 时成功路径返回下载文件（CSV utf-8-sig BOM / xlsx 单
    sheet 表头加粗），文件名 flow_{flow_id}_{run_id}.{ext}，响应头带 X-DataSail-Run-Id；
    超 max_stream_rows 截断 + X-DataSail-Truncated 提示；token/访问码/限流/发布校验
    与 JSON 路径完全一致，分享页导出按钮直接复用本端点。

    校验与执行链（复用现有语义）：
    - token 有效性/有效期/归档 → 404（与 GET /{token} 同一段校验逻辑）；
    - 访问密码 → 未带 403 {code: password_required} / 错误 401（Run52-C，先于访问码）；
    - 访问码 → 401（同 GET /{token}）；
    - 限流：每 token 每分钟 10 次（内存滑动窗口/Redis 双通道）→ 429；
    - 取「已发布版本」（flow.current_version 对应 FlowVersion 行）执行——不是
      当前草稿，分享看到什么就运行什么；执行链复用开放端口口径：
      build_flow_model（sqlguard 只读校验）→ acquire_flow_run 互斥（占用中 429）
      → build_engine（user=None 全量数据源，同开放端口/定时任务）→ engine.run
      （{{param}} 渲染为 :name 绑定占位符，SQL 注入免疫）；
    - 执行记录落 flow_runs（source=share，监控页可查/可取消）。

    响应仅返回 {output 记录列表, count, duration_ms, warnings, error}——不返回
    DSL/节点中间输出/数据源信息，保持只读分享语义（无导出/下载/复制 DSL 入口）。
    """
    t0 = time.perf_counter()
    # P3 DoS 防护：公开触发端点请求体上限（与开放端口同一语义）
    check_trigger_body(request, body)
    params = body.get("params") if isinstance(body, dict) else None
    code = body.get("code") if isinstance(body, dict) else None
    password = body.get("password") if isinstance(body, dict) else None
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise HTTPException(status_code=422, detail="params 必须是 JSON 对象")
    if code is not None and not isinstance(code, str):
        raise HTTPException(status_code=422, detail="code 必须是字符串")
    if password is not None and not isinstance(password, str):
        raise HTTPException(status_code=422, detail="password 必须是字符串")
    if fmt not in (None, "csv", "xlsx"):
        raise HTTPException(status_code=422, detail="format 仅支持 csv / xlsx")

    share, flow = _validate_share_token(db, token)
    # Run52-C 密码闸门：先密码、后访问码（与 GET /{token} 同一顺序）
    _check_share_password(share, password)
    _check_share_access_code(share, code)
    # 限流：校验通过后扣额度（无效 token 不占额度，与开放端口 key 校验同序）
    allowed, _ = check_rate_limit(f"share:{share.token_hash[:16]}", _SHARE_RUN_RATE_LIMIT)
    if not allowed:
        raise HTTPException(status_code=429, detail="请求过于频繁，触发限流")

    # 取已发布版本执行（分享语义：分享看到什么就运行什么，不随草稿漂移）
    version = flow.current_version
    if not version:
        raise HTTPException(status_code=409, detail="该流程尚未发布，无法运行")
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == version)
        .first()
    )
    if version_row is None:
        raise HTTPException(status_code=409, detail="已发布版本不存在，请重新发布")
    try:
        f = build_flow_model(flow.id, flow.name, version_row.dsl)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc

    # U2 同流程并发互斥 + L2 可取消运行生命周期（与开放端口/Webhook 同一套）
    from .. import cancellation
    from ..runner import acquire_flow_run, build_cancel_check, release_flow_run, settle_run, start_run

    if not acquire_flow_run(flow.id):
        raise HTTPException(status_code=429, detail="该流程正在运行中，请稍后再试")
    run = start_run(
        db,
        flow_id=flow.id,
        version=version,
        source="share",
        params_keys=list(params.keys()),
        params=params,
    )
    cancellation.register(run.id)
    try:
        try:
            engine = build_engine(db, cancel_check=build_cancel_check(run.id))
            result = engine.run(f, params)
        finally:
            release_flow_run(flow.id)
    finally:
        cancellation.finish(run.id)

    duration_ms = result.duration_ms
    error = result.error
    node_outputs = node_outputs_snapshot(result) if not result.cancelled else None
    snapshot = build_snapshot(result.output) if not error else None
    if settle_run(db, run, error=bool(error), cancelled=result.cancelled):
        error = error if result.cancelled and error else "运行已取消"
        result.cancelled = True
    if error:
        if result.cancelled:
            # L2：运行被监控页取消——落终态 cancelled，503 提示（调用方按限流节奏重试）
            record_run(
                db,
                run=run,
                flow_id=flow.id,
                version=version,
                source="share",
                status="cancelled",
                duration_ms=duration_ms,
                error=error,
                params_keys=list(params.keys()),
                params=params,
            )
            _audit_share_run(db, request, share, flow, version, status="cancelled", duration_ms=duration_ms)
            raise HTTPException(status_code=503, detail=error)
        # 执行失败（SQL 报错/参数缺失等）：400 + detail（错误详情在 flow_runs 可查）
        record_run(
            db,
            run=run,
            flow_id=flow.id,
            version=version,
            source="share",
            status="error",
            duration_ms=duration_ms,
            error=error,
            params_keys=list(params.keys()),
            params=params,
            node_outputs=node_outputs,
            node_sqls=getattr(result, "node_sqls", None) or None,
            request_params_masked=request_params_snapshot(params),
        )
        _audit_share_run(db, request, share, flow, version, status="error", duration_ms=duration_ms)
        raise HTTPException(status_code=400, detail=error)

    records, _wrapped = _extract_records(result.output)
    count = len(records) if records is not None else 0
    # W1：SQL 节点结果被 max_rows 截断 → 警告文案随响应透出（不入节点信息）
    warnings = [
        f"节点 {nid}: {df.warning}"
        for nid, df in sorted(result.node_outputs.items())
        if df.truncated
    ]
    record_run(
        db,
        run=run,
        flow_id=flow.id,
        version=version,
        source="share",
        status="ok",
        duration_ms=duration_ms,
        row_count=count,
        params_keys=list(params.keys()),
        params=params,
        output=result.output,
        node_outputs=node_outputs,
        node_sqls=getattr(result, "node_sqls", None) or None,
        request_params_masked=request_params_snapshot(params),
        output_preview=build_output_preview(result.output),
        result_snapshot=snapshot,
    )
    _audit_share_run(db, request, share, flow, version, status="success", duration_ms=duration_ms)
    # P2-E：分享运行也记改动记录（§6 runs/share 也记）；匿名动作 actor=None →
    # actor_id 落 0 哨兵，摘要按「有人」展示；org_id 显式取流程归属。
    record_change(
        db, actor=None, entity=flow, action="run", entity_type="flow",
        summary=f"有人经分享链接运行了 流程《{flow.name}》（版本 {version}）",
        org_id=getattr(flow, "org_id", None),
    )
    db.commit()
    # Run37-A 导出：format=csv|xlsx 且输出为记录列表 → 返回下载文件（校验/执行/审计与
    # JSON 路径完全一致；非表格输出忽略 format，回退标准 JSON 响应，与开放端口同语义）
    if fmt and records is not None:
        total = len(records)
        rows, truncated = _stream_rows(records)
        headers = {
            "Content-Disposition": f'attachment; filename="flow_{flow.id}_{run.id}.{fmt}"',
            "X-DataSail-Run-Id": str(run.id),
        }
        if truncated:
            headers["X-DataSail-Total"] = str(total)
            headers["X-DataSail-Truncated"] = "true"
            headers["X-DataSail-Truncated-At"] = str(_MAX_EXPORT_ROWS)
        if fmt == "csv":
            return Response(
                content="\ufeff" + records_to_csv(rows),
                media_type="text/csv; charset=utf-8",
                headers=headers,
            )
        return Response(
            content=records_to_xlsx(rows),
            media_type=XLSX_MEDIA_TYPE,
            headers=headers,
        )
    return {
        "output": records if records is not None else result.output,
        "count": count,
        "duration_ms": duration_ms,
        "warnings": warnings,
        "error": None,
    }
