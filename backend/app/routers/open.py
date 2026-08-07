"""开放数据端口：POST /api/open/{flow_id}/{version}，API Key 鉴权 + 限流。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..datasource import build_engine_map
from ..db import get_db
from ..engine.dsl import Edge, Flow as FlowModel, Node
from ..engine.engine import Engine
from ..engine.validator import validate
from ..models import DataSource, Flow, FlowVersion
from ..ratelimit import check_rate_limit
from .deps import resolve_api_key

router = APIRouter(prefix="/api/open", tags=["open"])


@router.post("/{flow_id}/{version}")
def open_api(
    flow_id: int,
    version: str,
    body: dict[str, Any],
    api_key=Depends(resolve_api_key),
    db: Session = Depends(get_db),
):
    # 1. Key 有效性：启用、未过期
    if not api_key.enabled:
        raise HTTPException(status_code=403, detail="API Key 已禁用")
    if api_key.expires_at:
        exp = api_key.expires_at
        if exp.tzinfo is None:  # SQLite 返回 naive datetime，视为 UTC
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="API Key 已过期")
    # 2. 作用域：绑定流程必须匹配
    if api_key.flow_id is not None and api_key.flow_id != flow_id:
        raise HTTPException(status_code=403, detail="API Key 无权访问该流程")
    # 3. 限流（按 key 哈希计数，天然隔离不同 Key）
    allowed, remaining = check_rate_limit(
        f"key:{api_key.key_hash[:16]}", api_key.rate_limit_per_minute
    )
    if not allowed:
        raise HTTPException(status_code=429, detail="请求过于频繁，触发限流")

    # 4. 取版本 DSL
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
    dsl = version_row.dsl

    # 5. 校验 + 执行
    try:
        f = FlowModel(
            id=flow_id,
            name=flow.name,
            nodes=[Node(**n) for n in dsl.get("nodes", [])],
            edges=[Edge(**e) for e in dsl.get("edges", [])],
        )
        validate(f)
        from ..engine.sqlguard import validate_readonly_sql

        for n in f.nodes:
            if n.type == "sql_source":
                validate_readonly_sql(n.config.get("sql", ""))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc

    datasources = db.query(DataSource).all()
    engine_map = build_engine_map(datasources)
    engine = Engine(connection_provider=lambda ds_id: engine_map[ds_id])
    result = engine.run(f, body)
    if result.error:
        raise HTTPException(status_code=400, detail=result.error)
    return {"result": result.output, "meta": {"flow_id": flow_id, "version": version, "duration_ms": result.duration_ms}}
