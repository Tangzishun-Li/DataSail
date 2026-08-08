"""流程管理：CRUD + 发布（版本化）+ debug run + 导出/导入 + 只读分享。
归属隔离：普通用户仅见自己的流程。"""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..datasource import build_engine_map
from ..db import get_db
from ..engine.dsl import Edge, Flow as FlowModel, Node
from ..engine.engine import Engine
from ..engine.validator import DslValidationError, topological_order, validate
from ..models import DataSource, Flow, FlowRun, FlowShare, FlowVersion, User
from ..schemas import DebugRunRequest, FlowOut, FlowPatch, FlowSave
from ..share import (
    default_expiry,
    hash_token,
    is_expired,
    make_share_token,
    now_utc,
    remap_datasource_refs,
    sanitize_for_import,
    sanitize_for_share,
)
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/flows", tags=["flows"])


def _next_version(current: str) -> str:
    n = int(current.lstrip("v").split(".")[0]) if current else 0
    return f"v{n + 1}"


def _engine_for(db: Session, user: User) -> Engine:
    """引擎映射只看用户可见的数据源（管理员全量，普通用户仅自己的）。

    惰性 provider：流程不含 sql_source（如 CSV/HTTP/常量流程）时无需任何数据源即可运行；
    只有真正执行 sql_source 且数据源缺失/无权访问时才报错。
    """
    q = db.query(DataSource)
    if not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    datasources = q.all()
    engine_map = build_engine_map(datasources)

    def provider(ds_id: int):
        if ds_id not in engine_map:
            raise RuntimeError(f"数据源 #{ds_id} 不存在或无权访问，请先到「数据源」页创建/检查")
        return engine_map[ds_id]

    return Engine(connection_provider=provider)


def _dsl_to_flow(flow: Flow, dsl: dict, allow_empty: bool = False) -> FlowModel:
    try:
        f = FlowModel(
            id=flow.id,
            name=flow.name,
            nodes=[Node(**n) for n in dsl.get("nodes", [])],
            edges=[Edge(**e) for e in dsl.get("edges", [])],
        )
        if not allow_empty:
            validate(f)
        else:
            # 空 DSL（新建流程）：跳过「至少一个节点」校验，其余结构校验保留
            ids = [n.id for n in f.nodes]
            if len(ids) != len(set(ids)):
                raise DslValidationError("节点 id 必须唯一")
            if f.nodes:
                topological_order(f)
        # 早拦截：所有 sql_source 节点的 SQL 必须是只读 SELECT
        from ..engine.sqlguard import validate_readonly_sql

        for n in f.nodes:
            if n.type == "sql_source":
                validate_readonly_sql(n.config.get("sql", ""))
        return f
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"DSL 校验失败: {exc}") from exc


