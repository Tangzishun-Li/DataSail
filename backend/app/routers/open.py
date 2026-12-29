"""开放数据端口：/api/open/{flow_id}/{version}，API Key 鉴权 + 限流。

支持：
- POST：请求体即流程参数（默认方式）
- GET：query string 即流程参数（?status=PAID&ids=["1","2"]，JSON 可解析的值自动转类型）
- 分页：?page=2&page_size=10，仅当流程输出为列表时生效，meta 返回 total/page/page_size
- 流式：?stream=1 大结果集响应 Transfer-Encoding: chunked，边序列化边 flush；
  超 MAX_STREAM_ROWS（默认 1 万）行截断，meta 返回 total/truncated/truncated_at；
  与 page/page_size 互斥（同时传 400）
- CSV/Excel 导出：Accept: text/csv 或 ?format=csv|xlsx，输出列表时返回 CSV/xlsx 下载文件；
  同受行数上限截断保护（截断时响应头 X-DataSail-Truncated 等提示）
- 图表导出：?format=chart，流程最终输出为「图表」节点时返回 chart 配置 JSON（前端可直接渲染）
- 运行历史：每次调用（含限流拒绝）写入 flow_runs 表，供「运行监控」查询
- 字段投影：?fields=列1,列2（逗号分隔）仅保留 JSON 响应记录的指定列，未知列名忽略；
  不传时行为与旧版完全一致（分页/CSV/chart/流式互不干扰）
"""
from __future__ import annotations

import csv
import io
import ipaddress
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..audit import RESOURCE_OPEN, client_ip, write_audit, write_audit_throttled
from ..config import settings
from ..db import get_db
from ..engine.dsl import Flow as FlowModel
from ..export import XLSX_MEDIA_TYPE, records_to_xlsx
from ..models import Flow, FlowRun, FlowVersion, User
from ..ratelimit import check_rate_limit_full, peek_rate_limit
from ..run_snapshot import node_outputs_snapshot
from ..run_snapshot import output_preview as build_output_preview
from ..run_snapshot import request_params_snapshot
from ..runner import build_engine, build_flow_model, record_run
from ..runlog import build_snapshot
from ..settings_store import get_user_rate_limit_per_minute
from .deps import can_access, check_trigger_body, resolve_open_caller

router = APIRouter(prefix="/api/open", tags=["open"])

logger = logging.getLogger(__name__)

# 保留参数：不进入流程参数，用于控制端口行为本身
# Run35-C：fields 加入保留名单——GET 的 query string 即流程参数（design.md 契约），
# fields 必须先剥离再走参数解析，否则会作为流程参数透传给引擎
_RESERVED = {"page", "page_size", "format", "output", "stream", "fields"}

# I5：流式输出/CSV 导出的行数上限（config.py 可配，默认 1 万行）。
# stream=1 与 format=csv 均受此保护：超限只回前 N 行并提示（meta 或响应头）。
_MAX_STREAM_ROWS = settings.max_stream_rows


def _rl_headers(limit: int, remaining: int | None = None) -> dict[str, str]:
    """组装 X-RateLimit-Limit/Remaining 响应头（Run39-A 规范化）。

    limit<=0（不限流 Key）时不带额度头——无配额可报，避免 -1 等无意义值。
    remaining 缺省时按「未消耗」报满额（供拒绝路径使用：白名单拒绝发生在
    限流计数前，不消耗额度，回显当前剩余用 peek_rate_limit）。
    """
    if limit <= 0:
        return {}
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining if remaining is not None else limit),
    }


def _record(
    db: Session,
    *,
    flow_id: int | None,
    version: str,
    api_key_id: int | None = None,
    source: str = "open",
    status: str = "ok",
    duration_ms: int = 0,
    error: str = "",
    row_count: int = 0,
    params_keys: list[str] | None = None,
    params: dict | None = None,
    output: Any = None,
    node_outputs: dict | None = None,
    node_sqls: dict | None = None,
    node_durations: dict | None = None,
    result_snapshot: dict | None = None,
) -> FlowRun:
    """写一条运行历史并返回 FlowRun（N4：响应需回显 run_id）。

    A5 统一走 runner.record_run：error 截断 + D2 快照自动构建；S2 脱敏入参/输出预览。
    """
    return record_run(
        db,
        flow_id=flow_id,
        version=version,
        api_key_id=api_key_id,
        source=source,
        status=status,
        duration_ms=duration_ms,
        error=error,
        row_count=row_count,
        params_keys=params_keys,
        params=params,
        output=output,
        node_outputs=node_outputs,
        node_sqls=node_sqls,
        node_durations=node_durations,
        result_snapshot=result_snapshot,
        # S2：执行路径统一在此打快照（脱敏入参 / 输出预览）
        request_params_masked=request_params_snapshot(params),
        output_preview=build_output_preview(output),
    )


def _audit_open(
    db: Session,
    request: Request,
    caller: tuple[str, Any],
    *,
    flow_id: int,
    version: str,
    status: str,
    duration_ms: int,
    action: str = "open_execute",
) -> None:
    """开放端口调用审计（Run32-D）：action=open_execute/open_doc，附 IP/Key/状态/耗时。

    设计取舍（防 audit_logs 暴涨）：
    - 节流：同调用方（Key 或登录用户）+ 流程每分钟最多 1 条（write_audit_throttled
      按 bucket=open:{action}:key|user:{id}:{flow_id} 限 1 条/分钟）。开放端口是
      外部系统高频直连入口（轮询/批处理），每次调用都写审计会随调用量线性撑表；
      而同一调用方同一流程的连续调用是同一故事——首条已含 IP/Key/状态/耗时，
      完整调用明细在 flow_runs（status/duration/error 全量），审计按
      resource_id=flow_id + detail.version 即可下钻，无需逐条冗余。
    - detail 精简：只记 IP、Key 名称/id、status（success/error/rate_limited 简记）、
      耗时 ms、版本；不落参数值/输出（敏感 + 体积），错误详情在 flow_runs。
    - 提交时机：独立 commit——record_run 在 _handle_open 内部已自行提交，
      路由层审计发生在返回/抛出之后，不 commit 会随 session 关闭丢失。
    """
    ip = client_ip(request)
    kind, ident = caller
    if kind == "key":
        bucket = f"open:{action}:key:{ident.id}:{flow_id}"
        user = None
        detail: dict[str, Any] = {
            "ip": ip,
            "key_id": ident.id,
            "key_name": ident.name,
            "status": status,
            "duration_ms": duration_ms,
            "version": version,
        }
    else:
        bucket = f"open:{action}:user:{ident.id}:{flow_id}"
        user = ident
        detail = {
            "ip": ip,
            "status": status,
            "duration_ms": duration_ms,
            "version": version,
        }
    write_audit_throttled(
        db,
        bucket=bucket,
        user=user,
        action=action,
        resource_type=RESOURCE_OPEN,
        resource_id=flow_id,
        detail=detail,
        ip=ip,
    )
    db.commit()


