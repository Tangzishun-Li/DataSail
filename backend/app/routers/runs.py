"""运行历史：开放端口调用 / 试运行记录查询（二期「运行监控」第一块）+ 两次运行结果对比（D2）。

W5：列表接口增加 flow_name（导出 CSV 需要流程名）与 days 窗口参数
（近 N 天，Asia/Shanghai 自然日含今天，与 /api/stats/overview 口径一致）。

Run28-E：列表接口新增 q 关键词——error 文本 / 流程名 ILIKE 模糊匹配
（大小写不敏感，% _ 转义按字面量，与 flow_id/source/status/days 叠加）。

Run31-C：列表接口新增 sort + order 参数——sort 白名单 id / duration_ms /
row_count / status / created_at / flow_name（默认 id），order ∈ {asc, desc}（默认 desc），
非法值 422；duration_ms/row_count 为 NULL 时排最后（见 _runs_order_by）。

I4：单次运行结果导出（GET /api/runs/{run_id}/export?format=csv|json|xlsx）——
快照 complete 导全部行，否则导预览行 + meta 截断标记（供 UI 提示「结果过大仅导出预览」）。
Run37-A：新增 xlsx（openpyxl 单 sheet、表头加粗，单元格口径与 CSV 一致）。

L5/X1：运行历史一键重跑（POST /api/runs/{run_id}/rerun）——复用该运行存储的
入参快照（FlowRun.params，历史数据回退脱敏快照），以「当时版本」重新执行：
存储的 version 非空且流程仍发布该版本 → 用该版本 DSL 完整复现当时执行；
否则回退最新已发布版本（source='rerun'），流程已删除/未发布分别 409/400，
返回新运行对象。Run28-C：可选 body {params: dict|null}——显式传 JSON 对象
覆盖入参快照（非法非对象 422），null/缺省保持原快照语义，返回体不变。
"""
from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import Text, case, cast, func, literal, or_, select
from sqlalchemy.orm import Session, contains_eager, defer, load_only

from ..audit import client_ip, write_audit
from ..db import get_db
from ..export import XLSX_MEDIA_TYPE, snapshot_to_xlsx
from ..models import ApiKey, Flow, FlowRun, FlowTestCase, FlowVersion, User
from ..runlog import compare_snapshots
from ..runner import build_engine, build_flow_model, record_run, row_count
from ..run_snapshot import output_preview as build_output_preview
from ..run_snapshot import request_params_snapshot
from ..services.change_log import record_change
from ..services.run_queries import node_failure_flags, node_metadata, run_window, visible_runs
from .deps import get_current_user, get_owned_or_404
from .testcases import _row as testcase_row

router = APIRouter(prefix="/api/runs", tags=["runs"])

logger = logging.getLogger(__name__)


class CleanupBody(BaseModel):
    """批量清理运行历史：保留最近 keep_recent 条（默认 100），删除其余。

    flow_id 限定单个流程；before 限定只删除早于该时刻的记录
    （ISO 8601，带时区按 UTC 归一，naive 视为 UTC——DB 列口径）。
    """

    flow_id: int | None = None
    before: datetime | None = None
    keep_recent: int = Field(default=100, ge=0, le=100000)


class RunDeleteFilter(BaseModel):
    """Run27-B 条件清理筛选：status 精确匹配；older_than_days = 早于 N 天
    （UTC naive 口径，与 created_at 列一致）。两者可组合，均可省略。"""

    status: str | None = None
    older_than_days: int | None = Field(default=None, ge=1, le=3650)


class BatchRunDeleteBody(BaseModel):
    """Run27-B 批量删除运行历史：ids 与 filter 二选一。

    - ids：逐条校验归属（管理员全量 / 普通用户仅自己流程），越权或不存在跳过；
    - filter：按状态 / 早于 N 天筛选后删除，普通用户仅作用自己流程的运行。
    """

    ids: list[int] | None = None
    filter: RunDeleteFilter | None = None


class RerunBody(BaseModel):
    """Run28-C 重跑入参覆盖：可选 body {params: dict | null}。

    - 显式传 JSON 对象 → 覆盖该运行存储的入参快照执行（非法非对象由 Pydantic 422 拦截）；
    - null / 缺省（不传 body）→ 保持 X1 原快照语义（复用该运行存储的入参快照）。
    """

    params: dict | None = None
    expected_version: str | None = Field(default=None, max_length=16)


