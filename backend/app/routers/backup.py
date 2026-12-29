"""J1 全量备份/恢复：设置页数据导出导入（正式发布软件数据安全基线）。

- POST /api/backup/export：导出当前用户可见的 流程（含版本历史 DSL）/ 数据源
  （连接参数；密码仅带 Fernet 密文，绝不落明文）/ 定时任务 / 用户偏好。
- POST /api/backup/import：dry_run 预览 → 正式导入。导入做 ID 重映射
  （数据源/流程/定时任务 old_id → 新 id），名称冲突策略由 mode 决定：
  error=报错（409 逐条列出冲突）/ overwrite=覆盖同名资源。
- 与 B10 单流程导入导出、W5 运行 CSV 导出并存，互不冲突；导出不包含
  API Key 明文、不包含用户密码（数据安全基线）。
"""
from __future__ import annotations

import copy as _copy
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..db import get_db
from ..engine.dsl import Flow as FlowModel, SubflowConfig
from ..engine.validator import DslValidationError, check_subflow_cycles
from ..models import DataSource, Flow, FlowSchedule, FlowVersion, User
from ..runner import build_flow_model
from ..scheduler import next_run_utc, validate_cron, validate_tz
from ..schemas import BackupImportRequest
from ..security import decrypt_secret
from ..services.flow_links import external_pins
from ..share import now_utc, sanitize_for_import
from .deps import can_write, get_current_user

router = APIRouter(prefix="/api/backup", tags=["backup"])

logger = logging.getLogger(__name__)

BACKUP_FORMAT = "datasail-backup"
BACKUP_SCHEMA_VERSION = 1
DS_TYPES = {"mysql", "postgresql", "sqlite"}