def _elapsed_ms(t0: float) -> int:
    """路由级耗时（毫秒）：与 flow_runs.duration_ms 同量纲的端到端墙钟时间。"""
    return int((time.perf_counter() - t0) * 1000)


def _check_key_valid(api_key, flow_id: int, db: Session) -> None:
    """Key 有效性 + 作用域（不占限流额度）。失败抛 HTTPException。"""
    if not api_key.enabled:
        raise HTTPException(status_code=403, detail="API Key 已禁用")
    # A7：归属账号被删除/禁用后，其 API Key 必须一并失效（否则禁用用户
    # 仍能通过 Key 调开放端口，形成越权通道）
    owner = db.get(User, api_key.owner_id) if api_key.owner_id is not None else None
    if owner is None or not owner.is_active:
        raise HTTPException(status_code=403, detail="API Key 已失效（所属账号被禁用）")
    if api_key.expires_at:
        exp = api_key.expires_at
        if exp.tzinfo is None:  # SQLite 返回 naive datetime，视为 UTC
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="API Key 已过期")
    # Run35-D：作用域双轨校验——flow_ids 非空 = 白名单（只可调这 N 个流程）；
    # 否则回退 flow_id 旧单流程字段；两者皆空 = 全部流程（None 旧语义）
    flow_ids = api_key.flow_ids or []
    if flow_ids:
        if flow_id not in flow_ids:
            raise HTTPException(status_code=403, detail="API Key 无权访问该流程")
    elif api_key.flow_id is not None and api_key.flow_id != flow_id:
        raise HTTPException(status_code=403, detail="API Key 无权访问该流程")
    # H2 使用审计：校验通过即视为「使用」，打点最近使用时间/来源（session 内 set，
    # 由后续 record_run 的 commit 一并落库；量小，每次调用都更新无碍）
    api_key.last_used_at = datetime.now(timezone.utc)
    api_key.last_used_source = "open"


def _check_key_ip(api_key, ip: str) -> bool:
    """Run29-E：来源 IP 白名单匹配。True = 放行，False = 拒绝。

    allow_ips 为空/None → 不限来源（兼容存量 Key）；条目为 IPv4 或 CIDR，
    单 IP 按 /32 参与匹配；来源 IP 本身无法解析（非 IP 字面量，如反代直连
    的 testclient）一律拒绝——白名单语义下「无法证明来源」即不放行。
    非法条目在写入时已被 schema 校验拦截（422），此处跳过即可。
    """
    allow = api_key.allow_ips or []
    if not allow:
        return True
    try:
        src = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in allow:
        try:
            if src in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def _check_key(api_key, flow_id: int, db: Session, request: Request, version: str = "") -> int:
    """Key 有效性 + 作用域 + 来源 IP + 限流。通过则返回剩余额度，失败抛 HTTPException 并记录。

    Run29-E：来源 IP 白名单在限流前校验（拒绝不占限流额度），命中拒绝 → 403 并
    落一条 status=error 调用记录（保持 Run28-B 调用明细兼容：error 文案可见、计入
    /usage failed 聚合），不写审计（与限流拒绝同语义：仅调用记录）。
    """
    _check_key_valid(api_key, flow_id, db)
    src_ip = client_ip(request)
    if not _check_key_ip(api_key, src_ip):
        logger.warning(
            "open api call ip_denied flow_id=%s api_key_id=%s ip=%s",
            flow_id,
            api_key.id,
            src_ip,
        )
        run = record_run(
            db,
            flow_id=flow_id,
            version=version,
            api_key_id=api_key.id,
            source="open",
            status="error",
            error="来源 IP 不在白名单",
            params_keys=[],
        )
        # N4 同款：响应头回显 run_id，调用方可与运行历史关联核对；
        # Run39-A：白名单拒绝不占限流额度，回显当前剩余（peek 不消耗）+ 配置额度
        raise HTTPException(
            status_code=403,
            detail="来源 IP 不在白名单",
            headers={
                "X-DataSail-Run-Id": str(run.id),
                **_rl_headers(api_key.rate_limit_per_minute, peek_rate_limit(
                    f"key:{api_key.key_hash[:16]}", api_key.rate_limit_per_minute
                )),
            },
        )
    allowed, remaining, retry_after = check_rate_limit_full(
        f"key:{api_key.key_hash[:16]}", api_key.rate_limit_per_minute
    )
    if not allowed:
        logger.warning(
            "open api call rate_limited flow_id=%s api_key_id=%s",
            api_key.flow_id,
            api_key.id,
        )
        run = record_run(
            db,
            # 限流发生在取版本前，用作用域绑定的流程兜底（Run35-D：白名单 key 无 flow_id，取白名单首个）
            flow_id=api_key.flow_id or (api_key.flow_ids or [None])[0],
            version="",
            api_key_id=api_key.id,
            source="open",
            status="rate_limited",
            params_keys=[],
        )
        # N4：限流记录同样落库（status=rate_limited），响应头回显 run_id 便于调用方核对；
        # Run39-A：429 补齐 Retry-After（当前窗口剩余秒数）+ X-RateLimit-Limit/Remaining=0，
        # 调用方可按 Retry-After 退避重试
        raise HTTPException(
            status_code=429,
            detail="请求过于频繁，触发限流",
            headers={
                "X-DataSail-Run-Id": str(run.id),
                "Retry-After": str(retry_after),
                **_rl_headers(api_key.rate_limit_per_minute, 0),
            },
        )
    return remaining


