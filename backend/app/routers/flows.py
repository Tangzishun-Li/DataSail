"""流程管理：CRUD + 发布（版本化）+ debug run。归属隔离：普通用户仅见自己的流程。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..datasource import build_engine_map
from ..db import get_db
from ..engine.dsl import Edge, Flow as FlowModel, Node
from ..engine.engine import Engine
from ..engine.validator import DslValidationError, topological_order, validate
from ..models import DataSource, Flow, FlowRun, FlowVersion, User
from ..schemas import DebugRunRequest, FlowOut, FlowPatch, FlowSave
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
def create_flow(body: FlowSave, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _dsl_to_flow(Flow(id=0, name=body.name), body.dsl, allow_empty=True)  # 先校验（允许空画布起步）
    flow = Flow(name=body.name, description=body.description, dsl=body.dsl, owner_id=user.id)
    db.add(flow)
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
def update_flow(flow_id: int, body: FlowSave, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    _dsl_to_flow(flow, body.dsl, allow_empty=True)  # 先校验（允许空画布保存，校验后置到发布/试运行）
    flow.name = body.name
    flow.description = body.description
    flow.dsl = body.dsl
    db.commit()
    db.refresh(flow)
    return flow


@router.delete("/{flow_id}", status_code=204)
def delete_flow(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    db.delete(flow)
    db.commit()


@router.patch("/{flow_id}", response_model=FlowOut)
def patch_flow(
    flow_id: int,
    body: FlowPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列表页局部操作：重命名 / 改描述 / 归档 / 取消归档。"""
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if body.name is not None:
        flow.name = body.name.strip() or flow.name
    if body.description is not None:
        flow.description = body.description
    if body.archived is not None:
        flow.archived = body.archived
    db.commit()
    db.refresh(flow)
    return flow


@router.post("/{flow_id}/duplicate", response_model=FlowOut, status_code=201)
def duplicate_flow(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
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
def publish_flow(flow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    flow = get_owned_or_404(db, Flow, flow_id, user)
    if not flow.dsl.get("nodes"):
        raise HTTPException(status_code=400, detail="流程为空，无法发布：请先在画布中添加节点")
    version = _next_version(flow.current_version)
    db.add(FlowVersion(flow_id=flow.id, version=version, dsl=flow.dsl))
    flow.current_version = version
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
