"""数据源管理：CRUD + 测试连接 + 引用查询 + 导出/导入（Run58-A）。密码 Fernet 加密存储（审计日志不落密码）。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..audit import client_ip, write_audit
from ..datasource import (
    TableMissingError,
    TableNotListedError,
    explain_plan,
    list_table_structure,
    preview_table_rows,
    test_connection,
)
from ..db import get_db
from ..engine.sqlguard import SqlGuardError, validate_readonly_sql
from ..models import DataSource, DataSourceTestLog, Flow, User
from ..schemas import (
    BatchDataSourceDeleteRequest,
    DataSourceCreate,
    DataSourceDuplicateRequest,
    DataSourceOut,
    DataSourcePatch,
    DataSourceTestLogOut,
    ExplainRequest,
    FlowRef,
    _validate_ds_options,
)
from ..security import encrypt_secret
from ..services.change_log import diff_dicts, record_change
from ..share import now_utc
from .deps import (
    can_access,
    get_current_user,
    get_owned_or_404,
    org_ids_of,
    resolve_org_id,
)
from sqlalchemy import and_, case, func, or_

router = APIRouter(prefix="/api/datasources", tags=["datasources"])


def _dsl_references(dsl, ds_id: int) -> bool:
    """递归扫描 DSL（{nodes, edges} JSON）中任意层级的 datasource_id 字段是否等于 ds_id。

    兼容字符串/数字两种存法（导入文件可能把 id 写成字符串）。
    """
    if isinstance(dsl, dict):
        for k, v in dsl.items():
            if k == "datasource_id" and (v == ds_id or str(v) == str(ds_id)):
                return True
            if _dsl_references(v, ds_id):
                return True
    elif isinstance(dsl, list):
        return any(_dsl_references(item, ds_id) for item in dsl)
    return False


def _visible_sources(db: Session, user: User, x_org_id: str):
    org_id = resolve_org_id(x_org_id, db, user)
    q = db.query(DataSource)
    if not user.is_admin:
        if org_id is not None:
            my_orgs = org_ids_of(db, user)
            q = q.filter(
                or_(
                    DataSource.org_id.in_(my_orgs),
                    and_(DataSource.org_id.is_(None), DataSource.owner_id == user.id),
                )
            )
        else:
            q = q.filter(DataSource.owner_id == user.id)
    return q


@router.get("/summary")
def source_summary(
    x_org_id: str = Header(default=""), db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """工作台只需要数量和最近连接失败数，不读取库地址、用户名或连接配置。"""
    total, failed = _visible_sources(db, user, x_org_id).with_entities(
        func.count(DataSource.id), func.count(case((DataSource.last_test_ok.is_(False), 1))),
    ).one()
    return {"total": total, "failed": failed}


@router.get("", response_model=list[DataSourceOut])
def list_datasources(
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """orgspace P2-D：带 X-Org-Id 头时返回「组织资源集 ∪ 个人资源集」；
    不带头 = 个人空间存量行为不变。伪造/非成员头 404（resolve_org_id）。"""
    q = _visible_sources(db, user, x_org_id)
    return q.order_by(DataSource.id).all()


@router.post("", response_model=DataSourceOut, status_code=201)
def create_datasource(
    body: DataSourceCreate,
    request: Request,
    x_org_id: str = Header(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # orgspace P2-F：带 X-Org-Id 头创建即落组织归属；不带头 NULL 个人空间存量不变
    org_id = resolve_org_id(x_org_id, db, user)
    from .flows import org_write_role_or_403

    org_write_role_or_403(db, user, org_id)
    ds = DataSource(
        name=body.name,
        db_type=body.db_type,
        host=body.host,
        port=body.port,
        database=body.database,
        username=body.username,
        password_encrypted=encrypt_secret(body.password) if body.password else "",
        options=body.options,
        tags=body.tags,
        mask_fields=body.mask_fields,
        owner_id=user.id,
        org_id=org_id,
    )
    db.add(ds)
    db.flush()
    record_change(db, actor=user, entity=ds, action="create", entity_type="datasource")
    write_audit(
        db, user, "create", "datasource", ds.id,
        {"name": ds.name, "db_type": ds.db_type}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(ds)
    return ds


@router.post("/{ds_id}/duplicate", response_model=DataSourceOut, status_code=201)
def duplicate_datasource(
    ds_id: int,
    request: Request,
    body: DataSourceDuplicateRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run31-F 复制数据源（快速克隆）：全量非敏感配置复制，密码不复制（留空待重新填写）。

    与 flows/schedules duplicate 同款鉴权（get_owned_or_404：越权/不存在统一 404）；
    name 缺省自动加「（副本）」后缀，可由请求体 name 覆盖（空串 422）；
    last_tested_at / last_test_ok 不复制（副本默认「未测试」，需重新测试连接）；
    owner_id 为执行复制的当前用户（与创建语义一致）。
    """
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    name = body.name if body and body.name else f"{ds.name}（副本）"
    copy = DataSource(
        name=name,
        db_type=ds.db_type,
        host=ds.host,
        port=ds.port,
        database=ds.database,
        username=ds.username,
        password_encrypted="",  # 敏感字段不复制：新记录留空，前端提示重新输入
        options=dict(ds.options or {}),
        tags=list(ds.tags or []),
        mask_fields=list(ds.mask_fields or []),  # 脱敏配置属合规配置，一并复制
        owner_id=user.id,
        # orgspace P2-F：副本继承源资源组织归属（组织内复制不逃逸到个人空间）
        org_id=ds.org_id,
    )
    db.add(copy)
    db.flush()
    write_audit(
        db, user, "duplicate", "datasource", copy.id,
        {"name": copy.name, "source_id": ds.id}, ip=client_ip(request),
    )
    db.commit()
    db.refresh(copy)
    return copy