def _authorize(
    caller: tuple[str, Any], flow_id: int, db: Session, request: Request, version: str = ""
) -> tuple[int, int]:
    """开放端口调用授权：API Key（有效性+作用域+来源 IP+限流）或登录态（归属校验+限流）。

    返回 (剩余额度, 配置额度)——后者用于成功/拒绝响应头 X-RateLimit-Limit 组装
    （Run39-A）。登录态调用者只能调自己（或管理员）拥有的流程，与 debug-run 同级权限。
    Run29-E：来源 IP 白名单仅对 API Key 调用方生效（登录态站内调用不受限）。
    """
    kind, ident = caller
    flow = db.get(Flow, flow_id)
    if kind == "key":
        remaining = _check_key(ident, flow_id, db, request, version)
        limit = ident.rate_limit_per_minute
    else:
        # H6：软删除流程按 404 处理（开放端口引用语义）
        if not flow or flow.deleted_at is not None or not can_access(ident, flow):
            raise HTTPException(status_code=404, detail="流程不存在")
        # Run41-C：用户维度限流阈值运行时可配（settings_store DB 键值表，默认 60，
        # 保存即生效无需重启）——每次调用实时读取，429 头与配置值同步
        limit = get_user_rate_limit_per_minute(db)
        allowed, remaining, retry_after = check_rate_limit_full(f"user:{ident.id}", limit)
        if not allowed:
            run = _record(
                db,
                flow_id=flow_id,
                version="",
                api_key_id=None,
                status="rate_limited",
                params_keys=[],
            )
            # N4：限流记录同样落库，响应头回显 run_id；
            # Run39-A：与 Key 路径同款 Retry-After + X-RateLimit-* 头
            raise HTTPException(
                status_code=429,
                detail="请求过于频繁，触发限流",
                headers={
                    "X-DataSail-Run-Id": str(run.id),
                    "Retry-After": str(retry_after),
                    **_rl_headers(limit, 0),
                },
            )
    # N1：归档流程禁止开放端口触发（403 明确拒绝——归档是明确状态，不是不存在；
    # key 未绑定流程且流程不存在时保持原有 404 语义，由 _load_version 兜底）
    if flow is not None and flow.archived:
        raise HTTPException(status_code=403, detail="流程已归档，无法触发运行")
    # Run27-E：开放端口下架（flow 级 open_disabled 开关）——触发路径统一 409 明确告知
    # 已下架（409 而非 404：端口是真实存在的资源，只是被临时停用，恢复后原 URL 立即可用）。
    # 与归档 403 的区别：下架是「可逆临时停用」语义，恢复不需要重新发布。
    # 仅开放端口触发路径检查：定时任务/Webhook/试运行/版本历史预览均不受影响。
    if flow is not None and flow.open_disabled:
        raise HTTPException(status_code=409, detail="开放端口已下架（已停用），无法触发运行")
    return remaining, limit


def _authorize_doc(caller: tuple[str, Any], flow_id: int, db: Session, request: Request) -> None:
    """openapi.json 访问授权：Key 校验（含来源 IP 白名单，不占限流额度）或登录态归属校验。"""
    kind, ident = caller
    if kind == "key":
        _check_key_valid(ident, flow_id, db)
        # Run29-E：文档访问同样受来源 IP 白名单约束（Key 白名单是 Key 级策略，不随端点区分）
        if not _check_key_ip(ident, client_ip(request)):
            raise HTTPException(status_code=403, detail="来源 IP 不在白名单")
        return
    flow = db.get(Flow, flow_id)
    # H6：软删除流程按 404 处理（openapi.json 文档访问同样失效）
    if not flow or flow.deleted_at is not None or not can_access(ident, flow):
        raise HTTPException(status_code=404, detail="流程不存在")


def _load_version(db: Session, flow_id: int, version: str) -> tuple[Flow, dict]:
    flow = db.get(Flow, flow_id)
    # H6：软删除流程按 404 处理（含 API Key 路径，Key 调用同样打不到）
    if not flow or flow.deleted_at is not None:
        raise HTTPException(status_code=404, detail="流程不存在")
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == flow_id, FlowVersion.version == version)
        .first()
    )
    if not version_row:
        raise HTTPException(status_code=404, detail=f"版本 {version} 不存在")
    return flow, version_row.dsl


def _build_flow(flow: Flow, dsl: dict) -> FlowModel:
    try:
        return build_flow_model(flow.id, flow.name, dsl)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc


def _execute(
    db: Session,
    flow_id: int,
    version: str,
    params: dict[str, Any],
    output_node: str | None = None,
    cancel_check: Any = None,
) -> dict:
    """加载版本 → 校验 → 执行。返回 {output, outputs, duration_ms, error, cancelled, node_outputs, node_sqls}。

    output_node 非空时（Run 13 多输出端点 ?output=<node_id>），返回指定输出节点的结果；
    否则返回最后执行的输出节点（与旧行为一致）。
    cancel_check（L2）：引擎协作式取消检查闭包（非空时每节点前 / SQL 分批读取内检查）。
    node_outputs（M4）：节点级输出摘要（含失败节点 status/error），随运行历史落库供详情抽屉定位失败节点。
    node_sqls（Run32-B）：参数渲染后的最终 SQL 回显（含参数真实值——敏感数据，
    仅 owner/管理员可见，随运行历史落库；前端运行详情抽屉按节点展示）。
    """
    flow, dsl = _load_version(db, flow_id, version)
    f = _build_flow(flow, dsl)
    # U2：同流程并发互斥——占用中返回 429（与 L4 限流语义一致：调用方按限流节奏
    # 稍后重试即可）。锁覆盖 engine.run 执行期，执行结束即释放；占用中拒绝不落
    # 运行历史（_handle_open 的 except HTTPException 会删掉刚建的 running 行）。
    from ..runner import acquire_flow_run, release_flow_run

    if not acquire_flow_run(flow_id):
        logger.warning(
            "open api call rejected flow busy flow_id=%s version=%s",
            flow_id,
            version,
        )
        raise HTTPException(status_code=429, detail="该流程正在运行中，请稍后再试")
    try:
        engine = build_engine(db, cancel_check=cancel_check)
        result = engine.run(f, params)
    finally:
        release_flow_run(flow_id)
    # W1：SQL 节点结果被 max_rows 截断 → 按节点收集提示文案，随响应 meta 透出
    warnings = {
        nid: df.warning for nid, df in result.node_outputs.items() if df.truncated
    }
    outputs = {nid: out for nid, out in result.outputs.items()}
    if output_node and not result.cancelled:
        if output_node not in outputs:
            raise HTTPException(
                status_code=404,
                detail=f"输出节点 {output_node} 不存在（可用输出: {sorted(outputs) or '无'}）",
            )
        output = outputs[output_node]
    else:
        output = result.output
    return {
        "output": output,
        "outputs": outputs,
        "duration_ms": result.duration_ms,
        "error": result.error,
        "warnings": warnings,
        "cancelled": result.cancelled,
        "node_outputs": node_outputs_snapshot(result),
        "node_sqls": getattr(result, "node_sqls", None) or None,
    }


