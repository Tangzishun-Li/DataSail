"""开放数据端口：/api/open/{flow_id}/{version}，API Key 鉴权 + 限流。

支持：
- POST：请求体即流程参数（默认方式）
- GET：query string 即流程参数（?status=PAID&ids=["1","2"]，JSON 可解析的值自动转类型）
- 分页：?page=2&page_size=10，仅当流程输出为列表时生效，meta 返回 total/page/page_size
- CSV 导出：Accept: text/csv 或 ?format=csv，输出列表时返回 CSV 下载文件
- 图表导出：?format=chart，流程最终输出为「图表」节点时返回 chart 配置 JSON（前端可直接渲染）
- 运行历史：每次调用（含限流拒绝）写入 flow_runs 表，供「运行监控」查询
"""
from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from ..datasource import build_engine_map
from ..db import get_db
from ..engine.dsl import Edge, Flow as FlowModel, Node
from ..engine.engine import Engine
from ..engine.validator import validate
from ..models import DataSource, Flow, FlowRun, FlowVersion
from ..ratelimit import check_rate_limit
from .deps import resolve_api_key

router = APIRouter(prefix="/api/open", tags=["open"])

logger = logging.getLogger(__name__)

# 保留参数：不进入流程参数，用于控制端口行为本身
_RESERVED = {"page", "page_size", "format", "output"}


def _record(
    db: Session,
    *,
    flow_id: int | None,
    version: str,
    api_key_id: int | None,
    source: str = "open",
    status: str = "ok",
    duration_ms: int = 0,
    error: str = "",
    row_count: int = 0,
    params_keys: list[str] | None = None,
    params: dict | None = None,
    output: Any = None,
    node_outputs: dict | None = None,
    node_durations: dict | None = None,
) -> None:
    db.add(
        FlowRun(
            flow_id=flow_id,
            version=version,
            api_key_id=api_key_id,
            source=source,
            status=status,
            duration_ms=duration_ms,
            error=error[:2000],
            row_count=row_count,
            params_keys=params_keys or [],
            params=params,
            output=output,
            node_outputs=node_outputs,
            node_durations=node_durations,
        )
    )
    db.commit()


def _check_key(api_key, flow_id: int, db: Session) -> int:
    """Key 有效性 + 作用域 + 限流。通过则返回剩余额度，失败抛 HTTPException 并记录。"""
    if not api_key.enabled:
        raise HTTPException(status_code=403, detail="API Key 已禁用")
    if api_key.expires_at:
        exp = api_key.expires_at
        if exp.tzinfo is None:  # SQLite 返回 naive datetime，视为 UTC
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="API Key 已过期")
    if api_key.flow_id is not None and api_key.flow_id != flow_id:
        raise HTTPException(status_code=403, detail="API Key 无权访问该流程")
    allowed, remaining = check_rate_limit(
        f"key:{api_key.key_hash[:16]}", api_key.rate_limit_per_minute
    )
    if not allowed:
        logger.warning(
            "open api call rate_limited flow_id=%s api_key_id=%s",
            api_key.flow_id,
            api_key.id,
        )
        _record(
            db,
            flow_id=api_key.flow_id,  # 限流发生在取版本前，用作用域绑定的流程兜底
            version="",
            api_key_id=api_key.id,
            status="rate_limited",
            params_keys=[],
        )
        raise HTTPException(status_code=429, detail="请求过于频繁，触发限流")
    return remaining


def _load_version(db: Session, flow_id: int, version: str) -> tuple[Flow, dict]:
    flow = db.get(Flow, flow_id)
    if not flow:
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
        f = FlowModel(
            id=flow.id,
            name=flow.name,
            nodes=[Node(**n) for n in dsl.get("nodes", [])],
            edges=[Edge(**e) for e in dsl.get("edges", [])],
        )
        validate(f)
        from ..engine.sqlguard import validate_readonly_sql

        for n in f.nodes:
            if n.type == "sql_source":
                validate_readonly_sql(n.config.get("sql", ""))
        return f
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc


def _execute(db: Session, flow_id: int, version: str, params: dict[str, Any], output_node: str | None = None) -> dict:
    """加载版本 → 校验 → 执行。返回 {output, outputs, duration_ms, error}。

    output_node 非空时（Run 13 多输出端点 ?output=<node_id>），返回指定输出节点的结果；
    否则返回最后执行的输出节点（与旧行为一致）。
    """
    flow, dsl = _load_version(db, flow_id, version)
    f = _build_flow(flow, dsl)
    datasources = db.query(DataSource).all()
    engine_map = build_engine_map(datasources)
    from ..models import FileAsset

    def _file_provider(file_id: int) -> bytes:
        asset = db.get(FileAsset, file_id)
        if asset is None:
            raise RuntimeError(f"文件 #{file_id} 不存在")
        return asset.content

    engine = Engine(
        connection_provider=lambda ds_id: engine_map[ds_id],
        file_provider=_file_provider,
    )
    result = engine.run(f, params)
    outputs = {nid: out for nid, out in result.outputs.items()}
    if output_node:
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