@router.get("/{ds_id}/refs")
def datasource_refs(
    ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """删除前引用查询：扫描可见流程的 DSL，返回引用该数据源的流程名列表。

    管理员扫描全部流程；普通用户仅自己创建的流程（与数据源可见范围一致）。
    已归档流程同样计入（归档不代表永久弃用，删除后恢复即失效）。
    """
    get_owned_or_404(db, DataSource, ds_id, user)
    q = db.query(Flow)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    refs = [
        {"id": flow.id, "name": flow.name}
        for flow in q.order_by(Flow.id).all()
        if _dsl_references(flow.dsl, ds_id)
    ]
    return {"total": len(refs), "flows": refs}


@router.delete("/{ds_id}", status_code=204)
def delete_datasource(
    ds_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    name = ds.name
    record_change(db, actor=user, entity=ds, action="delete", entity_type="datasource")
    db.delete(ds)
    write_audit(db, user, "delete", "datasource", ds.id, {"name": name}, ip=client_ip(request))
    db.commit()


@router.post("/batch-delete")
def batch_delete_datasources(
    body: BatchDataSourceDeleteRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run24-D 批量删除数据源：逐条校验归属（管理员全量 / 普通用户仅自己的），
    越权或不存在跳过不报错，返回 {deleted, skipped} 供前端精确反馈（仿 K1 流程批量删除语义）。"""
    if not body.ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    seen: set[int] = set()
    deleted = 0
    skipped: list[dict] = []
    for ds_id in body.ids:
        if ds_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(ds_id)
        ds = db.get(DataSource, ds_id)
        if ds is None:
            skipped.append({"id": ds_id, "reason": "not_found"})
            continue
        if not can_access(user, ds):
            skipped.append({"id": ds_id, "reason": "forbidden"})
            continue
        name = ds.name
        db.delete(ds)
        write_audit(
            db, user, "delete", "datasource", ds_id,
            {"name": name, "batch": True, "batch_size": len(body.ids)}, ip=client_ip(request),
        )
        deleted += 1
    db.commit()
    return {"deleted": deleted, "skipped": skipped}


# ============ Run58-A 数据源定义导出 / 导入 JSON（迁移完整性——密码密文不随包） ============
# 导出包格式标记：与流程包（datasail-flow）分开命名空间，互不混淆
_DATASOURCES_EXPORT_FORMAT = "datasail-datasources"
_DATASOURCES_EXPORT_VERSION = 1
# 导入条目 db_type 白名单（与 DataSourceCreate pattern 同口径）
_DS_TYPES_ALLOWED = {"mysql", "postgresql", "sqlite", "mssql"}
# 名称冲突后缀（与流程导入 _unique_import_name / 用例 _unique_case_name 同语义）
_DS_IMPORT_SUFFIX = "（导入）"


def _ds_export_item(ds: DataSource) -> dict:
    """单条数据源导出形状：全部连接参数携带，密码/密文绝不出现。

    options 原样携带（connect_timeout / ssl_mode / ssl_ca / sqlite path 等连接参数，
    Run39-E/Run43-A 语义随包）；password_configured 仅记「有没有」——与 Run57-A
    Webhook secret_configured 同一语义：Fernet 密文跨实例无意义，绝不随包导出。
    """
    return {
        "name": ds.name,
        "db_type": ds.db_type,
        "host": ds.host or "",
        "port": ds.port or 0,
        "database": ds.database or "",
        "username": ds.username or "",
        "options": dict(ds.options or {}),
        "tags": list(ds.tags or []),
        "mask_fields": list(ds.mask_fields or []),
        "password_configured": bool(ds.password_encrypted),
    }


@router.get("/export")
def export_datasources(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run58-A：导出当前用户可管理的数据源定义清单为 datasources.json。

    归属口径与列表一致（普通用户 = 自己的，管理员 = 全量）；每条含全部连接参数
    （name/db_type/host/port/database/username/options/tags/mask_fields），但绝不
    携带 password（哪怕 Fernet 密文）——password_configured 标记「有没有」，
    导入后需手动补填。审计 action=export 记录条数，不落密码。
    """
    q = db.query(DataSource)
    if not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    all_ds = q.order_by(DataSource.id).all()
    payload = {
        "format": _DATASOURCES_EXPORT_FORMAT,
        "format_version": _DATASOURCES_EXPORT_VERSION,
        "exported_at": now_utc().isoformat(),
        "exported_by": user.username,
        "datasources": [_ds_export_item(ds) for ds in all_ds],
    }
    write_audit(
        db, user, "export", "datasource", None,
        {"count": len(all_ds)}, ip=client_ip(request),
    )
    db.commit()
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="datasources.json"',
        },
    )


def _visible_ds_names(db: Session, user: User) -> set[str]:
    """当前用户可见（可管理）数据源的名称集合：普通用户 = 自己的，管理员 = 全量（与列表口径一致）。"""
    q = db.query(DataSource.name)
    if not user.is_admin:
        q = q.filter(DataSource.owner_id == user.id)
    return {r[0] for r in q.all()}


def _unique_ds_name(base: str, used: set[str]) -> str:
    """导入名称冲突加「（导入）」后缀（批内自撞防重，与流程导入同语义）。

    后缀格式与流程导入 _unique_import_name 完全一致：「X（导入）」「X（导入2）」…。
    """
    if base not in used:
        return base
    candidates = [f"{base}{_DS_IMPORT_SUFFIX}"] + [f"{base}{_DS_IMPORT_SUFFIX.strip('）')}{i}）" for i in range(2, 100)]
    for candidate in candidates:
        if candidate not in used:
            return candidate
    return f"{base}{_DS_IMPORT_SUFFIX.strip('）')}{int(now_utc().timestamp())}）"


def _coerce_ds_import_item(raw: object, index: int) -> tuple[dict | None, str]:
    """单条导入条目校验 / 类型归一：合法返回 (attrs, "")，非法返回 (None, reason)。

    容错语义：非法字段 / 缺失必填 → skipped + reason（不整体 500）。字段只用白名单
    键显式构造——payload 里任何密码类键（password / password_encrypted / secret /
    token 等）天然被丢弃，绝不落库（跨实例 Fernet 无意义，与 Run57-A 一致）。
    """
    if not isinstance(raw, dict):
        return None, "条目不是 JSON 对象"
    name = str(raw.get("name") or "").strip()
    if not name:
        return None, "缺少必填字段 name（非空字符串）"
    db_type = str(raw.get("db_type") or "").strip()
    if db_type not in _DS_TYPES_ALLOWED:
        return None, f"db_type 非法（须为 {'/'.join(sorted(_DS_TYPES_ALLOWED))} 之一）"
    host = str(raw.get("host") or "")
    try:
        port = int(raw.get("port") or 0)
    except (TypeError, ValueError):
        return None, "port 必须为整数"
    database = str(raw.get("database") or "")
    username = str(raw.get("username") or "")
    options = raw.get("options")
    if options is None:
        options = {}
    if not isinstance(options, dict):
        return None, "options 必须为对象"
    try:
        options = _validate_ds_options(dict(options))
    except ValueError as exc:
        return None, f"options 非法：{exc}"
    tags = raw.get("tags")
    if tags is None:
        tags = []
    elif not isinstance(tags, list) or not all(isinstance(v, str) and v.strip() for v in tags):
        return None, "tags 必须为非空字符串数组"
    else:
        tags = [v.strip() for v in tags]
    mask_fields = raw.get("mask_fields")
    if mask_fields is None:
        mask_fields = []
    elif not isinstance(mask_fields, list) or not all(isinstance(v, str) and v.strip() for v in mask_fields):
        return None, "mask_fields 必须为非空字符串数组"
    else:
        mask_fields = [v.strip() for v in mask_fields]
    return {
        "name": name,
        "db_type": db_type,
        "host": host,
        "port": port,
        "database": database,
        "username": username,
        "options": options,
        "tags": tags,
        "mask_fields": mask_fields,
        # 仅记「有没有」：导出包标记源库已配密码 → 导入后需手动补填再测试（绝不落值）
        "password_configured": bool(raw.get("password_configured")),
    }, ""


@router.post("/import")
def import_datasources(
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run58-A：导入数据源定义 JSON（接受 export 形状或 {datasources: [...]}），逐条重建。

    容错：非法字段 / 缺失必填 → skipped + reason（不整体 500）；空清单 →
    {imported: 0}（200）。名称冲突加「（导入）」后缀（批内自撞防重，与流程导入
    同语义）；密码类键声明式丢弃绝不落库——password_configured=true 的条目追加
    警告「密码未随包迁移，导入后需手动补填再测试」。owner 归导入者。
    审计 action=import 记录 imported/skipped/warnings 数量，绝不落密码。
    """
    if not isinstance(payload, dict) or "datasources" not in payload:
        raise HTTPException(status_code=422, detail="导入内容缺少 datasources 数组")
    raw_items = payload["datasources"]
    if not isinstance(raw_items, list):
        raise HTTPException(status_code=422, detail="datasources 必须为数组")
    used = _visible_ds_names(db, user)  # 已存在名（与流程导入同：对已有名加后缀）
    imported = 0
    skipped: list[dict] = []
    warnings: list[dict] = []
    for index, raw in enumerate(raw_items, 1):
        attrs, reason = _coerce_ds_import_item(raw, index)
        if attrs is None:
            label = (str(raw.get("name") or "") if isinstance(raw, dict) else "") or f"第 {index} 条"
            skipped.append({"name": label, "reason": reason})
            continue
        final_name = _unique_ds_name(attrs["name"], used)
        used.add(final_name)  # 批内自撞防重：同批重名第二条起加后缀
        db.add(DataSource(
            name=final_name,
            db_type=attrs["db_type"],
            host=attrs["host"],
            port=attrs["port"],
            database=attrs["database"],
            username=attrs["username"],
            password_encrypted="",  # 密码不随包：导入后为空，需手动补填（与 duplicate 同语义）
            options=attrs["options"],
            tags=attrs["tags"],
            mask_fields=attrs["mask_fields"],
            owner_id=user.id,
        ))
        imported += 1
        if attrs["password_configured"]:
            warnings.append({
                "name": final_name,
                "reason": "密码未随包迁移，导入后需在数据源连接配置中重新填写再测试",
            })
    write_audit(
        db, user, "import", "datasource", None,
        {"imported": imported, "skipped": len(skipped), "warnings": len(warnings)},
        ip=client_ip(request),
    )
    db.commit()
    return {"imported": imported, "skipped": skipped, "warnings": warnings}


@router.patch("/{ds_id}", response_model=DataSourceOut)
def patch_datasource(
    ds_id: int,
    body: DataSourcePatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """局部更新；password 留空/None = 保持原密码（不回显密文，也不允许清空为未知状态）。"""
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    fields = body.model_dump(exclude_unset=True)
    # P2-E：password 不入 diff（密文无意义），tags/mask_fields null 语义与下方一致
    change_diff = diff_dicts(
        {k: getattr(ds, k, None) for k in fields if k != "password"},
        {k: v for k, v in fields.items() if k != "password"},
    )
    if "password" in fields:
        if fields["password"]:
            ds.password_encrypted = encrypt_secret(fields["password"])
        fields.pop("password")  # 空值 = 不变
    if "tags" in fields and fields["tags"] is None:
        fields.pop("tags")  # null = 不变（避免 JSON 列被置 NULL 破坏响应序列化）
    if "mask_fields" in fields and fields["mask_fields"] is None:
        fields.pop("mask_fields")  # null = 不变（避免 JSON 列被置 NULL 破坏响应序列化）
    for key, value in fields.items():
        setattr(ds, key, value)
    record_change(
        db, actor=user, entity=ds, action="update", entity_type="datasource",
        diff=change_diff or None,
    )
    db.commit()
    db.refresh(ds)
    return ds


@router.get("/{ds_id}/flows", response_model=list[FlowRef])
def referencing_flows(
    ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """引用该数据源的流程（DSL 中 sql_source 节点 config.datasource_id 命中）。"""
    get_owned_or_404(db, DataSource, ds_id, user)
    q = db.query(Flow)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    return [
        FlowRef(id=f.id, name=f.name)
        for f in q.all()
        if any(
            (node.get("config") or {}).get("datasource_id") == ds_id
            for node in (f.dsl or {}).get("nodes", [])
        )
    ]


# 失败错误摘要落库截断上限：与模型列 String(500) 同口径，防超长错误撑爆行（Run42-D）
_TEST_LOG_DETAIL_MAX = 500


@router.post("/{ds_id}/test")
def test_datasource(
    ds_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """测试连接并落库健康状态（H3）：成功/失败都记录 last_tested_at / last_test_ok。

    Run42-D：每次测试另落一条 datasource_test_log（同一事务提交，成功/失败均插入），
    detail 存失败错误摘要（截断到 500 字符），ip 存调用来源；历史只增不删，
    随数据源删除由 ORM 级联清理。
    """
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    ok, msg = test_connection(ds)
    ds.last_tested_at = datetime.now(timezone.utc)
    ds.last_test_ok = ok
    db.add(
        DataSourceTestLog(
            datasource_id=ds.id,
            tested_at=ds.last_tested_at,
            ok=ok,
            detail=msg[:_TEST_LOG_DETAIL_MAX] if not ok else "",
            ip=client_ip(request),
        )
    )
    db.commit()
    db.refresh(ds)
    tested_at = ds.last_tested_at.isoformat() if ds.last_tested_at else None
    if not ok:
        # 失败保持 400（既有契约），detail 带结构化信息供前端即时刷新徽标
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "message": msg, "tested_at": tested_at},
        )
    return {"ok": True, "message": msg, "tested_at": tested_at}


@router.get("/{ds_id}/test-history", response_model=list[DataSourceTestLogOut])
def datasource_test_history(
    ds_id: int,
    limit: int = 20,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run42-D 最近 N 次测试历史（倒序）：时间 / 结果 / 失败错误摘要 / 调用来源 IP。

    limit 默认 20、上限 100（超限截断不报错）；历史只增不删（不提供 DELETE 端点），
    随数据源删除级联清理。鉴权与测试端点一致：越权 / 不存在统一 404。
    """
    get_owned_or_404(db, DataSource, ds_id, user)
    limit = max(1, min(limit, 100))
    return (
        db.query(DataSourceTestLog)
        .filter(DataSourceTestLog.datasource_id == ds_id)
        .order_by(DataSourceTestLog.id.desc())
        .limit(limit)
        .all()
    )


@router.get("/{ds_id}/tables")
def list_tables(ds_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """列出数据源的表结构（表 → 字段/类型/主键/可空/行数），供 SQL 编辑器「表结构」侧栏使用。

    Run40-E：响应同时返回该数据源的 mask_fields（脱敏配置），前端表结构浏览可据此
    标注哪些列命中脱敏规则（列名精确或 glob 匹配）。
    """
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    try:
        tables = list_table_structure(ds)
    except Exception as exc:  # noqa: BLE001 —— 连接失败等统一转 400
        raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
    return {"tables": tables, "mask_fields": ds.mask_fields or []}


@router.get("/{ds_id}/tables/{table}/preview")
def preview_table(
    ds_id: int,
    table: str,
    limit: int = Query(50, ge=1, le=500),
    keyword: str | None = Query(
        default=None,
        max_length=200,
        description="Run53-D 关键词过滤：对全部列 LIKE 子串匹配（%/_/\\ 转义按字面量；空串/纯空白=不过滤）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run52-B 表数据预览：前 limit 行 + 总行数（纯 SELECT，不落运行历史）。

    Run53-D：可选 keyword 在 SQL 层做全列 LIKE 过滤（列名参数化绑定 + 通配符
    转义防注入），total 为过滤后行数；limit 默认 50 上限 500（FastAPI Query
    ge/le 超限自动 422）；表名不在白名单 422；白名单命中但查询时表已不存在
    （并发删除竞态）404；其余单表失败 500 兜底且不泄露底层 SQL/连接细节
    （detail 只带异常类型名）。
    """
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    try:
        return preview_table_rows(ds, table, limit, keyword=keyword)
    except TableNotListedError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TableMissingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 —— 单表失败 500 兜底，错误信息不外泄
        raise HTTPException(status_code=500, detail=f"预览失败：{type(exc).__name__}") from exc


# EXPLAIN 前缀剥离：大小写不敏感，兼容用户直接贴「EXPLAIN SELECT …」/「EXPLAIN QUERY PLAN SELECT …」
_EXPLAIN_PREFIX_RE = re.compile(r"^\s*EXPLAIN\s+(?:QUERY\s+PLAN\s+)?", re.IGNORECASE)


def _strip_explain_prefix(sql: str) -> str:
    return _EXPLAIN_PREFIX_RE.sub("", sql, count=1).strip()


# 执行计划行数上限：默认 200、上限 1000（防御极端计划树撑爆响应；超限截断不报错）
_EXPLAIN_LIMIT_DEFAULT = 200
_EXPLAIN_LIMIT_MAX = 1000


@router.post("/{ds_id}/explain")
def explain_sql(
    ds_id: int,
    body: ExplainRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run52-A：SQL 执行计划（EXPLAIN）——调 SQL 性能不再靠猜，一键看优化器计划。

    鉴权与 /tables 同口径（get_owned_or_404：越权 / 不存在统一 404）；
    方言适配：sqlite → EXPLAIN QUERY PLAN（4 列 id/parent/notused/detail），
    postgresql / mysql → EXPLAIN <sql>（原生列）；mssql 无直接等价 → 422。
    安全：允许可选 EXPLAIN 前缀剥离后复用 sqlguard 只读校验（仅 SELECT/WITH 系 +
    写关键字 / 多语句 / 危险子句拦截），EXPLAIN 本身不执行查询、不落运行历史
    （无 FlowRun 行）。连接失败 / SQL 语法错误统一 400（错误原文可读）。
    """
    ds = get_owned_or_404(db, DataSource, ds_id, user)
    sql = _strip_explain_prefix(body.sql)
    try:
        validate_readonly_sql(sql)
    except SqlGuardError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if ds.db_type == "mssql":
        raise HTTPException(
            status_code=422,
            detail="SQL Server 无 EXPLAIN 等价命令，暂不支持执行计划（可在目标库客户端用 SET SHOWPLAN_ALL ON 查看）",
        )
    limit = max(1, min(body.limit or _EXPLAIN_LIMIT_DEFAULT, _EXPLAIN_LIMIT_MAX))
    try:
        plan = explain_plan(ds, sql)
    except Exception as exc:  # noqa: BLE001 —— 连接失败/语法错误统一转 400
        raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
    plan["rows"] = plan["rows"][:limit]
    return plan