def _extract_records(output: Any) -> tuple[list | None, bool]:
    """从流程输出中提取记录列表，兼容两种形状：裸 list，或输出节点的 {records, count}。"""
    if isinstance(output, list):
        return output, False
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return output["records"], True
    return None, False


def _rebuild_output(records: list, wrapped: bool) -> Any:
    if wrapped:
        return {"records": records, "count": len(records)}
    return records


def _parse_fields(raw: str | None) -> list[str] | None:
    """fields 参数 → 列名列表（逗号分隔，去空白，忽略空段）。None/空 → None（不投影）。"""
    if raw is None or not raw.strip():
        return None
    fields = [f.strip() for f in raw.split(",") if f.strip()]
    return fields or None


def _project_row(row: Any, fields: list[str]) -> Any:
    """单行记录投影：dict 仅保留 fields 中存在的键（未知列名忽略，不报错）；非 dict 行原样。"""
    if not isinstance(row, dict):
        return row
    return {k: row[k] for k in fields if k in row}


def _project_fields(value: Any, fields: list[str] | None) -> Any:
    """按 fields 投影记录列（Run35-C）：裸 list 逐行投影；{records, count} 包装形状
    投影 records 并重算 count（行数不变）；其它形状（chart 配置、标量）原样返回。
    fields 为 None 时完全原样返回（向后兼容）。
    """
    if fields is None:
        return value
    if isinstance(value, list):
        return [_project_row(r, fields) for r in value]
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        records = [_project_row(r, fields) for r in value["records"]]
        return {**value, "records": records, "count": len(records)}
    return value


def _paginate(output: Any, page: int | None, page_size: int | None) -> tuple[Any, dict]:
    """输出含记录列表时按 page/page_size 切片，返回 (新输出, meta 附加字段)。"""
    records, wrapped = _extract_records(output)
    if records is None or (page is None and page_size is None):
        return output, {}
    page = page or 1
    size = page_size or 100
    total = len(records)
    start = (page - 1) * size
    sliced = records[start : start + size]
    return _rebuild_output(sliced, wrapped), {
        "total": total,
        "page": page,
        "page_size": size,
    }


def _csv_cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def _to_csv(records: list[dict]) -> str:
    """列表输出 → CSV 文本（utf-8-sig BOM 由调用方加，方便 Excel 打开中文）。"""
    fields: list[str] = []
    for rec in records:
        for k in rec.keys():
            if k not in fields:
                fields.append(k)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(fields)
    for rec in records:
        w.writerow([_csv_cell(rec.get(f)) for f in fields])
    return buf.getvalue()


def _parse_query_value(raw: str) -> Any:
    """query 参数值：JSON 可解析的自动转类型（数字/布尔/数组/对象），否则原样字符串。"""
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw


def _stream_rows(records: list) -> tuple[list, bool]:
    """I5 截断保护：超 MAX_STREAM_ROWS 只回前 N 行。0 = 不限。返回 (rows, truncated)。"""
    limit = _MAX_STREAM_ROWS
    if limit <= 0 or len(records) <= limit:
        return records, False
    return records[:limit], True


def _csv_response(
    records: list[dict],
    flow_id: int,
    version: str,
    *,
    total: int | None = None,
    truncated: bool = False,
    run_id: int | None = None,
    limit: int | None = None,
    remaining: int | None = None,
) -> Response:
    """列表输出 → CSV 下载响应。

    I5：超 MAX_STREAM_ROWS 时调用方已截断 records，这里通过响应头透出 meta 提示：
    X-DataSail-Total（全量行数）、X-DataSail-Truncated（是否截断）、
    X-DataSail-Truncated-At（截断位置行数）。
    N4：CSV 体无法带 JSON meta，run_id 走响应头（X-DataSail-Run-Id / X-DataSail-Recorded）。
    Run39-A：limit/remaining 非空时附加 X-RateLimit-Limit/Remaining（与 JSON 路径一致）。
    """
    body = "\ufeff" + _to_csv(records)
    headers = {
        "Content-Disposition": f'attachment; filename="flow_{flow_id}_{version}.csv"'
    }
    if truncated:
        headers["X-DataSail-Total"] = str(total)
        headers["X-DataSail-Truncated"] = "true"
        headers["X-DataSail-Truncated-At"] = str(_MAX_STREAM_ROWS)
    if run_id is not None:
        headers["X-DataSail-Run-Id"] = str(run_id)
        headers["X-DataSail-Recorded"] = "true"
    if limit is not None:
        headers.update(_rl_headers(limit, remaining))
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


def _xlsx_response(
    records: list[dict],
    flow_id: int,
    version: str,
    *,
    total: int | None = None,
    truncated: bool = False,
    run_id: int | None = None,
    limit: int | None = None,
    remaining: int | None = None,
) -> Response:
    """列表输出 → xlsx 下载响应（Run37-A，与 _csv_response 同一套截断/响应头语义）。"""
    headers = {
        "Content-Disposition": f'attachment; filename="flow_{flow_id}_{version}.xlsx"'
    }
    if truncated:
        headers["X-DataSail-Total"] = str(total)
        headers["X-DataSail-Truncated"] = "true"
        headers["X-DataSail-Truncated-At"] = str(_MAX_STREAM_ROWS)
    if run_id is not None:
        headers["X-DataSail-Run-Id"] = str(run_id)
        headers["X-DataSail-Recorded"] = "true"
    if limit is not None:
        headers.update(_rl_headers(limit, remaining))
    return Response(
        content=records_to_xlsx(records),
        media_type=XLSX_MEDIA_TYPE,
        headers=headers,
    )