def _row(r: FlowRun, flow_name: str | None = None, *, has_snapshot: bool | None = None) -> dict:
    return {
        "id": r.id,
        "flow_id": r.flow_id,
        "flow_name": flow_name if flow_name is not None else (r.flow.name if r.flow else ""),
        "version": r.version,
        "api_key_id": r.api_key_id,
        "source": r.source,
        "status": r.status,
        "duration_ms": r.duration_ms,
        "error": r.error,
        "row_count": r.row_count,
        "params_keys": r.params_keys or [],
        "has_snapshot": (r.result_snapshot is not None) if has_snapshot is None else has_snapshot,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _has_snapshot():
    # SQLAlchemy 的 JSON 默认把 None 存为 JSON null，旧记录也可能为 SQL NULL。
    # 直接 IS NOT NULL 会误报快照可用。这里只返回布尔值，不把整张结果表传回 Python。
    return func.coalesce(cast(FlowRun.result_snapshot, Text) != "null", False)


def _history_rows(query) -> list[dict]:
    rows = query.options(load_only(
        FlowRun.id, FlowRun.flow_id, FlowRun.version, FlowRun.api_key_id, FlowRun.source,
        FlowRun.status, FlowRun.duration_ms, FlowRun.error, FlowRun.row_count,
        FlowRun.params_keys, FlowRun.created_at,
    )).add_columns(func.coalesce(Flow.name, ""), _has_snapshot())
    return [_row(r, name, has_snapshot=present) for r, name, present in rows]


def _like_pattern(s: str) -> str:
    """ILIKE 模糊模式：转义 LIKE 通配符 % _ 与转义符本身（escape='\\'），按字面量匹配。"""
    escaped = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Run31-C：运行历史列表排序白名单（sort 参数），非法值由 FastAPI Literal 校验返回 422
_SORT_COLUMNS: dict[str, Any] = {
    "id": FlowRun.id,
    "duration_ms": FlowRun.duration_ms,
    "row_count": FlowRun.row_count,
    "status": FlowRun.status,
    "created_at": FlowRun.created_at,
    "flow_name": Flow.name,
}


def _runs_order_by(sort: str | None, order: str | None) -> tuple[Any, ...]:
    """sort/order → ORDER BY 表达式。默认 id desc 保持原行为。

    duration_ms / row_count 为 NULL 时兜底排最后：case 表达式先按
    「是否 NULL」升序（非 NULL=0 在前，NULL=1 在后），再按列值排序，
    SQLite 在 asc/desc 两个方向行为一致（NULL 始终最后）。
    """
    def direction(column):
        return column.asc() if order == "asc" else column.desc()

    col = _SORT_COLUMNS[sort or "id"]
    expr = direction(col)
    # 追加唯一键使相同名称、时间和状态的记录翻页顺序稳定。
    if sort == "flow_name":
        return expr, direction(Flow.id), direction(FlowRun.id)
    if col is FlowRun.duration_ms or col is FlowRun.row_count:
        return case((col.is_(None), 1), else_=0).asc(), expr, direction(FlowRun.id)
    return (expr,) if col is FlowRun.id else (expr, direction(FlowRun.id))


def _run_query(db: Session, user: User, run_id: int):
    return visible_runs(db, user).filter(FlowRun.id == run_id).options(
        contains_eager(FlowRun.flow).load_only(
            Flow.id, Flow.name, Flow.owner_id, Flow.org_id, Flow.current_version, Flow.deleted_at,
        )
    )


def _get_visible_run(db: Session, user: User, run_id: int, *columns) -> FlowRun:
    query = _run_query(db, user, run_id)
    if columns:
        query = query.options(load_only(FlowRun.id, FlowRun.flow_id, *columns))
    r = query.first()
    if not r:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return r


def _deletion_rows(db: Session):
    """仅加载归属判断和审计所需的字段。保留不存在与无权限的区分，由调用方逐条判断。"""
    return db.query(FlowRun).outerjoin(Flow, Flow.id == FlowRun.flow_id).options(
        load_only(FlowRun.id, FlowRun.flow_id, FlowRun.source, FlowRun.status),
        contains_eager(FlowRun.flow).load_only(Flow.id, Flow.name, Flow.owner_id, Flow.org_id),
    )


def _get_owned_run_or_403(db: Session, user: User, run_id: int) -> FlowRun:
    """删除用校验：不存在 404；他人流程的运行 403（写操作明确拒绝，与读接口
    的「统一 404 不泄露存在性」区分，便于前端提示无权删除）。"""
    r = _deletion_rows(db).filter(FlowRun.id == run_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if not user.is_admin:
        if r.flow_id is None:
            raise HTTPException(status_code=403, detail="无权删除该运行记录")
        flow = r.flow
        if not flow or flow.owner_id != user.id:
            raise HTTPException(status_code=403, detail="无权删除该运行记录")
    return r


def _to_utc_naive(dt: datetime) -> datetime:
    """ISO 时间统一转 UTC naive（DB 列口径）：带时区转 UTC 后去 tz，naive 按 UTC 处理。"""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@router.get("")
def list_runs(
    flow_id: int | None = Query(default=None, description="只看某个流程"),
    schedule_id: int | None = Query(default=None, description="只看某个定时任务（Run22-E：source=schedule 且 schedule_id 精确匹配）"),
    api_key_id: int | None = Query(
        default=None,
        description="Run51-C：只看某 API Key 的开放端口调用（api_key_id 非空即 Key 鉴权的 open 运行；"
        "归属校验——非本人 Key 404 防越权枚举，沿用 get_owned_or_404；传此参数不强制 source）",
    ),
    source: str | None = Query(default=None, description="open / debug / schedule / webhook / rerun / share"),
    status: str | None = Query(default=None, description="ok / error / rate_limited / running / cancelled"),
    days: int | None = Query(
        default=None, description="近 1 到 90 天，按上海自然日含今天。指定起止日期时忽略。"
    ),
    q: str | None = Query(
        default=None,
        max_length=128,
        description="Run28-E 关键词：error 文本或流程名 ILIKE 模糊匹配（%q%，大小写不敏感；"
        "% / _ / \\ 自动转义按字面量匹配；空串/纯空白等同不传）",
    ),
    sort: Literal["id", "duration_ms", "row_count", "status", "created_at", "flow_name"] | None = Query(
        default=None,
        description="排序字段：id / duration_ms / row_count / status / created_at / flow_name（默认 id）",
    ),
    order: Literal["asc", "desc"] | None = Query(
        default=None,
        description="Run31-C 排序方向：asc / desc（默认 desc）",
    ),
    node_label: str | None = Query(
        default=None,
        max_length=128,
        description="Run58-D 节点钻取：只看某节点 label 失败（status=error）的运行——"
        "限制 status∈error/rate_limited 且 node_outputs 内某节点 label(按流程当前 DSL 解析，"
        "节点已删/改名退回 node_id)的 status=error 才命中；与 flow_id/source/status/days/q 全部 AND 叠加",
    ),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = None,
    end_date: str | None = None,
):
    """分页列出可见运行。自定义起止日为上海日期 YYYY-MM-DD，含首尾最多 90 天。"""
    # 与 stats 一致：join 一次取出流程名，避免逐行懒加载（N+1）
    query = visible_runs(db, user)
    if flow_id is not None:
        query = query.filter(FlowRun.flow_id == flow_id)
    # Run22-E：调度运行历史下钻——schedule_id 全局唯一，即便调用方未传 source
    # 也强制 source=schedule（FlowRun.schedule_id 仅该来源非空，防御性双条件）
    if schedule_id is not None:
        query = query.filter(FlowRun.source == "schedule", FlowRun.schedule_id == schedule_id)
    # Run51-C：按 API Key 过滤——归属校验复用 get_owned_or_404（管理员全量、普通用户
    # 仅本人 Key，不存在/越权统一 404 不泄露存在性）；api_key_id 非空即 Key 鉴权的
    # open 运行（debug/schedule/webhook 恒为 NULL），故传 api_key_id 时无需强制
    # source，直接过滤 FlowRun.api_key_id 即可。Key 被删除后其旧运行仍保留在历史
    # 中（无级联清理，全量列表可见），但无法再按该 id 过滤（Key 行已不存在 → 404），
    # 与 /api/apikeys/{key_id}/runs 语义一致。
    if api_key_id is not None:
        get_owned_or_404(db, ApiKey, api_key_id, user)
        query = query.filter(FlowRun.api_key_id == api_key_id)
    if source:
        query = query.filter(FlowRun.source == source)
    if status:
        query = query.filter(FlowRun.status == status)
    if days is not None or start_date is not None or end_date is not None:
        _, _, query = run_window(query, days, start_date, end_date)
    # Run28-E：关键词——error 文本或流程名 ILIKE 模糊匹配（%q%，大小写不敏感），
    # 与 flow_id/source/status/days 全部 AND 叠加；空串/纯空白等同不传。
    if q is not None and q.strip():
        kw = _like_pattern(q.strip())
        query = query.filter(
            or_(FlowRun.error.ilike(kw, escape="\\"), Flow.name.ilike(kw, escape="\\"))
        )
    # Run58-D：节点钻取——node_label 非空时只保留「该节点 label 失败」的运行：
    #   ① 运行本身须为失败运行（status ∈ error/rate_limited，与 node-failures
    #      聚合口径一致；stats.node-failures 只扫 status='error'，此处放开到
    #      rate_limited 供「限流运行内节点失败」一并钻取）；无 node_outputs
    #      （M4 之前老记录）无法判定节点维度 → 自然排除；
    #   ② 节点 label 按流程当前 DSL 解析（node_id → label），节点已删除/改名
    #      （不在当前 DSL）退回 node_id 精确匹配——与 stats.py 完全同口径；
    #   ③ node_outputs 条目兼容 M4 前后两种形态：M4 后为完整摘要
    #      {status, error, schema, records, ...}，M4 前/降级形态可能只有
    #      {schema, records, row_count} 无 status（视为未失败，不命中）；
    #      非 dict 条目 / __records_dropped__ 等顶层标记键跳过。
    #   数据库只返回失败节点编号，再按当前流程的名称匹配，最后计算分页。
    if node_label is not None and node_label.strip():
        nl = node_label.strip()
        query = query.filter(
            FlowRun.status.in_(["error", "rate_limited"]),
            FlowRun.node_outputs.isnot(None),
        )
        # 失败运行的节点输出可能很大。逐批扫描匹配，只缓存本页 id，仍返回精确总数。
        dsl_cache = node_metadata(db, query)
        candidates = query.order_by(*_runs_order_by(sort, order))
        page_ids: list[int] = []
        total = 0
        for run_id, fid, nodes in node_failure_flags(db, candidates, errors_only=True):
            meta = dsl_cache.get(fid, {})
            if any(meta.get(nid, (nid, ""))[0] == nl for nid in nodes):
                if offset <= total < offset + limit:
                    page_ids.append(run_id)
                total += 1
        if not page_ids:
            return {"items": [], "total": total}
        page = _history_rows(query.filter(FlowRun.id.in_(page_ids)))
        by_id = {row["id"]: row for row in page}
        return {"items": [by_id[i] for i in page_ids if i in by_id], "total": total}
    total = query.with_entities(func.count(FlowRun.id)).scalar()
    page = query.order_by(*_runs_order_by(sort, order)).offset(offset).limit(limit)
    return {"items": _history_rows(page), "total": total}


def _snapshot_shape(db: Session):
    """只在运行详情投影实际可导出的行数，避免把整份快照再传一次。"""
    snap = FlowRun.result_snapshot
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        obj = case((func.json_valid(snap) == 1, snap), else_="{}")
        return (func.json_array_length(obj, "$.rows"), func.json_extract(obj, "$.complete"),
                func.json_extract(obj, "$.row_count"))
    if dialect == "postgresql":
        rows = func.json_extract_path(snap, "rows")
        return (case((func.json_typeof(rows) == "array", func.json_array_length(rows))),
                func.json_extract_path_text(snap, "complete"), func.json_extract_path_text(snap, "row_count"))
    return literal(None), literal(None), literal(None)


def _rerun_target():
    # 两次精确匹配可使用版本唯一索引，优先使用当时版本。
    def lookup(version):
        return (
            select(FlowVersion.version)
            .where(FlowVersion.flow_id == Flow.id, Flow.deleted_at.is_(None), FlowVersion.version == version)
            .correlate(Flow, FlowRun).scalar_subquery()
        )
    return func.coalesce(lookup(FlowRun.version), lookup(Flow.current_version))


class RerunTargets(BaseModel):
    ids: list[Annotated[int, Field(ge=1, le=2**63 - 1)]] = Field(min_length=1, max_length=500)


@router.post("/rerun-targets")
def rerun_targets(body: RerunTargets, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """在一次查询中核对所选运行的版本，不读取参数、结果或 DSL。"""
    rows = visible_runs(db, user).with_entities(FlowRun.id, _rerun_target()).filter(
        FlowRun.id.in_(body.ids),
    )
    return [{"id": rid, "rerun_version": version} for rid, version in rows]


def _export_range(saved: int, total: Any, complete: Any, row_count: int) -> dict:
    """历史记录可能缺少元数据。让详情、导出文件和响应头共用同一个判断。"""
    raw = str(total)
    count = int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 18 else (row_count or 0)
    return {
        "row_count": max(count, saved),
        "exported_rows": saved,
        "truncated": str(complete).lower() in {"0", "false"} or saved < count,
    }


@router.get("/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    result = _run_query(db, user, run_id).options(defer(FlowRun.result_snapshot)).add_columns(
        _has_snapshot(), *_snapshot_shape(db), _rerun_target(),
    ).first()
    if result is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    r, present, saved_rows, complete, total, target = result
    row = _row(r, has_snapshot=present)
    row["rerun_version"] = target
    if present and isinstance(saved_rows, int):
        row["export_info"] = _export_range(saved_rows, total, complete, r.row_count)
    row["node_outputs"] = r.node_outputs
    # Run32-B：节点最终 SQL 回显（参数渲染后，含参数真实值——敏感数据，仅
    # owner/管理员可见：_run_query 的归属校验已保证；老数据
    # 该列为 NULL 时前端不展示任何节点 SQL，不报错）
    row["node_sqls"] = r.node_sqls
    # Run 13 运行详情页：完整入参 + 节点耗时瀑布 + 输出记录
    row["params"] = r.params
    row["node_durations"] = r.node_durations
    row["output"] = r.output if hasattr(r, "output") else None
    # S2 运行详情快照：脱敏入参 / 输出预览（历史数据无快照字段 → null + has_detail=false）。
    # M4：节点级输出也算详情（空参失败运行无入参快照，但 node_outputs 仍在 → 抽屉可见节点定位）
    row["started_at"] = row["created_at"]
    row["request_params_masked"] = r.request_params_masked
    row["output_preview"] = r.output_preview
    row["has_detail"] = (
        r.request_params_masked is not None
        or r.output_preview is not None
        or r.node_outputs is not None
    )
    return row


@router.post("/{run_id}/cancel")
def cancel_run(
    run_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """L2：请求取消一条运行中的流程执行（协作式，见 engine 检查点）。

    - 鉴权与可见性复用 _get_visible_run 风格：不存在 / 他人流程统一 404；
    - 已终态（ok/error/rate_limited/cancelled）返回 409；
    - 生效路径：内存登记表 + 落库 cancel_requested 双保险，引擎在
      每节点前 / SQL 分批读取循环内检查并中止，record_run 落 status='cancelled'；
    - 残留 running 行（进程重启中断、无活跃执行器）直接落终态 cancelled，
      避免监控页出现永远「运行中」的死行。
    """
    r = _get_visible_run(
        db, user, run_id, FlowRun.status, FlowRun.source, FlowRun.version, FlowRun.created_at,
        FlowRun.row_count, FlowRun.duration_ms, FlowRun.error, FlowRun.cancel_requested,
    )
    if r.status != "running":
        raise HTTPException(status_code=409, detail="该运行已结束，无法取消")
    flow = r.flow
    from .. import cancellation

    # 从读取到提交之间执行器可能已完成。只更新仍在运行的同一行，不能覆盖终态。
    claimed = (
        db.query(FlowRun)
        .filter(
            FlowRun.id == r.id, FlowRun.flow_id == r.flow_id, FlowRun.created_at == r.created_at,
            FlowRun.status == "running",
        )
        .update({FlowRun.cancel_requested: True}, synchronize_session=False)
    )
    if not claimed:
        raise HTTPException(status_code=409, detail="该运行已结束，无法取消")
    active = cancellation.is_active(run_id)
    if active:
        cancellation.request(run_id)
    record_change(
        db, actor=user, entity=flow if flow is not None else None,
        action="run", entity_type="flow", entity_id=r.flow_id or 0,
        summary=f"{user.nickname or user.username} 取消了 流程《{flow.name if flow else run_id}》的一次运行",
        org_id=getattr(flow, "org_id", None) if flow is not None else None,
    )
    write_audit(
        db, user, "cancel", "run", r.id,
        {"flow_id": r.flow_id, "source": r.source, "status": r.status},
        ip=client_ip(request),
    )
    if not active:
        # 本进程无执行器，残留行直接落终态。后台执行器也会检查持久化标记。
        r.status = "cancelled"
        r.error = "运行已取消"
        db.commit()
        from ..events import publish_run

        publish_run(db, r)
        logger.info(
            "run cancelled (stale) run_id=%s flow_id=%s user=%s",
            run_id, r.flow_id, user.username,
        )
        return {"run_id": run_id, "status": "cancelled", "immediate": True}
    db.commit()
    logger.info(
        "run cancel requested run_id=%s flow_id=%s user=%s",
        run_id, r.flow_id, user.username,
    )
    return {"run_id": run_id, "status": "cancelling", "immediate": False}


@router.get("/{run_id}/diff")
def diff_run(
    run_id: int,
    against: int | None = Query(default=None, description="对比运行 id，省略时取同一流程上一条有结果快照的运行"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """两次运行结果对比：行数差异 + 差异行（新增绿 / 删除红 / 修改黄）。

    对比上限 1 万行（快照完整时按主键或全字段配对）；超出或快照缺失仅给汇总。
    """
    cur = _get_visible_run(db, user, run_id, FlowRun.result_snapshot)
    if against is None:
        if cur.flow_id is None or cur.flow is None:
            raise HTTPException(status_code=422, detail="该运行未关联可用流程，无法查找上一次运行")
        # 独立于列表的筛选、排序和当前页。必须在当前用户可见范围内匹配同一流程。
        prev = (
            visible_runs(db, user)
            .filter(FlowRun.flow_id == cur.flow_id, FlowRun.id < cur.id, _has_snapshot())
            .options(load_only(FlowRun.id, FlowRun.flow_id, FlowRun.result_snapshot))
            .order_by(FlowRun.id.desc())
            .first()
        )
        if prev is None:
            raise HTTPException(status_code=404, detail="该流程没有比本次更早且带结果快照的运行记录")
    else:
        prev = _get_visible_run(db, user, against, FlowRun.result_snapshot)
    if cur.flow_id != prev.flow_id:
        raise HTTPException(status_code=422, detail="只能对比同一流程的两次运行记录")
    if cur.flow_id is None or prev.flow_id is None:
        raise HTTPException(status_code=422, detail="运行记录未关联流程，无法对比")
    result = compare_snapshots(prev.result_snapshot, cur.result_snapshot)
    result["run_id"] = cur.id
    result["against_id"] = prev.id
    return result


@router.delete("/{run_id}", status_code=204)
def delete_run(
    run_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """H1：删除单条运行记录。

    result_snapshot / node_outputs 等关联数据均为 FlowRun 行内 JSON 列，
    随行物理删除；403 守卫：仅本人流程的运行可删（管理员全量），
    不存在返回 404（幂等：重复删除同一 id 返回 404 而非 204）。
    """
    r = _get_owned_run_or_403(db, user, run_id)
    flow = r.flow
    record_change(
        db, actor=user, entity=flow if flow is not None else None,
        action="delete", entity_type="run", entity_id=r.id,
        summary=f"{user.nickname or user.username} 删除了 流程《{flow.name if flow else run_id}》"
                f"的一条运行记录",
        org_id=getattr(flow, "org_id", None) if flow is not None else None,
    )
    write_audit(
        db, user, "delete", "run", r.id,
        {"flow_id": r.flow_id, "source": r.source, "status": r.status},
        ip=client_ip(request),
    )
    db.delete(r)
    db.commit()
    logger.info("run deleted run_id=%s flow_id=%s user=%s", run_id, r.flow_id, user.username)


def _batch_candidates(db: Session, ids: list[int]):
    # 保持调用方顺序和去重语义，限制每批参数数量，兼容 SQLite 变量上限。
    unique = list(dict.fromkeys(ids))
    for start in range(0, len(unique), 500):
        chunk = unique[start:start + 500]
        rows = _deletion_rows(db).filter(FlowRun.id.in_(chunk))
        by_id = {r.id: r for r in rows}
        for run_id in chunk:
            yield run_id, by_id.get(run_id)


@router.post("/batch-delete")
def batch_delete_runs(
    body: BatchRunDeleteBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run27-B 批量删除运行历史：ids 与 filter 二选一，逐条校验归属。

    - ids 模式：同请求内重复 id 只处理一次；不存在 → skipped(not_found)，
      他人流程（或 flow_id 为空的孤儿行）→ skipped(forbidden)，与 flows K1 同口径；
    - filter 模式：status 精确匹配 + older_than_days（早于 N 天，UTC naive），
      普通用户仅作用自己流程的运行（内连接排除孤儿行），管理员全量；
    - 审计：ids 模式每条删除落一行（resource_id=run id，batch=True）；
      filter 模式汇总一行（resource_id=None，detail 记 count/筛选条件）。
    """
    if (body.ids is not None) == (body.filter is not None):
        raise HTTPException(status_code=422, detail="ids 与 filter 必须二选一")
    if body.ids is not None:
        if not body.ids:
            raise HTTPException(status_code=422, detail="ids 不能为空")
        deleted = 0
        skipped: list[dict[str, Any]] = []
        for run_id, r in _batch_candidates(db, body.ids):
            if r is None:
                skipped.append({"id": run_id, "reason": "not_found"})
                continue
            if not user.is_admin:
                if r.flow_id is None:
                    skipped.append({"id": run_id, "reason": "forbidden"})
                    continue
                flow = r.flow
                if flow is None or flow.owner_id != user.id:
                    skipped.append({"id": run_id, "reason": "forbidden"})
                    continue
            write_audit(
                db, user, "delete", "run", r.id,
                {"flow_id": r.flow_id, "source": r.source, "status": r.status, "batch": True},
                ip=client_ip(request),
            )
            db.delete(r)
            deleted += 1
        db.commit()
        logger.info(
            "runs batch-deleted count=%s skipped=%s user=%s",
            deleted, len(skipped), user.username,
        )
        return {"deleted": deleted, "skipped": skipped}
    # filter 模式：条件筛选后删除，scope 与 cleanup 一致
    q = db.query(FlowRun)
    if not user.is_admin:
        q = q.join(Flow, Flow.id == FlowRun.flow_id).filter(Flow.owner_id == user.id)
    if body.filter and body.filter.status:
        q = q.filter(FlowRun.status == body.filter.status)
    if body.filter and body.filter.older_than_days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=body.filter.older_than_days)
        q = q.filter(FlowRun.created_at < cutoff.replace(tzinfo=None))
    victims = q.options(load_only(FlowRun.id, FlowRun.flow_id)).all()
    for r in victims:
        db.delete(r)
    write_audit(
        db, user, "delete", "run", None,
        {
            "count": len(victims),
            "status": body.filter.status if body.filter else None,
            "older_than_days": body.filter.older_than_days if body.filter else None,
            "batch": True,
        },
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "runs batch-deleted by filter count=%s status=%s older_than_days=%s user=%s",
        len(victims),
        body.filter.status if body.filter else None,
        body.filter.older_than_days if body.filter else None,
        user.username,
    )
    return {"deleted": len(victims), "skipped": []}


@router.post("/{run_id}/rerun")
def rerun_run(
    run_id: int,
    request: Request,
    body: RerunBody | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """L5/X1：运行历史一键重跑——复用该运行存储的入参快照，以「当时版本」重新执行。

    - 鉴权与可见性复用 _get_visible_run（不存在/他人流程统一 404）；
    - 入参取 FlowRun.params 完整快照（Run 13 起记录），历史数据缺失时回退
      脱敏快照 request_params_masked，再兜底空参（与「无参数运行」兼容）；
    - Run28-C：可选 body {params: dict | null}——显式传 JSON 对象则覆盖快照
      （非法非对象 Pydantic 422）；null / 缺省保持原快照语义；返回体不变；
    - 版本快照语义（X1）：该运行存储的 version 非空且流程仍发布该版本 →
      加载该版本 DSL（与 flows.py _load_version_dsl 同口径）完整复现当时执行；
      否则回退流程当前已发布版本；流程已删除 / 未发布 / 已发布版本缺失 →
      409 / 400（中文 detail）；
    - 执行失败照常落 FlowRun 历史并返回 200 + 新运行对象（status=error，
      与 debug-run K2 口径一致：结果体承载错误，不做 4xx/5xx 传输），
      仅 DSL 无法构建时 422 带错误；
    - 以 source='rerun' 落一条新运行，返回新运行对象。
    """
    r = _get_visible_run(db, user, run_id, FlowRun.version, FlowRun.params, FlowRun.request_params_masked)
    if r.flow_id is None:
        raise HTTPException(status_code=409, detail="该运行未关联流程，无法重新运行")
    flow = db.get(Flow, r.flow_id)
    if flow is None or flow.deleted_at is not None:
        raise HTTPException(status_code=409, detail="流程已删除，无法重新运行")
    # X1：版本快照优先——存储的 version 仍是已发布版本则完整复现当时 DSL；
    # 否则（draft/历史脏版本/版本已不存在）回退最新已发布版本
    version = r.version or ""
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == version)
        .first()
        if version
        else None
    )
    if version_row is None:
        version = flow.current_version
        if not version:
            raise HTTPException(status_code=400, detail="流程尚未发布，无法重新运行")
        version_row = (
            db.query(FlowVersion)
            .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == version)
            .first()
        )
        if version_row is None:
            raise HTTPException(status_code=400, detail="已发布版本不存在，无法重新运行")
    if body and body.expected_version is not None and version != body.expected_version:
        raise HTTPException(status_code=412, detail="可用版本已变化，请重新打开运行详情核对版本。")
    params = r.params if r.params is not None else (r.request_params_masked or {})
    # Run28-C：显式传 JSON 对象则覆盖入参快照（null/缺省保持原快照语义；非法非对象 Pydantic 已 422）
    if body is not None and body.params is not None:
        params = body.params
    try:
        f = build_flow_model(flow.id, flow.name, version_row.dsl)
    except Exception as exc:  # noqa: BLE001 与开放端口 _build_flow 同口径：DSL 问题统一 422
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc
    # U2：同流程并发互斥——同一流程同时只允许一个执行实例（试运行/调度/开放端口/
    # Webhook/用例运行与重跑互斥），占用中 409。
    from ..runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(flow.id):
        logger.warning(
            "run rerun rejected flow busy source_run_id=%s flow_id=%s user=%s",
            run_id, flow.id, user.username,
        )
        raise HTTPException(status_code=409, detail="该流程正在运行中，请稍后再试")
    try:
        engine = build_engine(db, user)
        result = engine.run(f, params)
    finally:
        release_flow_run(flow.id)
    write_audit(
        db, user, "rerun", "run", r.id,
        {"flow_id": flow.id, "version": version, "source": r.source},
        ip=client_ip(request),
    )
    # P2-E：重跑也是一次「运行」动作（record_run 已自行提交，改动记录单独落库）
    record_change(
        db, actor=user, entity=flow, action="run", entity_type="flow",
        summary=f"{user.nickname or user.username} 重跑了 流程《{flow.name}》"
                f"（版本 {version}）",
    )
    db.commit()
    new_run = record_run(
        db,
        flow_id=flow.id,
        version=version,
        source="rerun",
        status="ok" if not result.error else "error",
        duration_ms=result.duration_ms,
        error=result.error or "",
        row_count=row_count(result.output),
        params_keys=list(params.keys()),
        params=params,
        output=result.output,
        node_durations=result.node_durations or None,
        # Run32-B：重跑同样落节点最终 SQL 回显（敏感，仅 owner/管理员可见）
        node_sqls=result.node_sqls or None,
        # S2：重跑同样打详情快照（脱敏入参 / 输出预览）
        request_params_masked=request_params_snapshot(params),
        output_preview=build_output_preview(result.output),
    )
    logger.info(
        "run rerun source_run_id=%s flow_id=%s version=%s user=%s status=%s new_run_id=%s",
        run_id, flow.id, version, user.username, new_run.status, new_run.id,
    )
    return _row(new_run)


# ---------- Run58-B：运行详情「存为测试用例」——成功运行一键沉淀回归用例 ----------

class RunToTestCaseBody(BaseModel):
    """Run58-B 从运行生成用例请求体：name 可选（默认「从运行 #id 生成」）。

    仅名称可由用户自定义；params/expected 由后端从运行快照自动生成，
    不接受前端传入（避免伪造参数/期望污染回归资产）。
    """

    name: str | None = None


@router.post("/{run_id}/testcase", status_code=201)
def create_testcase_from_run(
    run_id: int,
    request: Request,
    body: RunToTestCaseBody | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run58-B：从成功运行一键沉淀回归用例（调试成果固化，免手工填参）。

    - 鉴权：复用 _get_visible_run——不存在 / 他人流程统一 404（不泄露存在性），
      未登录 401（get_current_user）；运行须关联存活流程（孤儿/流程已删 409，
      与 rerun 同口径）；仅 status=ok 的成功运行可生成（失败/运行中/已取消/
      限流 422，中文 detail 提示先用成功运行）；
    - params：取运行真实入参快照（FlowRun.params 完整快照，与 rerun 同源；
      历史数据缺失时回退脱敏快照 request_params_masked，再兜底空参）。字段名
      对齐用例 params 形状（{参数名: 值} 平面 dict）；敏感值语义：直接沿用
      运行快照原文（与 rerun 一致——用例要在回归时复现当时的真实执行，脱敏
      会改变执行结果），审计 detail 不落参数值（安全约定）；
    - expected：生成「行数期望」{"row_count": N}（取运行 row_count）——回归
      只比行数不比内容：数据变化不误报，行数变化才失败，最稳妥（_compare
      已扩展支持该形态，见 testcases.py）；
    - name：body.name 可选，strip 后非空则采用；缺省 → 「从运行 #{run_id} 生成」；
      空串/纯空白 422（与 create_testcase 同规则）；
    - 幂等：同运行重复生成 → 已存在返回 200 + 已存在用例 id（created=false，
      不重复建行）；审计仅首次创建落一条（action=create / resource=testcase，
      detail 注明确源 run_id + flow_id + case_name，不含参数/期望值）。
    """
    r = _get_visible_run(
        db, user, run_id, FlowRun.status, FlowRun.row_count, FlowRun.params, FlowRun.request_params_masked,
    )
    if r.status != "ok":
        raise HTTPException(
            status_code=422,
            detail="仅成功运行可存为测试用例（失败/运行中/已取消/限流的运行不可沉淀）",
        )
    if r.flow_id is None:
        raise HTTPException(status_code=409, detail="该运行未关联流程，无法存为测试用例")
    flow = db.get(Flow, r.flow_id)
    if flow is None:
        raise HTTPException(status_code=409, detail="流程已删除，无法存为测试用例")
    # 幂等键：source_run_id 唯一标记「由该运行沉淀的用例」——重复点击直接返回已有行
    existing = (
        db.query(FlowTestCase)
        .filter(FlowTestCase.source_run_id == run_id, FlowTestCase.flow_id == flow.id)
        .first()
    )
    if existing is not None:
        return JSONResponse(content={**testcase_row(existing), "created": False}, status_code=200)
    name = body.name if body is not None else None
    name = (name or "").strip() if name is not None else None
    if name is None:
        name = f"从运行 #{run_id} 生成"
    elif not name:
        raise HTTPException(status_code=422, detail="用例名称不能为空")
    params = r.params if r.params is not None else (r.request_params_masked or {})
    c = FlowTestCase(
        flow_id=flow.id,
        name=name,
        params=params,
        expected={"row_count": r.row_count},
        source_run_id=run_id,
        owner_id=user.id,
    )
    db.add(c)
    db.flush()
    write_audit(
        db, user, "create", "testcase", c.id,
        {"case_name": c.name, "run_id": run_id, "flow_id": flow.id},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(c)
    return {**testcase_row(c), "created": True}


@router.post("/cleanup")
def cleanup_runs(
    body: CleanupBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """H1：批量清理运行历史——保留最近 keep_recent 条（默认 100），删除其余。

    flow_id / before 为附加筛选；普通用户仅作用于自己流程的运行（管理员全量）。
    幂等：首次清理后剩余 ≤ keep_recent，再次调用 deleted 恒为 0。
    """
    q = db.query(FlowRun)
    if not user.is_admin:
        # 与列表接口口径一致：普通用户只能看到自己流程的运行（内连接天然排除
        # flow_id 为空的历史孤儿记录）
        q = q.join(Flow, Flow.id == FlowRun.flow_id).filter(Flow.owner_id == user.id)
    if body.flow_id is not None:
        q = q.filter(FlowRun.flow_id == body.flow_id)
    if body.before is not None:
        q = q.filter(FlowRun.created_at < _to_utc_naive(body.before))
    victims = (
        q.options(load_only(FlowRun.id, FlowRun.flow_id))
        .order_by(FlowRun.id.desc())
        .offset(body.keep_recent)
        .all()
    )
    for r in victims:
        db.delete(r)
    write_audit(
        db, user, "delete", "run", None,
        {
            "count": len(victims),
            "flow_id": body.flow_id,
            "before": body.before.isoformat() if body.before else None,
            "keep_recent": body.keep_recent,
        },
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "runs cleanup user=%s deleted=%s flow_id=%s before=%s keep_recent=%s",
        user.username, len(victims), body.flow_id,
        body.before.isoformat() if body.before else None, body.keep_recent,
    )
    return {"deleted": len(victims)}


# ---------- I4 运行结果导出 ----------


def _export_cell(v: Any) -> Any:
    """CSV 单元格：None → 空串；对象 → JSON 文本（与 open.py 开放端口导出同口径）。"""
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def _snapshot_to_csv(snap: dict) -> str:
    """快照行 → CSV 文本（utf-8-sig BOM 由响应层加，Excel 中文兼容，参考 open.py _to_csv）。"""
    rows = snap.get("rows") or []
    fields = snap.get("columns") or []
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(fields)
    for rec in rows:
        w.writerow([_export_cell(rec.get(f)) for f in fields])
    return buf.getvalue()


def _export_meta(r: FlowRun, snap: dict) -> dict:
    """导出元信息：行数 / 列 / 截断标记 / 每列统计，供 UI 提示「结果过大仅导出预览」。"""
    rows = snap.get("rows") or []
    return {
        "run_id": r.id,
        "flow_id": r.flow_id,
        "flow_name": r.flow.name if r.flow else "",
        "source": r.source,
        "status": r.status,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        **_export_range(len(rows), snap.get("row_count"), snap.get("complete"), r.row_count),
        "columns": snap.get("columns") or [],
        "col_stats": snap.get("col_stats"),
    }


@router.get("/{run_id}/export")
def export_run(
    run_id: int,
    fmt: str = Query(default="csv", alias="format", description="导出格式：csv / json / xlsx"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """运行结果导出：快照完整（complete）导全部行；不完整导预览行并附截断标记。

    - CSV：utf-8-sig BOM（Excel 中文兼容），meta 放 X-DataSail-Export-Meta 响应头（文件本身保持纯数据）；
    - JSON：{records, meta}，meta 含行数 / 列 / truncated / 每列统计；
    - xlsx（Run37-A）：openpyxl 单 sheet，表头加粗，None→空、dict/list→JSON 文本
      （与 CSV 同单元格口径）；meta 同样走 X-DataSail-Export-Meta 响应头。
    """
    if fmt not in ("csv", "json", "xlsx"):
        raise HTTPException(status_code=422, detail="format 仅支持 csv / json / xlsx")
    r = _get_visible_run(
        db, user, run_id, FlowRun.source, FlowRun.status, FlowRun.created_at, FlowRun.result_snapshot, FlowRun.row_count,
    )
    snap = r.result_snapshot
    if not snap:
        raise HTTPException(status_code=404, detail="该运行无结果快照，无法导出")
    meta = _export_meta(r, snap)
    # 宽表的列统计可能超过代理的响应头限制。JSON 正文保留完整统计。
    counts = {key: meta[key] for key in ("row_count", "exported_rows", "truncated")}
    header = json.dumps(counts if fmt == "json" or len(meta["columns"]) > 30 else meta, ensure_ascii=True)
    if len(header) > 4096:
        header = json.dumps(counts)
    suffix = "_preview" if meta["truncated"] else ""
    if fmt == "json":
        return JSONResponse(
            content={"records": snap.get("rows") or [], "meta": meta},
            headers={
                "Content-Disposition": f'attachment; filename="run_{r.id}{suffix}.json"',
                "X-DataSail-Export-Meta": header,
            },
        )
    if fmt == "xlsx":
        return Response(
            content=snapshot_to_xlsx(snap),
            media_type=XLSX_MEDIA_TYPE,
            headers={
                "Content-Disposition": f'attachment; filename="flow_{r.flow_id if r.flow_id is not None else 0}_{r.id}{suffix}.xlsx"',
                "X-DataSail-Export-Meta": header,
            },
        )
    body = "\ufeff" + _snapshot_to_csv(snap)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="run_{r.id}{suffix}.csv"',
            "X-DataSail-Export-Meta": header,
        },
    )
