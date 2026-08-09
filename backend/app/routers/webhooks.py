"""Webhook 触发运行（Run 13）：无鉴权 URL 即可触发流程运行。

- POST /api/flows/{flow_id}/webhook：生成/替换 webhook（每次生成使旧 URL 立即失效）
- GET  /api/flows/{flow_id}/webhook：当前状态（仅前缀，不含 token 明文）
- DELETE /api/flows/{flow_id}/webhook：撤销
- POST /api/webhook/{token}：公开触发（不鉴权，token 即密钥）——以请求体为参数
  运行流程「最新已发布版本」，运行记录 source=webhook。
"""
from __future__ import annotations

import hashlib
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..datasource import build_engine_map
from ..db import get_db
from ..engine.dsl import Edge, Flow as FlowModel, Node
from ..engine.engine import Engine
from ..engine.validator import validate
from ..models import DataSource, Flow, FlowRun, FlowVersion, FlowWebhook, User
from ..run_snapshot import output_preview as build_output_preview
from ..run_snapshot import request_params_snapshot
from .deps import get_current_user, get_owned_or_404

router = APIRouter(tags=["webhook"])


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _row(w: FlowWebhook, base_url: str = "") -> dict:
    return {
        "token_prefix": w.token_prefix,
        "enabled": w.enabled,
        "url": f"{base_url}/api/webhook/{w.token_prefix}…",
        "created_at": w.created_at.isoformat() if w.created_at else None,
    }


# ---------- 管理（归属隔离） ----------

@router.post("/api/flows/{flow_id}/webhook")
def create_webhook(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """生成 webhook（已有则替换，旧 URL 立即失效）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.current_version:
        raise HTTPException(status_code=400, detail="请先发布流程，再生成 Webhook 触发链接")
    token = secrets.token_urlsafe(24)
    prefix = token[:8]
    if flow.webhook:
        db.delete(flow.webhook)
        db.flush()
    db.add(FlowWebhook(
        flow_id=flow.id,
        token_hash=_hash_token(token),
        token_prefix=prefix,
        enabled=True,
        created_by=user.id,
    ))
    db.commit()
    return {"token": token, "url": f"/api/webhook/{token}"}


@router.get("/api/flows/{flow_id}/webhook")
def get_webhook(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.webhook:
        raise HTTPException(status_code=404, detail="尚未生成 Webhook")
    return _row(flow.webhook)


@router.delete("/api/flows/{flow_id}/webhook", status_code=204)
def revoke_webhook(
    flow_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.webhook:
        db.delete(flow.webhook)
        db.commit()


# ---------- 公开触发 ----------

def _row_count(output: Any) -> int:
    if isinstance(output, list):
        return len(output)
    if isinstance(output, dict) and isinstance(output.get("records"), list):
        return len(output["records"])
    return 0


@router.post("/api/webhook/{token}")
async def trigger_webhook(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """POST /api/webhook/{token}：以请求体为参数运行最新已发布版本。"""
    w = db.query(FlowWebhook).filter(FlowWebhook.token_hash == _hash_token(token)).first()
    if w is None or not w.enabled:
        raise HTTPException(status_code=404, detail="Webhook 不存在或已停用")
    flow = db.get(Flow, w.flow_id)
    if flow is None or not flow.current_version:
        raise HTTPException(status_code=404, detail="流程不存在或未发布")
    version_row = (
        db.query(FlowVersion)
        .filter(FlowVersion.flow_id == flow.id, FlowVersion.version == flow.current_version)
        .first()
    )
    if version_row is None:
        raise HTTPException(status_code=404, detail=f"版本 {flow.current_version} 不存在")

    try:
        body = await request.json()
        params = body if isinstance(body, dict) else {}
    except Exception:  # noqa: BLE001
        params = {}

    dsl = version_row.dsl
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
    db.add(
        FlowRun(
            flow_id=flow.id,
            version=flow.current_version,
            source="webhook",
            status="ok" if not result.error else "error",
            duration_ms=result.duration_ms,
            error=result.error or "",
            row_count=_row_count(result.output),
            params_keys=list(params.keys()),
            params=params,
            output=result.output,
            node_durations=result.node_durations,
            # S2：Webhook 同样打详情快照（脱敏入参 / 输出预览）
            request_params_masked=request_params_snapshot(params),
            output_preview=build_output_preview(result.output),
        )
    )
    db.commit()
    if result.error:
        raise HTTPException(status_code=400, detail=result.error)
    return {"output": result.output, "duration_ms": result.duration_ms}