def _iter_stream_rows(rows: list[dict], wrapped: bool, meta: dict[str, Any]):
    """行级流式序列化：`{"result": [...], "meta": {...}}`，每行一个 chunk。

    wrapped（输出节点 {records, count} 形状）时保持同形状，count 为实际返回行数。
    """
    yield '{"result": '
    yield '{"records": [' if wrapped else "["
    for i, row in enumerate(rows):
        if i:
            yield ","
        yield json.dumps(row, ensure_ascii=False)
    if wrapped:
        yield '], "count": %d}' % len(rows)
    else:
        yield "]"
    yield ', "meta": ' + json.dumps(meta, ensure_ascii=False) + "}"


def _stream_response(
    *,
    output: Any,
    records: list | None,
    wrapped: bool,
    flow_id: int,
    version: str,
    duration_ms: int,
    remaining: int,
    limit: int,
    meta_extra: dict[str, Any],
) -> StreamingResponse:
    """stream=1：Transfer-Encoding: chunked，行级边序列化边 flush。

    列表输出：超 _MAX_STREAM_ROWS 截断，meta 返回 total/truncated/truncated_at；
    非列表输出：退化为单块 JSON（响应体形状与默认路径一致）。
    Run39-A：X-RateLimit-Limit 与 Remaining 同处组装（调用方随时感知配额）。
    """
    headers = _rl_headers(limit, remaining)
    if records is None:
        body = json.dumps(
            {
                "result": output,
                "meta": {"flow_id": flow_id, "version": version, "duration_ms": duration_ms, **meta_extra},
            },
            ensure_ascii=False,
        )
        return StreamingResponse(iter([body]), media_type="application/json", headers=headers)
    total = len(records)
    rows, truncated = _stream_rows(records)
    meta: dict[str, Any] = {
        "flow_id": flow_id,
        "version": version,
        "duration_ms": duration_ms,
        "total": total,
        "truncated": truncated,
        **meta_extra,
    }
    if truncated:
        meta["truncated_at"] = _MAX_STREAM_ROWS
    return StreamingResponse(
        _iter_stream_rows(rows, wrapped, meta),
        media_type="application/json",
        headers=headers,
    )