def _csv_response(records: list[dict], flow_id: int, version: str) -> Response:
    body = "\ufeff" + _to_csv(records)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="flow_{flow_id}_{version}.csv"'
        },
    )


def _handle_open(
    db: Session,
    flow_id: int,
    version: str,
    params: dict[str, Any],
    api_key,
    remaining: int,
    accept: str,
    fmt: str | None,
    page: int | None,
    page_size: int | None,
    output_node: str | None = None,
) -> Response:
    executed = _execute(db, flow_id, version, params, output_node)
    error = executed["error"]
    if error:
        logger.warning(
            "open api call flow_id=%s version=%s status=error duration_ms=%s api_key_id=%s error=%s",
            flow_id,
            version,
            executed["duration_ms"],
            api_key.id,
            error[:300],
        )
        _record(
            db,
            flow_id=flow_id,
            version=version,
            api_key_id=api_key.id,
            status="error",
            duration_ms=executed["duration_ms"],
            error=error,
            params_keys=list(params.keys()),
            params=params,
        )
        raise HTTPException(status_code=400, detail=error)

    output = executed["output"]
    records, wrapped = _extract_records(output)
    row_count = len(records) if records is not None else 0
    logger.info(
        "open api call flow_id=%s version=%s status=ok duration_ms=%s rows=%s api_key_id=%s",
        flow_id,
        version,
        executed["duration_ms"],
        row_count,
        api_key.id,
    )
    _record(
        db,
        flow_id=flow_id,
        version=version,
        api_key_id=api_key.id,
        status="ok",
        duration_ms=executed["duration_ms"],
        row_count=row_count,
        params_keys=list(params.keys()),
        params=params,
        output=output,
    )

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
        }
        return Response(
            content=json.dumps({"result": chart, "meta": meta}, ensure_ascii=False),
            media_type="application/json",
            headers={"X-RateLimit-Remaining": str(remaining)},
        )

    # CSV 导出优先（输出含记录列表时）
    if records is not None and _wants_csv(accept, fmt):
        return _csv_response(records, flow_id, version)

    output, page_meta = _paginate(output, page, page_size)
    meta: dict[str, Any] = {
        "flow_id": flow_id,
        "version": version,
        "duration_ms": executed["duration_ms"],
        **page_meta,
    }
    # Run 13 多输出端点：列出全部输出节点（用 ?output=<node_id> 选取）
    if executed["outputs"]:
        meta["outputs"] = sorted(executed["outputs"])
        meta["output"] = output_node or "last"
    return Response(
        content=json.dumps({"result": output, "meta": meta}, ensure_ascii=False),
        media_type="application/json",
        headers={"X-RateLimit-Remaining": str(remaining)},
    )


def _wants_csv(accept: str, fmt: str | None) -> bool:
    return fmt == "csv" or "text/csv" in (accept or "").lower()


@router.post("/{flow_id}/{version}")
def open_api_post(
    flow_id: int,
    version: str,
    body: dict[str, Any],
    api_key=Depends(resolve_api_key),
    db: Session = Depends(get_db),
    accept: str = Header(default=""),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=1000),
    fmt: str | None = Query(default=None, alias="format"),
    output: str | None = Query(default=None, description="多输出端点：选取输出节点 id（Run 13）"),
):
    remaining = _check_key(api_key, flow_id, db)
    return _handle_open(
        db, flow_id, version, body, api_key, remaining, accept, fmt, page, page_size, output
    )


@router.api_route("/{flow_id}/{version}", methods=["GET", "HEAD"])
def open_api_get(
    flow_id: int,
    version: str,
    request: Request,
    api_key=Depends(resolve_api_key),
    db: Session = Depends(get_db),
    accept: str = Header(default=""),
):
    """GET 调用：query string 即流程参数（JSON 可解析的自动转类型，数组用 ["a","b"] 写法）。

    保留参数：page / page_size（分页）、format（csv 导出），不进入流程参数。
    """
    query = request.query_params
    params: dict[str, Any] = {}
    page = page_size = fmt = None
    output = None
    for k, v in query.items():
        if k in _RESERVED:
            if k == "page":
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
        else:
            params[k] = _parse_query_value(v)
    remaining = _check_key(api_key, flow_id, db)
    return _handle_open(
        db, flow_id, version, params, api_key, remaining, accept, fmt, page, page_size, output
    )