def _int_or(value: Any, default: int) -> int:
    """宽松整数转换：非法值回落默认（备份文件来自导出，正常总是合法 int）。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any, key: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HTTPException(status_code=422, detail=f"备份字段 {key} 必须是数组")
    return value


def _visible(db: Session, model, user: User):
    """用户可见的资源查询：管理员全量，普通用户仅自己创建的。"""
    q = db.query(model)
    if not user.is_admin:
        q = q.filter(model.owner_id == user.id)
    return q


def _existing_by_name(db: Session, model, user: User, name: str):
    """同可见范围（管理员=全局，普通用户=自己）内按名称查重。"""
    q = db.query(model).filter(model.name == name)
    if not user.is_admin:
        q = q.filter(model.owner_id == user.id)
    return q.first()


# ============ 导出 ============


@router.post("/export")
def export_backup(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """全量导出：可见流程（含版本历史）+ 数据源（密码仅密文）+ 定时任务 + 用户偏好。

    导出范围与列表页一致（管理员全量，普通用户仅自己的资源），
    保证「导出 → 导入」在权限语义上自洽。
    """
    flows = _visible(db, Flow, user).order_by(Flow.id).all()
    datasources = _visible(db, DataSource, user).order_by(DataSource.id).all()
    schedules = _visible(db, FlowSchedule, user).order_by(FlowSchedule.id).all()

    settings: list[dict] = []
    if user.nickname:
        settings.append({"key": "nickname", "value": user.nickname})
    if user.email:
        settings.append({"key": "email", "value": user.email})

    payload = {
        "format": BACKUP_FORMAT,
        "schema_version": BACKUP_SCHEMA_VERSION,
        "exported_at": now_utc().isoformat(),
        "exported_by": user.username,
        "flows": [
            {
                "id": f.id,  # 导入时按 old→new 重映射（数据源引用 / 定时任务 flow_id）
                "name": f.name,
                "description": f.description,
                "dsl": f.dsl,
                "current_version": f.current_version or "",
                "archived": f.archived,
                "starred": f.starred,
                "versions": [
                    {
                        "version": v.version,
                        "dsl": v.dsl,
                        "created_at": v.created_at.isoformat() if v.created_at else None,
                    }
                    for v in sorted(f.versions, key=lambda x: x.version)
                ],
            }
            for f in flows
        ],
        "datasources": [
            {
                "id": ds.id,  # 导入时按 old→new 重映射（流程 DSL 引用）
                "name": ds.name,
                "db_type": ds.db_type,
                "host": ds.host or "",
                "port": ds.port or 0,
                "database": ds.database or "",
                "username": ds.username or "",
                "options": ds.options or {},
                "tags": ds.tags or [],
                "has_password": bool(ds.password_encrypted),
                # Fernet 密文（非明文）：同实例恢复即用；跨实例无法解密时导入侧置空并提示
                "password_encrypted": ds.password_encrypted or None,
            }
            for ds in datasources
        ],
        "schedules": [
            {
                "name": s.name,
                "flow_id": s.flow_id,  # 导入时按 old→new 重映射
                "flow_name": s.flow.name if s.flow else "",
                "version": s.version,
                "cron": s.cron,
                # Run40-C：时区随备份往返（旧备份无此字段 → 导入默认 Asia/Shanghai）
                "tz": (s.tz or "").strip() or "Asia/Shanghai",
                "params": s.params or {},
                "enabled": s.enabled,
                "max_retries": s.max_retries,
                "retry_delay_minutes": s.retry_delay_minutes,
                # Run35-F：失败推送开关随备份往返（旧备份无此字段 → 导入默认 true）
                "notify_on_failure": s.notify_on_failure,
                # Run41-B：调度链下游随备份往返（导入时按 old→new 重映射；
                # 旧备份无此字段 → 导入默认 None 不触发下游）
                "downstream_flow_id": s.downstream_flow_id,
            }
            for s in schedules
        ],
        "settings": settings,
    }
    write_audit(
        db, user, "export", "backup", None,
        {"flows": len(flows), "datasources": len(datasources), "schedules": len(schedules)},
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "backup exported user=%s flows=%s datasources=%s schedules=%s",
        user.username, len(flows), len(datasources), len(schedules),
    )
    return payload


# ============ 导入：校验 / 预览 / 落库 ============


def _plan_flows(flows_data: list, errors: list[dict]) -> tuple[list[dict], dict[int, set[str]]]:
    """逐条校验流程项（DSL 完整性 + 版本历史），返回计划与 old flow_id → 版本号集合。"""
    plans: list[dict] = []
    version_sets: dict[int, set[str]] = {}
    definitions: dict[tuple[int, str | None], FlowModel] = {}
    linked: list[tuple[str, FlowModel, str]] = []

    def check_dsl(source: int, name: str, dsl: Any, where: str, version: str | None = None) -> bool:
        tag = f"版本 {version} " if version else ""
        try:
            model = build_flow_model(source, name, dsl, allow_empty=True)
            definitions[source, version] = model
            if any(n.type == "subflow" for n in model.nodes):
                linked.append((where, model, tag))
            return True
        except Exception as exc:  # noqa: BLE001 —— 与 B10 导入一致，统一转 422
            errors.append({"item": where, "error": f"流程「{name}」{tag}DSL 校验失败: {exc}"})
            return False

    for i, item in enumerate(flows_data):
        where = f"flows[{i}]"
        if not isinstance(item, dict):
            errors.append({"item": where, "error": "流程项不是 JSON 对象"})
            continue
        name = str(item.get("name") or "").strip() or "未命名流程"
        dsl = item.get("dsl")
        if not isinstance(dsl, dict) or not isinstance(dsl.get("nodes"), list):
            errors.append({"item": where, "error": f"流程「{name}」缺少 DSL（nodes/edges）"})
            continue
        old_id = item.get("id")
        if old_id is not None and (type(old_id) is not int or old_id <= 0 or old_id in version_sets):
            errors.append({"item": where, "error": f"流程「{name}」原编号无效或重复，无法确定子流程指向"})
            continue
        # 旧备份允许没有编号的独立流程。临时编号不与真实引用冲突。
        source = old_id if old_id is not None else -(i + 1)
        if not check_dsl(source, name, dsl, where):
            continue
        versions: list[dict] = []
        seen: set[str] = set()
        version_ok = True
        for v in item.get("versions") or []:
            if not isinstance(v, dict) or not isinstance(v.get("dsl"), dict):
                errors.append({"item": where, "error": f"流程「{name}」版本历史项无效"})
                version_ok = False
                break
            vname = str(v.get("version") or "").strip()
            if not vname:
                errors.append({"item": where, "error": f"流程「{name}」版本历史缺少 version"})
                version_ok = False
                break
            if vname in seen:
                errors.append({"item": where, "error": f"流程「{name}」版本历史存在重复版本号 {vname}"})
                version_ok = False
                break
            if not check_dsl(source, name, v["dsl"], where, vname):
                version_ok = False
                break
            seen.add(vname)
            versions.append({"version": vname, "dsl": v["dsl"]})
        if not version_ok:
            continue
        if old_id is not None:
            version_sets[old_id] = seen
        plans.append({
            "kind": "flow", "where": where, "name": name,
            "description": str(item.get("description") or ""),
            "dsl": dsl,
            "current_version": str(item.get("current_version") or ""),
            "archived": bool(item.get("archived", False)),
            "starred": bool(item.get("starred", False)),
            "versions": versions,
            "old_id": old_id,
            "action": "create", "existing": None, "row": None,
        })
    if not errors:
        # 仅在本包内按原编号解析。不能用当前实例碰巧同号的资源补齐缺失目标。
        def resolve(flow_id: int, version: str | None = None) -> FlowModel | None:
            return definitions.get((flow_id, version))

        for where, model, tag in linked:
            try:
                check_subflow_cycles(model, resolve)
            except (DslValidationError, RecursionError) as exc:
                errors.append({"item": where, "error": f"流程「{model.name}」{tag}备份内子流程引用无效，{exc}"})
    return plans, version_sets


def _plan_datasources(ds_data: list, errors: list[dict], warnings: list[dict]) -> list[dict]:
    """逐条校验数据源项。密码处理：明文 password 一律忽略（安全基线）；
    password_encrypted 密文可解密则保留，不可解（跨实例）则置空并提示。"""
    plans: list[dict] = []
    for i, item in enumerate(ds_data):
        where = f"datasources[{i}]"
        if not isinstance(item, dict):
            errors.append({"item": where, "error": "数据源项不是 JSON 对象"})
            continue
        name = str(item.get("name") or "").strip() or "未命名数据源"
        db_type = str(item.get("db_type") or "")
        if db_type not in DS_TYPES:
            errors.append({"item": where, "error": f"数据源「{name}」db_type 无效: {db_type}"})
            continue
        password_encrypted = item.get("password_encrypted")
        if password_encrypted is not None and not isinstance(password_encrypted, str):
            errors.append({"item": where, "error": f"数据源「{name}」password_encrypted 必须是字符串"})
            continue
        if item.get("password"):
            warnings.append({
                "item": where,
                "message": f"数据源「{name}」已忽略明文密码字段（备份文件不应含明文密码），请导入后重新填写",
            })
        if password_encrypted:
            try:
                decrypt_secret(password_encrypted)  # 仅校验可解；同实例直接沿用密文
            except Exception:  # noqa: BLE001
                warnings.append({
                    "item": where,
                    "message": f"数据源「{name}」密码密文无法解密（可能来自其他实例），已置空，请导入后重新填写",
                })
                password_encrypted = ""
        options = item.get("options")
        tags = item.get("tags")
        old_id = item.get("id")
        plans.append({
            "kind": "datasource", "where": where, "name": name, "db_type": db_type,
            "host": str(item.get("host") or ""),
            "port": _int_or(item.get("port"), 0),
            "database": str(item.get("database") or ""),
            "username": str(item.get("username") or ""),
            "options": options if isinstance(options, dict) else {},
            "tags": tags if isinstance(tags, list) else [],
            "password_encrypted": password_encrypted or "",
            "old_id": old_id if isinstance(old_id, int) else None,
            "action": "create", "existing": None, "row": None,
        })
    return plans


def _plan_schedules(sched_data: list, errors: list[dict], version_sets: dict[int, set[str]]) -> list[dict]:
    """逐条校验定时任务项：cron 合法 + 引用的流程/版本必须在备份内（old flow_id 查表）。"""
    plans: list[dict] = []
    for i, item in enumerate(sched_data):
        where = f"schedules[{i}]"
        if not isinstance(item, dict):
            errors.append({"item": where, "error": "定时任务项不是 JSON 对象"})
            continue
        name = str(item.get("name") or "").strip() or "未命名定时任务"
        cron = str(item.get("cron") or "")
        try:
            validate_cron(cron)
        except ValueError as exc:
            errors.append({"item": where, "error": f"定时任务「{name}」cron 无效: {exc}"})
            continue
        old_flow_id = item.get("flow_id")
        version = str(item.get("version") or "")
        if not isinstance(old_flow_id, int) or old_flow_id not in version_sets:
            errors.append({
                "item": where,
                "error": f"定时任务「{name}」引用的流程不在备份中（flow_id={old_flow_id}）",
            })
            continue
        if version not in version_sets[old_flow_id]:
            errors.append({
                "item": where,
                "error": f"定时任务「{name}」引用版本 {version} 不在备份的版本历史中",
            })
            continue
        old_id = item.get("id")
        # Run40-C：时区（旧备份无此字段 → 默认 Asia/Shanghai；非法值 → 报错不导入）
        try:
            tz = validate_tz(item.get("tz"))
        except ValueError as exc:
            errors.append({"item": where, "error": f"定时任务「{name}」时区无效: {exc}"})
            continue
        plans.append({
            "kind": "schedule", "where": where, "name": name, "cron": cron,
            "flow_old_id": old_flow_id, "version": version, "tz": tz,
            "params": item.get("params") if isinstance(item.get("params"), dict) else {},
            "enabled": bool(item.get("enabled", True)),
            # Run35-F：失败推送开关（旧备份无此字段 → 默认 true 沿用全局现状）
            "notify_on_failure": bool(item.get("notify_on_failure", True)),
            # Run41-B：调度链下游（old flow_id，导入时重映射；不在备份内的引用导入后置空）
            "downstream_flow_id": item.get("downstream_flow_id")
            if isinstance(item.get("downstream_flow_id"), int)
            and item.get("downstream_flow_id") in version_sets
            else None,
            "max_retries": max(0, min(_int_or(item.get("max_retries"), 0), 10)),
            "retry_delay_minutes": max(1, _int_or(item.get("retry_delay_minutes"), 5)),
            "old_id": old_id if isinstance(old_id, int) else None,
            "action": "create", "existing": None, "row": None,
        })
    return plans


def _mark_conflicts(plans: list[dict], db: Session, user: User, model, mode: str) -> None:
    """名称冲突判定：库里已有同名（同可见范围）→ conflict/overwrite；
    备份文件内部重名 → 后一项视为对前一项的冲突/覆盖。"""
    claimed: dict[str, dict] = {}
    for p in plans:
        existing = _existing_by_name(db, model, user, p["name"])
        if existing is not None:
            p["existing"] = existing
            p["action"] = "overwrite" if mode == "overwrite" else "conflict"
        elif p["name"] in claimed:
            p["existing"] = claimed[p["name"]]
            p["action"] = "overwrite" if mode == "overwrite" else "conflict"
        else:
            claimed[p["name"]] = p


def _remap_ds_refs(
    dsl: dict, id_map: dict[int, int], flow_map: dict[int, int] | None = None,
) -> tuple[dict, list[dict]]:
    """备份恢复专用：重映射数据源和子流程编号，保留子流程的指定发布版本。

    备份中不存在的数据源引用 → 置空并提示（与 B10 导入的「不可见引用」处理一致）。
    """
    out = _copy.deepcopy(dsl)
    warnings: list[dict] = []
    for node in out.get("nodes", []):
        if node.get("type") == "subflow" and flow_map is not None:
            target = SubflowConfig(**node["config"]).target_flow_id
            node["config"]["target_flow_id"] = flow_map[target]
        if node.get("type") != "sql_source":
            continue
        cfg = node.setdefault("config", {})
        ds_id = cfg.get("datasource_id")
        if ds_id is None:
            continue
        if isinstance(ds_id, int) and ds_id in id_map:
            cfg["datasource_id"] = id_map[ds_id]
        else:
            cfg["datasource_id"] = None
            warnings.append({
                "node_id": node.get("id", ""),
                "message": f"数据源 #{ds_id} 不在备份中，已重置为空，请在导入后重新选择",
            })
    return out, warnings


def _guard_overwrite(
    db: Session, user: User, flows: list[dict], sources: list[dict], schedules: list[dict],
    *, dry_run: bool,
) -> None:
    """只保护恢复批次外的固定调用。原样保留被引用的版本时允许覆盖。"""
    names = Counter(p["name"] for p in flows)
    links = [
        (plan, SubflowConfig(**node["config"]))
        for plan in flows for definition in [plan, *plan["versions"]]
        for node in definition["dsl"].get("nodes", []) if node["type"] == "subflow"
    ]
    if len(names) != len(flows):
        # 同名覆盖会把两个原编号合成一个，可能把原来的正常调用变成自引用。
        linked = {p["flow_old_id"] for p in schedules}
        linked.update(cfg.target_flow_id for _, cfg in links)
        if any(p["old_id"] in linked and names[p["name"]] > 1 for p in flows):
            raise HTTPException(status_code=409, detail="备份中被引用的流程存在重名，请先区分流程名称再覆盖。")
    targets = {
        p["existing"].id: p for p in flows if isinstance(p["existing"], Flow)
    }
    if not targets:
        return
    ids = sorted(targets)
    replacing: set[int] = set()
    for plan in schedules:
        task = plan["existing"]
        if isinstance(task, FlowSchedule):
            if not can_write(user, task, db=db):
                raise HTTPException(status_code=403, detail="没有覆盖同名定时任务的权限。")
            replacing.add(task.id)
    bindings: dict[int, set[str]] = {}
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        if not dry_run:
            # 与发布、绑定调度和固定版本引用使用同一目标锁，等锁后重新核对权限。
            query = db.query(Flow).filter(Flow.id.in_(batch))
            if db.get_bind().dialect.name == "sqlite":
                query.update({Flow.updated_at: Flow.updated_at}, synchronize_session=False)
            current = query.order_by(Flow.id).with_for_update(key_share=True).populate_existing().all()
            if len(current) != len(batch) or any(f.name != targets[f.id]["name"] for f in current):
                raise HTTPException(status_code=409, detail="要覆盖的流程已变化，请重新预览备份。")
        for fid in batch:
            if not can_write(user, targets[fid]["existing"], db=db):
                raise HTTPException(status_code=403, detail="没有覆盖同名流程的权限。")
        if not dry_run and db.get_bind().dialect.name != "sqlite":
            # 调度绑定持有版本行的共享锁，需等其写入后再读外部绑定。
            db.query(FlowVersion.id).filter(FlowVersion.flow_id.in_(batch)).order_by(
                FlowVersion.id
            ).with_for_update().all()
        tasks = db.query(FlowSchedule.id, FlowSchedule.flow_id, FlowSchedule.version).filter(
            FlowSchedule.flow_id.in_(batch)
        )
        for task in tasks:
            if task.id not in replacing:
                bindings.setdefault(task.flow_id, set()).add(task.version)
    by_old_id = {p["old_id"]: p["existing"] for p in flows if p["old_id"] is not None}
    for parent, cfg in links:
        target = by_old_id[cfg.target_flow_id]
        if isinstance(target, Flow) and target.deleted_at is not None:
            raise HTTPException(status_code=409, detail="被引用的同名流程在回收站中，请先恢复后再覆盖。")
        source = parent["existing"]
        # 管理员可覆盖不同用户的同名流程，恢复后仍须按实际根流程的归属执行。
        if cfg.target_version and isinstance(source, Flow) and not (
            source.owner and source.owner.is_active
            and (source.owner.is_admin or source.owner_id == getattr(target, "owner_id", user.id))
        ):
            raise HTTPException(status_code=409, detail="覆盖后流程所有者无权使用固定子流程，请先核对流程归属。")
    for fid, versions in external_pins(db, set(ids)).items():
        bindings.setdefault(fid, set()).update(versions)
    if not bindings:
        return

    def predicted_ids(plans: list[dict]) -> dict[int, int]:
        # 新建的依赖不会与原 ID 相同。用负数占位，预览不写库。
        return {
            p["old_id"]: getattr(p["existing"], "id", -1)
            for p in plans if p["old_id"] is not None
        }

    flow_map = predicted_ids(flows)
    ds_map = predicted_ids(sources)
    for fid, protected in bindings.items():
        plan = targets[fid]
        incoming = {v["version"]: v["dsl"] for v in plan["versions"]}
        retained = db.query(FlowVersion.version, FlowVersion.dsl).filter(FlowVersion.flow_id == fid)
        for version, previous in retained:
            if version not in protected:
                continue
            if version in incoming:
                sanitized, _ = sanitize_for_import(incoming[version])
                restored, _ = _remap_ds_refs(sanitized, ds_map, flow_map)
                if restored == previous:
                    continue
            raise HTTPException(
                status_code=409,
                detail=(
                    f"流程「{plan['name']}」的 {version} 仍被备份之外的子流程或定时任务引用。"
                    "请保留该版本的原定义，或先调整引用再覆盖。"
                ),
            )


def _apply_datasources(plans: list[dict], db: Session, user: User) -> tuple[dict[int, int], int, int]:
    """落库数据源：新建或覆盖同名；返回 (old_id → new_id, created, overwritten)。"""
    id_map: dict[int, int] = {}
    created = overwritten = 0
    for p in plans:
        if p["action"] == "create":
            row = DataSource(
                name=p["name"], db_type=p["db_type"], host=p["host"], port=p["port"],
                database=p["database"], username=p["username"],
                password_encrypted=p["password_encrypted"],
                options=p["options"], tags=p["tags"], owner_id=user.id,
            )
            db.add(row)
            db.flush()
            created += 1
        else:
            target = p["existing"]
            row = target["row"] if isinstance(target, dict) else target
            row.db_type = p["db_type"]
            row.host = p["host"]
            row.port = p["port"]
            row.database = p["database"]
            row.username = p["username"]
            row.options = p["options"]
            row.tags = p["tags"]
            if p["password_encrypted"]:
                row.password_encrypted = p["password_encrypted"]  # 空值=保持原密码
            overwritten += 1
        p["row"] = row
        if p["old_id"] is not None:
            id_map[p["old_id"]] = row.id
    return id_map, created, overwritten


def _apply_flows(
    plans: list[dict], ds_id_map: dict[int, int], db: Session, user: User, warnings: list[dict],
) -> tuple[dict[int, int], int, int]:
    """落库流程：DSL 脱敏（防文件内夹带凭据）→ 数据源引用重映射 → 新建/覆盖。
    覆盖时重建版本历史（旧版本行删除）；版本历史随流程一并恢复。"""
    flow_map: dict[int, int] = {}
    created = overwritten = 0
    # 先分配全部编号，父流程先于子流程出现时也能恢复草稿和每个历史版本。
    for p in plans:
        if p["action"] == "create":
            row = Flow(name=p["name"], dsl={"nodes": [], "edges": []}, owner_id=user.id)
            db.add(row)
            created += 1
        else:
            target = p["existing"]
            row = target["row"] if isinstance(target, dict) else target
            overwritten += 1
        p["row"] = row
    db.flush()
    for p in plans:
        if p["old_id"] is not None:
            flow_map[p["old_id"]] = p["row"].id

    for p in plans:
        dsl, scrub_warn = sanitize_for_import(p["dsl"])
        dsl, remap_warn = _remap_ds_refs(dsl, ds_id_map, flow_map)
        for w in scrub_warn + remap_warn:
            warnings.append({"item": p["where"], "message": w.get("message", str(w))})
        versions: dict[str, dict] = {}
        for v in p["versions"]:
            vdsl, _ = sanitize_for_import(v["dsl"])
            vdsl, _ = _remap_ds_refs(vdsl, ds_id_map, flow_map)
            versions[v["version"]] = vdsl
        current = p["current_version"] if p["current_version"] in versions else ""
        row = p["row"]
        row.name = p["name"]
        row.description = p["description"]
        row.dsl = dsl
        row.current_version = current
        row.archived = p["archived"]
        row.starred = p["starred"]
        if p["action"] == "overwrite":
            db.flush()
            for previous in db.query(FlowVersion).filter_by(flow_id=row.id):
                if previous.version in versions and versions[previous.version] == previous.dsl:
                    # 未改动的快照保留其原始发布时间和备注，已导出的流程包仍可核验。
                    versions.pop(previous.version)
                else:
                    db.delete(previous)
            db.flush()
        for version, definition in versions.items():
            db.add(FlowVersion(flow_id=row.id, version=version, dsl=definition))
    return flow_map, created, overwritten


def _apply_schedules(
    plans: list[dict], flow_map: dict[int, int], db: Session, user: User,
) -> tuple[int, int]:
    """落库定时任务：flow_id 重映射 + next_run_at 重算（与创建接口口径一致）。"""
    created = overwritten = 0
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    for p in plans:
        new_flow_id = flow_map.get(p["flow_old_id"])
        if new_flow_id is None:  # 校验阶段已确认存在，防御性跳过
            continue
        if p["action"] == "create":
            row = FlowSchedule(
                name=p["name"], flow_id=new_flow_id, version=p["version"],
                cron=p["cron"], tz=p["tz"], params=p["params"], enabled=p["enabled"],
                max_retries=p["max_retries"], retry_delay_minutes=p["retry_delay_minutes"],
                notify_on_failure=p["notify_on_failure"],
                # Run41-B：调度链下游按 old→new 重映射（不在备份内 → 导入后置空不触发）
                downstream_flow_id=flow_map.get(p["downstream_flow_id"]),
                next_run_at=next_run_utc(p["cron"], now_utc, tz=p["tz"]) if p["enabled"] else None,
                owner_id=user.id,
            )
            db.add(row)
            db.flush()
            created += 1
        else:
            target = p["existing"]
            row = target["row"] if isinstance(target, dict) else target
            row.flow_id = new_flow_id
            row.version = p["version"]
            row.cron = p["cron"]
            row.tz = p["tz"]
            row.params = p["params"]
            row.enabled = p["enabled"]
            row.max_retries = p["max_retries"]
            row.retry_delay_minutes = p["retry_delay_minutes"]
            row.retries_used = 0  # 改配置后重置重试计数（与 PATCH 口径一致）
            row.notify_on_failure = p["notify_on_failure"]
            row.downstream_flow_id = flow_map.get(p["downstream_flow_id"])
            row.next_run_at = next_run_utc(p["cron"], now_utc, tz=p["tz"]) if p["enabled"] else None
            overwritten += 1
    return created, overwritten


def _apply_settings(settings_data: list, user: User, db: Session, warnings: list[dict]) -> list[dict]:
    """用户偏好恢复（尽力而为）：昵称直接恢复；邮箱校验格式与唯一性，冲突跳过并提示。"""
    results: list[dict] = []
    for s in settings_data:
        if not isinstance(s, dict):
            continue
        key, value = s.get("key"), s.get("value")
        if key == "nickname" and value:
            user.nickname = str(value)[:64]
            results.append({"key": "nickname", "applied": True})
        elif key == "email" and value:
            email = str(value).strip()
            valid = "@" in email and email.count("@") == 1 and "." in email.split("@")[-1]
            if not valid:
                warnings.append({"item": "settings", "message": "备份中的邮箱格式无效，跳过恢复"})
                results.append({"key": "email", "applied": False, "warning": "邮箱格式无效"})
                continue
            clash = db.query(User).filter(User.email == email, User.id != user.id).first()
            if clash:
                warnings.append({"item": "settings", "message": "备份中的邮箱已被其他用户使用，跳过恢复"})
                results.append({"key": "email", "applied": False, "warning": "邮箱已被其他用户使用"})
                continue
            user.email = email
            results.append({"key": "email", "applied": True})
    return results


def _count(plans: list[dict], action: str) -> int:
    return sum(1 for p in plans if p["action"] == action)


@router.post("/import")
def import_backup(
    body: BackupImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """导入备份：dry_run 预览 / 正式导入（ID 重映射 + 名称冲突策略）。

    - 信封校验失败（非备份文件 / schema 不兼容）→ 422
    - 逐条校验失败（DSL 无效 / 定时任务引用缺失等）→ 422 与逐条错误
    - 正式导入且 mode=error 时存在名称冲突 → 409 与逐条冲突
    - dry_run=True 不落任何数据，返回「将新建 X 流程 / Y 数据源」预览
    """
    data = body.data
    if not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="备份数据不是有效的 JSON 对象")
    if data.get("format") != BACKUP_FORMAT:
        raise HTTPException(status_code=422, detail="不是 DataSail 备份文件（format=datasail-backup）")
    if data.get("schema_version") != BACKUP_SCHEMA_VERSION:
        raise HTTPException(
            status_code=422,
            detail=f"备份 schema_version 不兼容（当前支持 {BACKUP_SCHEMA_VERSION}）",
        )

    flows_data = _as_list(data.get("flows"), "flows")
    ds_data = _as_list(data.get("datasources"), "datasources")
    sched_data = _as_list(data.get("schedules"), "schedules")
    settings_data = _as_list(data.get("settings"), "settings")

    errors: list[dict] = []
    warnings: list[dict] = []
    flow_plans, version_sets = _plan_flows(flows_data, errors)
    ds_plans = _plan_datasources(ds_data, errors, warnings)
    sched_plans = _plan_schedules(sched_data, errors, version_sets)
    if errors:
        raise HTTPException(status_code=422, detail=errors)

    _mark_conflicts(flow_plans, db, user, Flow, body.mode)
    _mark_conflicts(ds_plans, db, user, DataSource, body.mode)
    _mark_conflicts(sched_plans, db, user, FlowSchedule, body.mode)
    if body.mode == "overwrite":
        _guard_overwrite(db, user, flow_plans, ds_plans, sched_plans, dry_run=body.dry_run)

    if body.dry_run:
        return {
            "dry_run": True,
            "preview": {
                "flows": [{"name": p["name"], "action": p["action"]} for p in flow_plans],
                "datasources": [{"name": p["name"], "action": p["action"]} for p in ds_plans],
                "schedules": [{"name": p["name"], "action": p["action"]} for p in sched_plans],
                "counts": {
                    "create": {
                        "flows": _count(flow_plans, "create"),
                        "datasources": _count(ds_plans, "create"),
                        "schedules": _count(sched_plans, "create"),
                    },
                    "overwrite": {
                        "flows": _count(flow_plans, "overwrite"),
                        "datasources": _count(ds_plans, "overwrite"),
                        "schedules": _count(sched_plans, "overwrite"),
                    },
                    "conflict": {
                        "flows": _count(flow_plans, "conflict"),
                        "datasources": _count(ds_plans, "conflict"),
                        "schedules": _count(sched_plans, "conflict"),
                    },
                },
                "settings": [{"key": s.get("key"), "action": "apply"} for s in settings_data if isinstance(s, dict)],
                "warnings": warnings,
            },
        }

    conflicts = [
        {"item": p["where"], "name": p["name"], "kind": p["kind"]}
        for plans in (flow_plans, ds_plans, sched_plans)
        for p in plans
        if p["action"] == "conflict"
    ]
    if conflicts:
        raise HTTPException(status_code=409, detail=conflicts)

    ds_id_map, ds_created, ds_overwritten = _apply_datasources(ds_plans, db, user)
    flow_map, flow_created, flow_overwritten = _apply_flows(flow_plans, ds_id_map, db, user, warnings)
    sched_created, sched_overwritten = _apply_schedules(sched_plans, flow_map, db, user)
    settings_results = _apply_settings(settings_data, user, db, warnings)

    write_audit(
        db, user, "import", "backup", None,
        {
            "created": {"flows": flow_created, "datasources": ds_created, "schedules": sched_created},
            "overwritten": {
                "flows": flow_overwritten, "datasources": ds_overwritten, "schedules": sched_overwritten,
            },
            "warnings": len(warnings),
        },
        ip=client_ip(request),
    )
    db.commit()
    logger.info(
        "backup imported user=%s created=(f%s/ds%s/s%s) overwritten=(f%s/ds%s/s%s) warnings=%s",
        user.username, flow_created, ds_created, sched_created,
        flow_overwritten, ds_overwritten, sched_overwritten, len(warnings),
    )
    return {
        "dry_run": False,
        "created": {
            "flows": flow_created, "datasources": ds_created, "schedules": sched_created,
        },
        "overwritten": {
            "flows": flow_overwritten, "datasources": ds_overwritten, "schedules": sched_overwritten,
        },
        "settings": settings_results,
        "warnings": warnings,
    }