def _handle_open(
    db: Session,
    flow_id: int,
    version: str,
    params: dict[str, Any],
    caller: tuple[str, Any],
    remaining: int,
    limit: int,
    accept: str,
    fmt: str | None,
    page: int | None,
    page_size: int | None,
    output_node: str | None = None,
    stream: bool = False,
    fields: list[str] | None = None,
) -> Response:
    api_key_id = caller[1].id if caller[0] == "key" else None
    # I5：stream 与分页互斥——在执行前快速失败，避免大结果集白跑一趟
    if stream and (page is not None or page_size is not None):
        raise HTTPException(
            status_code=400,
            detail="stream 与 page/page_size 互斥：大结果请用 stream=1 流式取数，分页请单独使用 page/page_size",
        )
    # L2：先落 running 行（拿 run_id 供监控页取消），执行结束复用该行写终态
    from .. import cancellation
    from ..runner import build_cancel_check, settle_run, start_run

    run = start_run(
        db,
        flow_id=flow_id,
        version=version,
        api_key_id=api_key_id,
        source="open",
        params_keys=list(params.keys()),
        params=params,
    )
    cancellation.register(run.id)
    try:
        executed = _execute(
            db, flow_id, version, params, output_node,
            cancel_check=build_cancel_check(run.id),
        )
    except HTTPException:
        # 校验/取数失败（版本 404、DSL 422、输出节点 404）：执行未开始即失败，
        # 不落运行历史（与旧行为一致）——删掉刚建的 running 行，避免残留死行
        removed = (
            db.query(FlowRun)
            .filter(
                FlowRun.id == run.id, FlowRun.flow_id == run.flow_id, FlowRun.created_at == run.created_at,
                FlowRun.status == "running", FlowRun.cancel_requested.is_not(True),
            )
            .delete(synchronize_session=False)
        )
        if removed:
            db.commit()
            raise
        # 取消请求已先落库，不能再把用户已收到取消确认的记录删掉。
        executed = {"error": "运行已取消", "cancelled": True, "duration_ms": 0, "node_sqls": None}
    finally:
        cancellation.finish(run.id)
    error = executed["error"]
    snapshot = build_snapshot(executed["output"]) if not error else None
    if settle_run(db, run, error=bool(error), cancelled=executed["cancelled"]):
        error = error if executed["cancelled"] and error else "运行已取消"
        executed["cancelled"] = True
    if error:
        if executed["cancelled"]:
            # L2：运行被用户取消——落终态 cancelled，不触发失败通知，返回 503 提示
            record_run(
                db,
                run=run,
                flow_id=flow_id,
                version=version,
                api_key_id=api_key_id,
                source="open",
                status="cancelled",
                duration_ms=executed["duration_ms"],
                error=error,
                params_keys=list(params.keys()),
                params=params,
                # Run32-B：取消前已执行节点的最终 SQL 同样回显（敏感，仅 owner/管理员可见）
                node_sqls=executed["node_sqls"],
            )
            logger.warning(
                "open api call cancelled flow_id=%s version=%s run_id=%s duration_ms=%s api_key_id=%s",
                flow_id, version, run.id, executed["duration_ms"], api_key_id,
            )
            raise HTTPException(status_code=503, detail=error)
        logger.warning(
            "open api call flow_id=%s version=%s status=error duration_ms=%s api_key_id=%s error=%s",
            flow_id,
            version,
            executed["duration_ms"],
            api_key_id,
            error[:300],
        )
        run = record_run(
            db,
            run=run,
            flow_id=flow_id,
            version=version,
            api_key_id=api_key_id,
            source="open",
            status="error",
            duration_ms=executed["duration_ms"],
            error=error,
            params_keys=list(params.keys()),
            params=params,
            # M4：失败运行也带节点级输出（含失败节点 status/error，详情抽屉可定位）
            node_outputs=executed["node_outputs"],
            # Run32-B：失败运行同样带节点最终 SQL 回显（含参数真实值——敏感，仅 owner/管理员可见）
            node_sqls=executed["node_sqls"],
            # S2：失败也打入参快照（has_detail=true）
            request_params_masked=request_params_snapshot(params),
        )
        # F7：开放端口调用失败 → 站内通知（仅已发布流程；同流程 1 小时内去重）
        from ..notify import notify_run_failed

        flow = db.get(Flow, flow_id)
        if flow is not None:
            notify_run_failed(db, flow, version=version, error=error)
            db.commit()
        # N4：错误路径也回显 run_id（响应头，保持 {"detail": ...} 体形状不变）
        raise HTTPException(
            status_code=400,
            detail=error,
            headers={"X-DataSail-Run-Id": str(run.id)},
        )

    output = executed["output"]
    records, wrapped = _extract_records(output)
    row_count = len(records) if records is not None else 0
    logger.info(
        "open api call flow_id=%s version=%s status=ok duration_ms=%s rows=%s api_key_id=%s",
        flow_id,
        version,
        executed["duration_ms"],
        row_count,
        api_key_id,
    )
    run = record_run(
        db,
        run=run,
        flow_id=flow_id,
        version=version,
        api_key_id=api_key_id,
        source="open",
        status="ok",
        duration_ms=executed["duration_ms"],
        row_count=row_count,
        params_keys=list(params.keys()),
        params=params,
        output=output,
        # M4：开放端口调用同样落节点级输出摘要
        node_outputs=executed["node_outputs"],
        # Run32-B：开放调用同样落节点最终 SQL 回显（含参数真实值——敏感，仅 owner/管理员可见）
        node_sqls=executed["node_sqls"],
        # S2：开放调用同样打详情快照（脱敏入参 / 输出预览），与试运行/定时/Webhook 一致
        request_params_masked=request_params_snapshot(params),
        output_preview=build_output_preview(output),
        result_snapshot=snapshot,
    )
    run_id = run.id  # N4：响应回显本次触发生成的 FlowRun.id

    # chart 导出：流程最终输出为「图表」节点时，返回可复用渲染的 chart 配置 JSON
    if fmt == "chart":
        chart = output.get("chart") if isinstance(output, dict) else None
        if not chart:
            raise HTTPException(
                status_code=422,
                detail="该流程输出不是图表：请在流程中使用「图表」节点作为最终输出（或去掉 format=chart）",
            )
        meta: dict[str, Any] = {
            "flow_id": flow_id,
            "version": version,
            "duration_ms": executed["duration_ms"],
            "format": "chart",
            "run_id": run_id,
            "recorded": True,
        }
        return Response(
            content=json.dumps({"result": chart, "meta": meta}, ensure_ascii=False),
            media_type="application/json",
            headers=_rl_headers(limit, remaining),
        )

    # W1 提示 + Run 13 多输出端点的 meta 附加字段（流式/默认两条路径共用）
    meta_extra: dict[str, Any] = {}
    if executed["warnings"]:
        meta_extra["warnings"] = executed["warnings"]
    if executed["outputs"]:
        meta_extra["outputs"] = sorted(executed["outputs"])
        meta_extra["output"] = output_node or "last"
    # N4：本次触发的运行记录 id 随 meta 回显，调用方可与运行历史关联
    meta_extra["run_id"] = run_id
    meta_extra["recorded"] = True

    # CSV/Excel 导出优先（输出含记录列表时；I5：超行数上限截断 + 响应头提示）
    if records is not None and (fmt in ("csv", "xlsx") or "text/csv" in (accept or "").lower()):
        total = len(records)
        rows, truncated = _stream_rows(records)
        if fmt == "xlsx":
            # Run37-A：xlsx 与 csv 同受 _MAX_STREAM_ROWS 截断保护，超限提示走同一组响应头
            return _xlsx_response(rows, flow_id, version, total=total, truncated=truncated, run_id=run_id,
                                  limit=limit, remaining=remaining)
        if truncated:
            return _csv_response(rows, flow_id, version, total=total, truncated=True, run_id=run_id,
                                 limit=limit, remaining=remaining)
        return _csv_response(records, flow_id, version, run_id=run_id, limit=limit, remaining=remaining)

    # Run35-C：fields 投影——仅作用于 JSON 响应（默认路径 + stream 路径）的记录列。
    # CSV 导出已有自己的列收集逻辑（_to_csv 按 records 收集）、chart 配置非记录形状，
    # 均不受影响；运行历史（上方 record_run）保持全量列，便于调试核对。
    if fields is not None:
        output = _project_fields(output, fields)
        records, wrapped = _extract_records(output)

    # stream=1：Transfer-Encoding: chunked，行级边序列化边 flush（超限截断，meta 提示）
    if stream:
        return _stream_response(
            output=output,
            records=records,
            wrapped=wrapped,
            flow_id=flow_id,
            version=version,
            duration_ms=executed["duration_ms"],
            remaining=remaining,
            limit=limit,
            meta_extra=meta_extra,
        )

    output, page_meta = _paginate(output, page, page_size)
    meta: dict[str, Any] = {
        "flow_id": flow_id,
        "version": version,
        "duration_ms": executed["duration_ms"],
        **page_meta,
        **meta_extra,
    }
    return Response(
        content=json.dumps({"result": output, "meta": meta}, ensure_ascii=False),
        media_type="application/json",
        headers=_rl_headers(limit, remaining),
    )