@router.get("", response_model=list[FlowOut])
def list_flows(
    archived: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(Flow)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    if not archived:
        q = q.filter(Flow.archived.is_(False))
    return q.order_by(Flow.id.desc()).all()


@router.post("", response_model=FlowOut, status_code=201)
def create_flow(body: FlowSave, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _dsl_to_flow(Flow(id=0, name=body.name), body.dsl, allow_empty=True)  # 先校验（允许空画布起步）
    flow = Flow(name=body.name, description=body.description, dsl=body.dsl, owner_id=user.id)
    db.add(flow)
    db.flush()
    write_audit(db, user, "create", "flow", flow.id, {"name": flow.name}, ip=client_ip(request))
    db.commit()
    db.refresh(flow)
    return flow


@router.get("/{flow_id}", response_model=FlowOut)
def get_flow(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return get_owned_or_404(db, Flow, flow_id, user)


@router.get("/{flow_id}/dsl")
def get_flow_dsl(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return flow.dsl


@router.put("/{flow_id}", response_model=FlowOut)
def update_flow(flow_id: int, body: FlowSave, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _dsl_to_flow(flow, body.dsl, allow_empty=True)  # 先校验（允许空画布保存，校验后置到发布/试运行）
    flow.name = body.name
    flow.description = body.description
    flow.dsl = body.dsl
    write_audit(db, user, "update", "flow", flow.id, {"name": flow.name}, ip=client_ip(request))
    db.commit()
    db.refresh(flow)
    return flow


@router.delete("/{flow_id}", status_code=204)
def delete_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    name = flow.name
    db.delete(flow)
    write_audit(db, user, "delete", "flow", flow.id, {"name": name}, ip=client_ip(request))
    db.commit()


@router.patch("/{flow_id}", response_model=FlowOut)
def patch_flow(
    flow_id: int,
    body: FlowPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列表页局部操作：重命名 / 改描述 / 归档 / 取消归档。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    changed: list[str] = []
    if body.name is not None:
        flow.name = body.name.strip() or flow.name
        changed.append("name")
    if body.description is not None:
        flow.description = body.description
        changed.append("description")
    if body.archived is not None:
        flow.archived = body.archived
        changed.append("archived")
    write_audit(
        db, user, "update", "flow", flow.id,
        {"name": flow.name, "changed": changed, "archived": flow.archived},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(flow)
    return flow


@router.post("/{flow_id}/duplicate", response_model=FlowOut, status_code=201)
def duplicate_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """复制流程：新 id、新 dsl（节点 id 全部重生成，避免与源流程冲突）、草稿态。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    dsl = _regen_ids(flow.dsl)
    copy = Flow(
        name=f"{flow.name}（副本）",
        description=flow.description,
        dsl=dsl,
        archived=False,
        owner_id=user.id,
    )
    db.add(copy)
    db.flush()
    write_audit(
        db, user, "duplicate", "flow", copy.id,
        {"name": copy.name, "source_id": flow.id}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(copy)
    return copy


def _regen_ids(dsl: dict) -> dict:
    """深拷贝并重生成所有节点/连线 id；连线引用同步映射。"""
    import copy as _copy
    import time as _time

    d = _copy.deepcopy(dsl)
    mapping: dict[str, str] = {}
    nodes: list[dict] = []
    stamp = int(_time.time() * 1000)
    for i, n in enumerate(d.get("nodes", [])):
        old = n["id"]
        new = f"n{stamp}{i}"
        mapping[old] = new
        n["id"] = new
        if n.get("position"):
            n["position"] = {
                "x": int(n["position"].get("x", 0)) + 40,
                "y": int(n["position"].get("y", 0)) + 40,
            }
        nodes.append(n)
    d["nodes"] = nodes
    for e in d.get("edges", []):
        e["source"] = mapping.get(e["source"], e["source"])
        e["target"] = mapping.get(e["target"], e["target"])
    # join 节点左右表引用同步
    for n in d["nodes"]:
        if n.get("type") == "join":
            cfg = n.setdefault("config", {})
            cfg["left_node"] = mapping.get(cfg.get("left_node", ""), cfg.get("left_node", ""))
            cfg["right_node"] = mapping.get(cfg.get("right_node", ""), cfg.get("right_node", ""))
    return d


@router.post("/{flow_id}/publish")
def publish_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.dsl.get("nodes"):
        raise HTTPException(status_code=400, detail="流程为空，无法发布：请先在画布中添加节点")
    version = _next_version(flow.current_version)
    db.add(FlowVersion(flow_id=flow.id, version=version, dsl=flow.dsl))
    flow.current_version = version
    write_audit(
        db, user, "publish", "flow", flow.id,
        {"name": flow.name, "version": version}, ip=client_ip(request),
    )
    db.commit()
    return {"flow_id": flow.id, "version": version, "url": f"/api/open/{flow.id}/{version}"}


@router.get("/{flow_id}/versions")
def list_versions(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    return [
        {"version": v.version, "created_at": v.created_at.isoformat() if v.created_at else None}
        for v in sorted(flow.versions, key=lambda x: x.version)
    ]


@router.post("/{flow_id}/debug-run")
def debug_run(
    flow_id: int,
    body: DebugRunRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.dsl.get("nodes"):
        raise HTTPException(status_code=400, detail="流程为空，无法试运行：请先在画布中添加节点")
    engine = _engine_for(db, user)
    f = _dsl_to_flow(flow, flow.dsl)
    result = engine.run(f, body.params)
    node_outputs = {
        nid: {"schema": [c.model_dump() for c in df.schema], "records": df.records}
        for nid, df in result.node_outputs.items()
    }
    row_count = 0
    if isinstance(result.output, list):
        row_count = len(result.output)
    elif isinstance(result.output, dict) and isinstance(result.output.get("records"), list):
        row_count = len(result.output["records"])
    # 试运行同样写入运行历史（status=error 也记录，方便排查）
    db.add(
        FlowRun(
            flow_id=flow_id,
            version="draft",
            source="debug",
            status="ok" if not result.error else "error",
            duration_ms=result.duration_ms,
            error=result.error or "",
            row_count=row_count,
            params_keys=list((body.params or {}).keys()),
            node_outputs=node_outputs,
        )
    )
    db.commit()
    if result.error:
        raise HTTPException(status_code=400, detail=result.error)
    return {
        "output": result.output,
        "duration_ms": result.duration_ms,
        "node_outputs": node_outputs,
    }


# ============ C2 流程导出 / 导入 / 只读分享 ============

EXPORT_FORMAT = "datasail-flow"
EXPORT_FORMAT_VERSION = 1


def _safe_filename(name: str) -> str:
    """文件名清洗：去掉路径分隔符与特殊字符，防止下载时被利用。"""
    return re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", name).strip("._") or "flow"


@router.get("/{flow_id}/export")
def export_flow(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """导出完整流程包：DSL（含字段字典）+ 备注 + 版本说明，供跨环境迁移/备份。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    payload = {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "exported_at": now_utc().isoformat(),
        "exported_by": user.username,
        "flow": {
            "name": flow.name,
            "description": flow.description,
            "dsl": flow.dsl,  # 含 field_notes（字段字典）
            "current_version": flow.current_version,
            "versions": [
                {"version": v.version, "created_at": v.created_at.isoformat() if v.created_at else None}
                for v in sorted(flow.versions, key=lambda x: x.version)
            ],
        },
    }
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            # 中文文件名用 RFC 5987 filename*（HTTP 头只能 latin-1，直接放中文会炸）
            "Content-Disposition": (
                f"attachment; filename=\"flow.json\"; filename*=UTF-8''"
                f"{urllib.parse.quote(_safe_filename(flow.name))}"
            )
        },
    )


def _unique_import_name(db: Session, user: User, base: str) -> str:
    """同 owner 命名空间内名称冲突自动加后缀：名称（导入）、名称（导入2）…"""
    q = db.query(Flow.name)
    if user.is_admin:
        names = {r[0] for r in q.all()}
    else:
        names = {r[0] for r in q.filter(Flow.owner_id == user.id).all()}
    if base not in names:
        return base
    candidates = [f"{base}（导入）"] + [f"{base}（导入{i}）" for i in range(2, 100)]
    for candidate in candidates:
        if candidate not in names:
            return candidate
    return f"{base}（导入{int(now_utc().timestamp())}）"


def _extract_import_package(data: dict) -> tuple[str, str, dict]:
    """从导入文件解析 (name, description, dsl)。

    兼容三种形态：完整导出包（format=datasail-flow）/ 分享视图载荷
    （{name, description, dsl}）/ 裸 DSL（{nodes, edges}）。
    """
    if not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="导入文件不是有效的 JSON 对象")
    dsl: Any = None
    name = ""
    description = ""
    if data.get("format") == EXPORT_FORMAT:
        flow_data = data.get("flow")
        if not isinstance(flow_data, dict):
            raise HTTPException(status_code=422, detail="导出包缺少 flow 字段")
        dsl = flow_data.get("dsl")
        name = str(flow_data.get("name") or "").strip()
        description = str(flow_data.get("description") or "")
    elif isinstance(data.get("dsl"), dict):
        dsl = data["dsl"]
        name = str(data.get("name") or "").strip()
        description = str(data.get("description") or "")
    elif isinstance(data.get("nodes"), list):
        dsl = data
    if not isinstance(dsl, dict) or not isinstance(dsl.get("nodes"), list):
        raise HTTPException(status_code=422, detail="导入文件缺少 DSL（nodes/edges）")
    return name or "导入的流程", description, dsl


@router.post("/import", status_code=201)
async def import_flow(
    file: UploadFile = File(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """导入流程包：校验 DSL 完整性 → 脱敏（敏感键 + 不可见数据源引用）
    → 创建新流程（名称冲突自动加后缀，owner 为导入者）。"""
    raw = await file.read()
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"导入文件不是有效的 JSON: {exc}") from exc

    name, description, dsl = _extract_import_package(data)

    # 1) 敏感键擦除（防凭据随导入文件进入系统）
    dsl, warnings = sanitize_for_import(dsl)
    # 2) 数据源引用重映射：仅保留导入者可见的数据源
    q = db.query(DataSource)
    if not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    visible = {ds.id for ds in q.all()}
    dsl, ds_warnings = remap_datasource_refs(dsl, visible)
    warnings.extend(ds_warnings)
    # 3) DSL 完整性校验（拓扑/环/join 引用 + SQL 只读）
    _dsl_to_flow(Flow(id=0, name=name), dsl)
    # 4) 名称冲突自动加后缀
    name = _unique_import_name(db, user, name)

    flow = Flow(name=name, description=description, dsl=dsl, owner_id=user.id)
    db.add(flow)
    db.flush()
    write_audit(
        db, user, "import", "flow", flow.id,
        {"name": flow.name, "warnings": len(warnings)}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(flow)
    return {"flow": FlowOut.model_validate(flow), "warnings": warnings}


@router.post("/{flow_id}/share")
def share_flow(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """生成只读分享链接（默认 7 天过期）。已有分享则直接替换（旧链接立即失效）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    renewed = flow.share is not None
    token, prefix, token_hash = make_share_token()
    # 每个流程同时只保留一个分享：重发即撤销旧链接
    if flow.share:
        db.delete(flow.share)
        db.flush()
    db.add(FlowShare(
        flow_id=flow.id,
        token_hash=token_hash,
        token_prefix=prefix,
        expires_at=default_expiry(),
        created_by=user.id,
    ))
    write_audit(
        db, user, "share_create", "flow_share", flow.id,
        {"name": flow.name, "renewed": renewed}, ip=client_ip(request),
    )
    db.commit()
    share = db.query(FlowShare).filter(FlowShare.flow_id == flow.id).one()
    return {
        "token": token,
        "url": f"/share/{token}",
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
    }


@router.get("/{flow_id}/share")
def get_share_info(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """当前分享状态（不含 token 明文，仅前缀与有效期）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    share = flow.share
    if not share:
        raise HTTPException(status_code=404, detail="尚未生成分享链接")
    return {
        "url": f"/share/{share.token_prefix}…",  # 仅展示前缀，完整链接需重新生成
        "token_prefix": share.token_prefix,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "created_at": share.created_at.isoformat() if share.created_at else None,
    }


@router.delete("/{flow_id}/share", status_code=204)
def revoke_share(flow_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """撤销分享：token 立即失效（幂等，无分享也返回 204）。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if flow.share:
        db.delete(flow.share)
        write_audit(
            db, user, "share_revoke", "flow_share", flow.id,
            {"name": flow.name}, ip=client_ip(request),
        )
        db.commit()