@router.post("/{flow_id}/{version}")
def open_api_post(
    flow_id: int,
    version: str,
    body: dict[str, Any],
    request: Request,
    caller=Depends(resolve_open_caller),
    db: Session = Depends(get_db),
    accept: str = Header(default=""),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=1000),
    fmt: str | None = Query(default=None, alias="format"),
    output: str | None = Query(default=None, description="多输出端点：选取输出节点 id（Run 13）"),
    stream: bool = Query(default=False, description="流式输出：大结果集用 stream=1（超 1 万行截断，meta 提示；与 page/page_size 互斥）"),
    fields: str | None = Query(default=None, description="JSON 响应字段投影：逗号分隔列名，仅保留记录中的指定列（未知列名忽略）"),
):
    # P3：公开触发端点请求体上限（DoS 防护）。Content-Length 头或已解析 body
    # 大小超限 → 413 Payload Too Large（与限流 429 区分：413 体量、429 频率）。
    t0 = time.perf_counter()
    try:
        check_trigger_body(request, body)
        remaining, limit = _authorize(caller, flow_id, db, request, version)
        resp = _handle_open(
            db, flow_id, version, body, caller, remaining, limit, accept, fmt, page, page_size, output, stream,
            fields=_parse_fields(fields),
        )
    except HTTPException as exc:
        # Run32-D：失败路径同样落审计（限流 429 / 下架 409 / 校验与执行错误 4xx/5xx），
        # 状态简记区分：429=rate_limited（含占用中），其余=error
        _audit_open(
            db, request, caller, flow_id=flow_id, version=version,
            status="rate_limited" if exc.status_code == 429 else "error",
            duration_ms=_elapsed_ms(t0),
        )
        raise
    _audit_open(
        db, request, caller, flow_id=flow_id, version=version,
        status="success", duration_ms=_elapsed_ms(t0),
    )
    return resp


@router.api_route("/{flow_id}/{version}", methods=["GET", "HEAD"])
def open_api_get(
    flow_id: int,
    version: str,
    request: Request,
    caller=Depends(resolve_open_caller),
    db: Session = Depends(get_db),
    accept: str = Header(default=""),
):
    """GET 调用：query string 即流程参数（JSON 可解析的自动转类型，数组用 ["a","b"] 写法）。

    保留参数：page / page_size（分页）、format（csv 导出）、stream（流式输出），不进入流程参数。
    """
    query = request.query_params
    params: dict[str, Any] = {}
    page = page_size = fmt = None
    output = None
    stream = False
    fields = None
    for k, v in query.items():
        if k in _RESERVED:
            if k == "fields":
                # Run35-C：保留参数，不进入流程参数；逗号分隔列名 → 投影列表
                fields = _parse_fields(v)
            elif k == "page":
                try:
                    page = max(1, int(v))
                except ValueError:
                    page = 1
            elif k == "page_size":
                try:
                    page_size = min(1000, max(1, int(v)))
                except ValueError:
                    page_size = None
            elif k == "format":
                fmt = v
            elif k == "output":
                output = v
            elif k == "stream":
                stream = v.strip().lower() in ("1", "true", "yes", "on")
        else:
            params[k] = _parse_query_value(v)
    t0 = time.perf_counter()
    try:
        remaining, limit = _authorize(caller, flow_id, db, request, version)
        resp = _handle_open(
            db, flow_id, version, params, caller, remaining, limit, accept, fmt, page, page_size, output, stream,
            fields=fields,
        )
    except HTTPException as exc:
        # Run32-D：失败路径同样落审计（限流 429 / 下架 409 / 校验与执行错误 4xx/5xx）
        _audit_open(
            db, request, caller, flow_id=flow_id, version=version,
            status="rate_limited" if exc.status_code == 429 else "error",
            duration_ms=_elapsed_ms(t0),
        )
        raise
    _audit_open(
        db, request, caller, flow_id=flow_id, version=version,
        status="success", duration_ms=_elapsed_ms(t0),
    )
    return resp


# ============ OpenAPI 3.0 文档 ============

_OPENAPI_TYPES: dict[str, dict] = {
    "string": {"type": "string"},
    "integer": {"type": "integer"},
    "float": {"type": "number"},
    "boolean": {"type": "boolean"},
    "json": {"type": "object", "additionalProperties": True},
}


def _openapi_schema_for(param: dict) -> dict:
    """start 节点参数声明 → OpenAPI schema。默认值同时作为 example（导入 Postman 即带示例）。"""
    schema = dict(_OPENAPI_TYPES.get(str(param.get("type", "string")), {}))
    desc = str(param.get("description") or "")
    if desc:
        schema["description"] = desc
    default = param.get("default")
    if default is not None:
        schema["default"] = default
        schema["example"] = default
    return schema


def _start_params(dsl: dict) -> list[dict]:
    for n in dsl.get("nodes", []):
        if n.get("type") == "start":
            return list(n.get("config", {}).get("params", []))
    return []


def _output_fields(dsl: dict) -> list[dict]:
    """output 节点字段（as 别名优先），返回 [{"name": 别名, "source": 原字段}]。"""
    for n in dsl.get("nodes", []):
        if n.get("type") == "output":
            return [
                {
                    "name": f.get("as") or f.get("field"),
                    "source": f.get("field"),
                }
                for f in n.get("config", {}).get("fields", [])
            ]
    return []


def _generate_openapi(flow: Flow, dsl: dict, version: str) -> dict:
    """按 start 节点参数生成请求 schema、按 output 节点字段生成响应 schema 的 OpenAPI 3.0 文档。"""
    params = _start_params(dsl)
    fields = _output_fields(dsl)
    path = f"/api/open/{flow.id}/{version}"

    desc = (
        f"调用已发布流程「{flow.name}」版本 {version}。\n\n"
        "- POST：请求体即流程参数（JSON 对象）\n"
        '- GET：query string 即流程参数（JSON 可解析的值自动转类型，数组用 ["a","b"] 写法）\n'
        "- 鉴权：请求头 `Authorization: Bearer <API Key>`，或备用 `X-API-Key: <API Key>`\n"
        "- 输出：`result` 为 `{records: [...], count: N}`，`meta` 含耗时与分页信息\n"
        "- 导出：`?format=csv` 或 `Accept: text/csv` 可将列表输出导出为 CSV\n"
        "- 大结果：`?stream=1` 流式输出（Transfer-Encoding: chunked），超 1 万行截断，"
        "`meta` 返回 total/truncated/truncated_at；与分页互斥，CSV 导出同受行数上限保护\n"
        "- 字段投影：`?fields=列1,列2`（逗号分隔）仅保留 JSON 响应记录的指定列，未知列名忽略，"
        "不影响 CSV/chart/分页"
    )
    if not params:
        desc += "\n\n本流程未声明开始节点参数，直接调用即可。"

    # 请求参数 schema（来自 start 节点）
    body_props = {p["name"]: _openapi_schema_for(p) for p in params}
    body_required = [p["name"] for p in params if p.get("required")]
    request_body = None
    if body_props:
        body_schema: dict[str, Any] = {"type": "object", "properties": body_props}
        if body_required:
            body_schema["required"] = body_required
        example = {p["name"]: p.get("default") for p in params if p.get("default") is not None}
        content: dict[str, Any] = {"schema": body_schema}
        if example:
            content["example"] = example
        request_body = {
            "required": True,
            "content": {"application/json": content},
        }

    query_params = [
        {
            "name": p["name"],
            "in": "query",
            "required": bool(p.get("required")),
            "description": p.get("description") or "",
            "schema": _openapi_schema_for(p),
        }
        for p in params
    ]
    query_params += [
        {
            "name": "page",
            "in": "query",
            "required": False,
            "description": "分页页码（输出为列表时生效）",
            "schema": {"type": "integer", "minimum": 1},
        },
        {
            "name": "page_size",
            "in": "query",
            "required": False,
            "description": "每页条数（1-1000）",
            "schema": {"type": "integer", "minimum": 1, "maximum": 1000},
        },
        {
            "name": "format",
            "in": "query",
            "required": False,
            "description": "输出为列表时导出 CSV",
            "schema": {"type": "string", "enum": ["csv"]},
        },
        {
            "name": "stream",
            "in": "query",
            "required": False,
            "description": "流式输出：大结果集用 stream=1（响应 Transfer-Encoding: chunked，超 1 万行截断，"
            "meta 返回 total/truncated/truncated_at；与 page/page_size 互斥）",
            "schema": {"type": "boolean"},
        },
        {
            "name": "fields",
            "in": "query",
            "required": False,
            "description": "JSON 响应字段投影：逗号分隔列名，仅保留记录中的指定列（未知列名忽略，不影响 CSV/chart/分页）",
            "schema": {"type": "string"},
        },
    ]

    # 响应 schema（来自 output 节点字段）
    record_schema: dict[str, Any] = {"type": "object"}
    if fields:
        record_schema["properties"] = {f["name"]: {} for f in fields}
    response_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "result": {
                "type": "object",
                "properties": {
                    "records": {"type": "array", "items": record_schema},
                    "count": {"type": "integer", "description": "记录行数"},
                },
            },
            "meta": {
                "type": "object",
                "properties": {
                    "flow_id": {"type": "integer"},
                    "version": {"type": "string"},
                    "duration_ms": {"type": "integer", "description": "耗时（毫秒）"},
                    "run_id": {"type": "integer", "description": "本次触发写入的运行记录 id（与「运行监控」列表对应，可关联查询）"},
                    "recorded": {"type": "boolean", "description": "本次调用是否已写入运行历史（恒为 true）"},
                    "total": {"type": "integer", "description": "总行数（分页或流式时返回）"},
                    "page": {"type": "integer"},
                    "page_size": {"type": "integer"},
                    "truncated": {"type": "boolean", "description": "流式输出超过行数上限被截断"},
                    "truncated_at": {"type": "integer", "description": "截断位置（行数）"},
                },
            },
        },
        "required": ["result", "meta"],
    }

    operation: dict[str, Any] = {
        "summary": f"调用流程「{flow.name}」",
        "description": desc,
        "parameters": query_params,
        "responses": {
            "200": {
                "description": "成功",
                "content": {"application/json": {"schema": response_schema}},
            },
            "400": {
                "description": "执行错误（参数校验/SQL 失败等）",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        }
                    }
                },
            },
            "401": {"description": "缺少/无效 API Key 或登录凭证"},
            "403": {"description": "Key 被禁用 / 已过期 / 无权访问该流程"},
            "413": {"description": "触发请求体超过上限（默认 1MB，可配置 DATASAIL_MAX_TRIGGER_BODY_BYTES）"},
            "429": {"description": "触发限流"},
        },
    }
    post_op = dict(operation)
    if request_body is not None:
        post_op["requestBody"] = request_body

    return {
        "openapi": "3.0.3",
        "info": {
            "title": f"{flow.name}（DataSail 数据端口）",
            "description": flow.description or f"DataSail 流程「{flow.name}」发布的开放数据端口。",
            "version": version,
        },
        "servers": [
            {
                "url": "/",
                "description": "DataSail 服务（相对路径，导入 Postman 后请设置 baseUrl）",
            }
        ],
        "paths": {
            path: {
                "parameters": [
                    {
                        "name": "flow_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    },
                    {
                        "name": "version",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                        "description": "已发布版本号（如 v1）",
                    },
                ],
                "post": post_op,
                "get": operation,
            }
        },
        "components": {
            "securitySchemes": {
                "ApiKeyBearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "API Key 明文（创建时仅显示一次），如 ds_live_xxx",
                },
                "ApiKeyHeader": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-API-Key",
                    "description": "备用：将 API Key 放入 X-API-Key 请求头",
                },
            },
            "schemas": {"OpenResponse": response_schema},
        },
        "security": [{"ApiKeyBearer": []}, {"ApiKeyHeader": []}],
    }


@router.get("/{flow_id}/{version}/openapi.json")
def openapi_doc(
    flow_id: int,
    version: str,
    request: Request,
    caller=Depends(resolve_open_caller),
    db: Session = Depends(get_db),
):
    """OpenAPI 3.0 文档：参数 schema 来自 start 节点声明，响应 schema 来自 output 节点字段。

    持有有效 API Key 的调用者或登录态用户均可访问（Key 不占限流额度）。
    可直接导入 Postman / 生成 SDK。
    Run32-D：文档访问同样落审计（action=open_doc，与执行共用节流语义：
    同调用方+流程每分钟最多 1 条）。
    """
    t0 = time.perf_counter()
    try:
        _authorize_doc(caller, flow_id, db, request)
        flow, dsl = _load_version(db, flow_id, version)
        doc = _generate_openapi(flow, dsl, version)
    except HTTPException as exc:
        _audit_open(
            db, request, caller, flow_id=flow_id, version=version,
            status="rate_limited" if exc.status_code == 429 else "error",
            duration_ms=_elapsed_ms(t0), action="open_doc",
        )
        raise
    _audit_open(
        db, request, caller, flow_id=flow_id, version=version,
        status="success", duration_ms=_elapsed_ms(t0), action="open_doc",
    )
    return doc
