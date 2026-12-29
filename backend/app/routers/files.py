"""文件资产：Excel/CSV 上传与预览（Run 13：excel_source 数据源节点的数据来源）。

- POST /api/files：multipart 上传 .xlsx/.xlsm/.csv（上限 10MB），解析 sheet 名后落库
- GET  /api/files/{id}/preview：返回前 N 行解析结果（属性面板预览）
- POST /api/files/{id}/prepare：按原始行号预览和映射列，返回可修正的单元格问题
- POST /api/files/{id}/issues.csv：导出同一映射下的全部或筛选后的问题，不受预览分页限制
- POST /api/files/{id}/replacement-preview：只读核对表头、工作表与直接引用。确认替换时
  带上表单字段 expected_revision，文件、候选内容或直接引用已变化时返回 409。
- GET  /api/files/{id}/refs：删除前引用查询（O5，仿数据源 refs 先例）——
  扫描可见流程 DSL，找 excel_source 节点 config.file_id 命中，返回 {total, flows:[{id,name}]}
- DELETE /api/files/{id}：有引用时 409 拦截（detail 列出引用流程）；
  前端弹窗显式确认后带 ?force=true 强制删除（引用它的流程运行时才会报错）
- GET  /api/files/stats：存储统计（Run48-E）——{count, total_bytes, orphan_count}，
  orphan = 引用计数 0 的文件数；归属隔离与列表一致（普通用户仅自己，管理员全量）
- POST /api/files/cleanup-orphans：批量删除引用计数 0 的文件（Run48-E 资产膨胀控制）——
  owner 隔离（默认只清自己的）；管理员带 all_users=true 清全量；审计汇总一行
  action=file_cleanup 带 deleted 计数；无孤儿幂等返回 {deleted: 0}
- PATCH /api/files/{id}：重命名（Run50-B）——filename 改名，扩展名须与原文件一致
  （.csv/.xlsx 解析路径不同）；允许重名（前端提示）；审计 action=rename
- POST /api/files/{id}/replace：替换上传（Run50-B）——multipart 覆盖：扩展名一致校验、
  同上传的大小/解析校验，更新 content/size/content_type/sheet_names/updated_at，
  文件 id 不变 → 引用它的 excel_source 节点无需改动，下次运行自动用新数据；
  审计 action=replace
- GET  /api/files/{id}/download：下载原始文件（Run53-B，资产闭环最后一环）——
  归属校验 get_owned_or_404（越权/不存在统一 404）；内容缺失（BLOB 存库场景的
  「磁盘缺失」等价语义）→ 404；响应 attachment 带原始上传名（RFC 5987 filename*
  支持中文）+ Content-Type 按扩展名推断（未知 application/octet-stream）；
  审计 action=file_download 带 file id 与名称
- POST /api/files/batch-download：批量 zip 下载（Run53-B）——ids 非空 ≤100（空/超限
  422，重复 id 只处理一次）；逐条 can_access 归属校验，越权/不存在/内容缺失条目
  skipped 并在响应头 X-Download-Details 报告（与 batch-delete 的 skipped 语义一致）；
  zipfile 内存打包（ZIP_STORED 存储原字节不转码），zip 内重名自动加序号后缀；
  响应 application/zip + attachment files-<n>.zip；计数走响应头
  X-Download-Count / X-Download-Skipped（body 是二进制没法带 JSON）；
  全部被跳过 → 404；审计一行 action=file_download_batch 带 count/skipped
文件内容以 BLOB 存库，归属隔离与其它资源一致（普通用户仅见自己的文件）。
"""
from __future__ import annotations

import hmac
import json
import mimetypes
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import String, Text, and_, case, cast, func, literal, or_, select, true, union_all
from sqlalchemy.orm import Session, defer
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from ..audit import RESOURCE_FILE, client_ip, write_audit
from ..db import get_db
from ..engine.dsl import ImportSpec
from ..engine.nodes import EXCEL_EXTENSIONS, parse_excel_bytes
from ..engine.nodes.file_import import FileRevisionError, IssueQuery, IssueSink, PreparedFile, prepare_file
from ..engine.nodes.sources import validate_csv_upload
from ..models import FileAsset, Flow, FlowVersion, OrgMember, User, _reusable_file_node
from ..schemas import FileRename
from ..services.file_replacement import FileReference, replacement_preview, replacement_revision
from ..services.import_issues import IssueCsv
from .deps import can_access, get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/files", tags=["files"])

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB


def _row(a: FileAsset) -> dict:
    return {
        "id": a.id,
        "filename": a.filename,
        "content_type": a.content_type,
        "size": a.size,
        "sheet_names": a.sheet_names or [],
        "created_at": a.created_at.isoformat() if a.created_at else None,
        # Run50-B：重命名/替换时间（存量库 NULL = 从未替换过；替换后刷新）
        "updated_at": a.updated_at.isoformat() if a.updated_at else None,
    }


def _file_asset(
    db: Session, user: User, file_id: int, *, need: str = "read", content: bool = False,
) -> FileAsset:
    """元数据操作不取二进制。组织角色由现有资源权限规则判定。"""
    q = db.query(FileAsset).filter(FileAsset.id == file_id)
    if not user.is_admin:
        memberships = db.query(OrgMember.org_id).filter(OrgMember.user_id == user.id)
        if need == "write":
            memberships = memberships.filter(OrgMember.role.in_(("owner", "admin", "editor")))
        # 在读取原文件内容前就限制范围，避免越权请求加载其他账号的文件。
        q = q.filter(or_(
            and_(FileAsset.org_id.is_(None), FileAsset.owner_id == user.id),
            FileAsset.org_id.in_(memberships),
        ))
    if not content:
        q = q.options(defer(FileAsset.content))
    asset = q.one_or_none()
    if asset is None or not can_access(user, asset, db=db, need=need):
        raise HTTPException(status_code=404, detail="资源不存在")
    return asset


def _visible_flows(user: User):
    """归档和回收站中的流程也可恢复。可见性与编辑权限分开判定。"""
    q = select(Flow.id, Flow.name, Flow.current_version).select_from(Flow)
    editable = and_(Flow.deleted_at.is_(None), Flow.archived.is_(False))
    if not user.is_admin:
        q = q.outerjoin(
            OrgMember, and_(OrgMember.org_id == Flow.org_id, OrgMember.user_id == user.id),
        ).filter(or_(
            and_(Flow.org_id.is_(None), Flow.owner_id == user.id),
            OrgMember.id.is_not(None),
        ))
        editable = and_(editable, or_(
            Flow.org_id.is_(None), OrgMember.role.in_(("owner", "admin", "editor")),
        ))
    return q.add_columns(editable.label("editable")).cte("visible_flows")


def _reference_query(db: Session, user: User, file_id: int | None = None):
    """版本地址仍能调用任一保留版本。统计在数据库内去重，详情仅取匹配的文件节点。"""
    visible = _visible_flows(user)
    drafts = select(
        Flow.id.label("flow_id"), literal(0).label("version_id"),
        literal(None, String).label("version"), Flow.dsl.label("dsl"),
    ).select_from(Flow).join(visible, visible.c.id == Flow.id)
    versions = select(
        FlowVersion.flow_id, FlowVersion.id, FlowVersion.version, FlowVersion.dsl,
    ).select_from(FlowVersion).join(visible, visible.c.id == FlowVersion.flow_id)
    definitions = union_all(drafts, versions).subquery("definitions")
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        nodes = func.json_each(definitions.c.dsl, "$.nodes").table_valued("key", "type", "value")
        # 无效的旧节点元素跳过，避免把普通字符串再次当成 JSON 解析。
        node = case((nodes.c.type == "object", nodes.c.value), else_="{}")
        position = nodes.c.key
        kind = func.json_extract(node, "$.type")
        raw_id = func.json_extract(node, "$.config.file_id")
    elif dialect == "postgresql":
        array = func.json_extract_path(definitions.c.dsl, "nodes")
        array = case((func.json_typeof(array) == "array", array), else_=func.json_build_array())
        nodes = func.json_array_elements(array).table_valued("value", with_ordinality="ordinality")
        node = nodes.c.value
        position = nodes.c.ordinality
        kind = func.json_extract_path_text(node, "type")
        raw_id = func.json_extract_path_text(node, "config", "file_id")
    else:
        raise HTTPException(status_code=503, detail="当前数据库暂时无法核对文件引用，操作已取消")

    # 兼容数字和字符串编号。避免在 PostgreSQL 中直接把存量的非数字字段强转为整数。
    key = func.ltrim(func.trim(cast(raw_id, String)), "+0")
    source = definitions.join(nodes, true())
    conditions = (kind == "excel_source", raw_id.is_not(None))
    if file_id is None:
        return (
            select(key, func.count(definitions.c.flow_id.distinct()))
            .select_from(source).where(*conditions).group_by(key)
        )
    return (
        select(
            visible.c.id, visible.c.name, visible.c.current_version, visible.c.editable,
            definitions.c.version, cast(node, Text),
        )
        .select_from(source.join(visible, visible.c.id == definitions.c.flow_id))
        .where(*conditions, key == str(file_id))
        .order_by(visible.c.id, definitions.c.version_id.desc(), position)
    )


def _find_file_refs(db: Session, user: User, file_id: int) -> list[FileReference]:
    refs: dict[int, FileReference] = {}
    rows = db.execute(_reference_query(db, user, file_id).execution_options(yield_per=100))
    for fid, name, current, editable, version, raw in rows:
        if fid not in refs:
            refs[fid] = FileReference(fid, name)
        ref = refs[fid]
        node = json.loads(raw)
        if version is None:
            ref.draft.append(node)
            if editable and _reusable_file_node(node):
                ref.can_reuse = True
        else:
            ref.published.setdefault(version, []).append(node)
            if version == current:
                ref.published_version = version
    return list(refs.values())


def _file_ref_counts(db: Session, user: User) -> dict[int, int]:
    """同一流程的多个节点、草稿和所有仍保留的发布版本只计一次。"""
    counts: dict[int, int] = {}
    for key, count in db.execute(_reference_query(db, user)):
        if key and key.isascii() and key.isdecimal() and len(key) <= 19:
            counts[int(key)] = count
    return counts


def _visible(db: Session, user: User, *, deleting: bool = False):
    """可见文件查询（Run48-E）：管理员全量，普通用户仅自己的——列表/统计/清理统一口径。"""
    q = db.query(FileAsset)
    if not user.is_admin:
        memberships = db.query(OrgMember.org_id).filter(OrgMember.user_id == user.id)
        if deleting:
            memberships = memberships.filter(OrgMember.role.in_(("owner", "admin", "editor")))
        q = q.filter(
            FileAsset.owner_id == user.id,
            or_(FileAsset.org_id.is_(None), FileAsset.org_id.in_(memberships)),
        )
    return q


def _batch_assets(db: Session, user: User, ids: list[int], *, download: bool):
    """批量读取有权限的条目。未授权文件仅判断是否存在，不加载或透出文件名和内容。"""
    q = _visible(db, user, deleting=not download).filter(FileAsset.id.in_(ids))
    if not download:
        q = q.options(defer(FileAsset.content))
    assets = {asset.id: asset for asset in q}
    missing = set(ids) - assets.keys()
    forbidden = {
        key for (key,) in db.query(FileAsset.id).filter(FileAsset.id.in_(missing))
    } if missing and not user.is_admin else set()
    return assets, forbidden


def _like_pattern(s: str) -> str:
    """LIKE 模糊模式：转义通配符 %/_ 与转义符本身（escape='\\'），按字面量匹配。

    Run49-A：与 runs.py / notifications.py 的 _escape_like 同款实现——关键词含
    %/_/\\ 时按字面匹配，防通配符注入（搜「100%」不会退化成匹配全部）。
    """
    escaped = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Run49-A：文件列表排序白名单（sort 参数），非法值由 FastAPI Literal 校验返回 422
_FILE_SORT_COLUMNS: dict[str, Any] = {
    "filename": FileAsset.filename,
    "created_at": FileAsset.created_at,
    "size": FileAsset.size,
}


def _files_order_by(sort: str | None, order: str | None) -> tuple[Any, ...]:
    """sort/order → ORDER BY 表达式。默认 created_at desc——上传即创建、时间单调
    递增，与原来的 id desc 序等价，无参请求行为不变（Run49-A 验收口径）。"""
    col = _FILE_SORT_COLUMNS[sort or "created_at"]
    return (col.desc() if order != "asc" else col.asc(),)


@router.get("")
def list_files(
    keyword: str | None = Query(
        default=None,
        max_length=128,
        description="Run49-A 文件名 LIKE 子串匹配（%/_/\\\\ 转义按字面量；空串/纯空白等同不传）",
    ),
    sort: Literal["filename", "created_at", "size"] | None = Query(
        default=None,
        description="Run49-A 排序字段白名单：filename / created_at / size（默认 created_at）",
    ),
    order: Literal["asc", "desc"] | None = Query(
        default=None,
        description="Run49-A 排序方向：asc / desc（默认 desc）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    include_stats: bool = False,
    include_refs: bool = True,
):
    """文件列表（Run49-A 搜索 + 排序）。归属隔离沿 _visible 口径不变：
    keyword 只过滤当前用户可见的文件，sort 只在可见集内生效。"""
    q = _visible(db, user)
    if keyword is not None and keyword.strip():
        q = q.filter(FileAsset.filename.ilike(_like_pattern(keyword.strip()), escape="\\"))
    assets = q.options(defer(FileAsset.content)).order_by(*_files_order_by(sort, order), FileAsset.id.desc()).all()
    rows = [_row(a) for a in assets]
    # 导入向导只需要文件元数据。资产页则一次取回列表和统计，不重复解析每个版本。
    if not include_refs and not include_stats:
        return rows
    inventory = assets
    if include_stats and keyword and keyword.strip():
        inventory = _visible(db, user).with_entities(FileAsset.id, FileAsset.size).all()
    counts = _file_ref_counts(db, user) if inventory else {}
    for row in rows:
        row["ref_count"] = counts.get(row["id"], 0)
    if include_stats:
        return {"items": rows, "stats": _inventory_stats(inventory, counts)}
    return rows


def _inventory_stats(rows, counts: dict[int, int]) -> dict[str, int]:
    return {
        "count": len(rows),
        "total_bytes": sum(r.size for r in rows),
        "orphan_count": sum(1 for r in rows if not counts.get(r.id)),
    }


@router.get("/stats")
def file_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """存储统计（Run48-E）：可见文件数 / 总占用字节 / 无引用文件数。

    orphan = 引用计数 0 的文件数（_file_ref_counts 同口径：按可见流程扫描
    excel_source 节点）；归属隔离与列表一致——普通用户只看自己的文件，
    管理员全量。查询只取 id/size 两列，不加载 BLOB 内容（膨胀控制场景下
    统计本身不能成为新的内存开销）。
    """
    rows = _visible(db, user).with_entities(FileAsset.id, FileAsset.size).all()
    counts = _file_ref_counts(db, user) if rows else {}
    return _inventory_stats(rows, counts)


@router.post("/cleanup-orphans")
def cleanup_orphans(
    request: Request,
    all_users: bool = Query(default=False, description="管理员传 true 清理所有用户的孤儿文件（默认仅清理自己的）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量清理无引用文件（Run48-E 资产膨胀控制）。

    - 孤儿判定与 stats/列表同口径：_file_ref_counts 扫描可见流程后计数为 0；
    - owner 隔离：默认只清理自己的文件；管理员带 all_users=true 清全量
      （引用扫描同步切到全量流程口径）；普通用户带 all_users=true → 403；
    - 无孤儿幂等：{deleted: 0} 不报错（前端按钮仅在有孤儿时可点，双保险）；
    - 审计汇总一行：action=file_cleanup / resource=file，detail 带 deleted
      计数与 all_users（与 Run36-D audit_purge 先例一致：deleted=0 也留痕，
      批量清理是显式管理操作）。
    """
    if all_users and not user.is_admin:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    q = _visible(db, user, deleting=True)
    if not all_users:
        q = q.filter(FileAsset.owner_id == user.id)
    rows = q.with_entities(FileAsset.id).all()
    counts = _file_ref_counts(db, user) if rows else {}
    orphan_ids = [r.id for r in rows if counts.get(r.id, 0) == 0]
    deleted = 0
    if orphan_ids:
        deleted = q.filter(FileAsset.id.in_(orphan_ids)).delete(synchronize_session=False)
    write_audit(
        db,
        user,
        "file_cleanup",
        RESOURCE_FILE,
        detail={"deleted": deleted, "all_users": all_users},
        ip=client_ip(request),
    )
    db.commit()
    return {"deleted": deleted}


class BatchFileDeleteBody(BaseModel):
    """Run51-D 批量删除文件请求体：ids 数组（非空 ≤100），force 语义同单删。"""

    ids: list[int]
    force: bool = False


@router.post("/batch-delete")
def batch_delete_files(
    body: BatchFileDeleteBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量删除文件（Run51-D）：ids 数组，逐条归属校验 + 引用检查，返回 {deleted, skipped, details}。

    - 非空 ≤100；同请求内重复 id 只处理一次（同 Run47-E testcases batch-delete 先例）；
    - 逐条校验：不存在 → skipped(not_found)；他人文件 → skipped(forbidden)——批量
      场景不抛 404（否则一条越权就毁掉整批），静默跳过并报告，口径与单删
      get_owned_or_404 的 can_access 一致（管理员可删任意用户文件）；
    - 每条删除前引用检查：被 excel_source 节点引用且未显式 force → skipped(referenced)，
      force=true 语义同单删（DELETE /{id}?force=true，引用它的流程运行时才报错）；
    - 审计：每个被删文件落一行 action=file_delete / resource=file / batch=True，
      detail 带 deleted/skipped 计数（对齐 Run47-E testcases batch-delete 先例）；
    - 与 Run48-E cleanup-orphans 的分工：cleanup 只清「无引用」文件（一键清孤儿），
      本端点按显式勾选批量删（含带引用文件须 force），两个入口互不替代。
    """
    if not body.ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    if len(body.ids) > 100:
        raise HTTPException(status_code=422, detail="一次最多删除 100 个文件")
    assets, forbidden = _batch_assets(db, user, body.ids, download=False)
    counts = _file_ref_counts(db, user) if assets and not body.force else {}
    doomed: list[FileAsset] = []
    skipped: list[dict[str, Any]] = []
    for file_id in dict.fromkeys(body.ids):
        asset = assets.get(file_id)
        if asset is None:
            reason = "forbidden" if file_id in forbidden else "not_found"
            skipped.append({"id": file_id, "filename": None, "reason": reason})
            continue
        if counts.get(file_id):
            skipped.append({"id": file_id, "filename": asset.filename, "reason": "referenced"})
            continue
        doomed.append(asset)
    for asset in doomed:
        write_audit(
            db,
            user,
            "file_delete",
            RESOURCE_FILE,
            asset.id,
            {
                "batch": True,
                "deleted": len(doomed),
                "skipped": len(skipped),
                "force": body.force,
            },
            ip=client_ip(request),
        )
        db.delete(asset)
    db.commit()
    return {"deleted": len(doomed), "skipped": len(skipped), "details": skipped}


# ---------- Run53-B 文件下载（单文件 + 批量 zip，资产闭环最后一环） ----------


def _content_disposition_attachment(filename: str) -> str:
    """RFC 5987 附件文件名：latin-1 安全兜底 + UTF-8 filename*（中文原样）。

    仿 flows.py export_flow 先例——HTTP 头只能 latin-1，直接放中文会炸；
    filename* 由浏览器解码为原始上传名，文件名保持原样不做清洗。
    """
    ascii_fallback = "".join(c for c in filename if ord(c) < 128) or "file"
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(filename)}'


def _content_type_for(name: str) -> str:
    """按扩展名推断 Content-Type（下载用）：已知映射 → mimetypes 猜测 → octet-stream。

    与上传/运行期解析的扩展名口径一致（.csv 与 .xlsx 解析路径不同）；
    未知类型统一 application/octet-stream，不做基于 BLOB 内容的嗅探。
    """
    ext = _ext_of(name)
    known = {
        ".csv": "text/csv",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    }
    if ext in known:
        return known[ext]
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _unique_zip_name(filename: str, used: set[str]) -> str:
    """zip 内重名自动加序号后缀：A.csv → A (1).csv → A (2).csv（扩展名保持）。"""
    if filename not in used:
        return filename
    stem, dot, ext = filename.rpartition(".")
    n = 1
    while True:
        candidate = f"{stem} ({n}){dot}{ext}" if dot else f"{filename} ({n})"
        if candidate not in used:
            return candidate
        n += 1


class BatchFileDownloadBody(BaseModel):
    """Run53-B 批量下载请求体：ids 数组（非空 ≤100），同请求重复 id 只处理一次。"""

    ids: list[int]


@router.post("/batch-download")
def batch_download_files(
    body: BatchFileDownloadBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量 zip 下载（Run53-B）：勾选文件打包成一个 zip 返回，body 为二进制。

    - ids 非空 ≤100（空/超限 422）；同请求重复 id 只处理一次（同 Run51-D batch-delete）；
    - 逐条 can_access 归属校验：不存在 → skipped(not_found)、他人文件 →
      skipped(forbidden)、内容缺失 → skipped(missing)——批量场景不抛 404
      （否则一条越权毁掉整批），与 batch-delete 的 skipped 语义一致；
    - zipfile 内存打包（ZIP_STORED 存储原字节不转码），zip 内文件名用原始上传名，
      重名自动加序号后缀「A (1).csv」；响应 application/zip +
      Content-Disposition attachment files-<n>.zip（n = 实际打包数）；
    - 计数与跳过明细走响应头（body 是二进制没法带 JSON）：X-Download-Count /
      X-Download-Skipped / X-Download-Details（ASCII JSON，≤100 条上限内安全）；
    - 全部被跳过 → 404 带 detail（审计仍落一行 count=0 留痕）；
    - 审计一行 action=file_download_batch / resource=file，detail 带 count/skipped。
    """
    if not body.ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    if len(body.ids) > 100:
        raise HTTPException(status_code=422, detail="一次最多下载 100 个文件")
    assets, forbidden = _batch_assets(db, user, body.ids, download=True)
    entries: list[FileAsset] = []
    skipped: list[dict[str, Any]] = []
    for file_id in dict.fromkeys(body.ids):
        asset = assets.get(file_id)
        if asset is None:
            reason = "forbidden" if file_id in forbidden else "not_found"
            skipped.append({"id": file_id, "filename": None, "reason": reason})
            continue
        if not asset.content:
            skipped.append({"id": file_id, "filename": asset.filename, "reason": "missing"})
            continue
        entries.append(asset)

    write_audit(
        db,
        user,
        "file_download_batch",
        RESOURCE_FILE,
        detail={"count": len(entries), "skipped": len(skipped)},
        ip=client_ip(request),
    )
    db.commit()
    if not entries:
        raise HTTPException(
            status_code=404, detail="没有可下载的文件（所选文件均不存在、无权访问或内容缺失）"
        )

    import io
    import zipfile

    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for asset in entries:
            name = _unique_zip_name(asset.filename, used)
            used.add(name)
            zf.writestr(name, asset.content)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": _content_disposition_attachment(f"files-{len(entries)}.zip"),
            "X-Download-Count": str(len(entries)),
            "X-Download-Skipped": str(len(skipped)),
            "X-Download-Details": json.dumps(skipped, ensure_ascii=True),
        },
    )


@router.post("", status_code=201)
async def upload_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """上传 Excel/CSV 文件。校验扩展名与大小，解析出 sheet 名列表后存库。"""
    filename = (file.filename or "").strip()
    lower = filename.lower()
    if not lower.endswith(EXCEL_EXTENSIONS):
        raise HTTPException(
            status_code=422,
            detail=f"仅支持 {', '.join(EXCEL_EXTENSIONS)} 文件，收到: {filename or '(无名文件)'}",
        )
    content = await file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=422, detail="文件超过 10MB 上限")
    if not content:
        raise HTTPException(status_code=422, detail="文件内容为空")
    # 工作簿解析和 CSV 全文件校验是同步操作，避免占用处理其他请求的事件循环。
    sheet_names = await run_in_threadpool(_validate_and_parse, filename, content)

    asset = FileAsset(
        filename=filename,
        content=content,
        content_type=file.content_type or "",
        size=len(content),
        sheet_names=sheet_names,
        owner_id=user.id,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset, attribute_names=["created_at", "updated_at"])
    return _row(asset)


def _validate_and_parse(filename: str, content: bytes) -> list[str]:
    """上传/替换共用校验：解析前先做一次校验，文件损坏/空表尽早报错。

    返回 xlsx 的 sheet 名列表（csv 返回空——csv 无 sheet 概念，列表页显示 1）。
    与运行期 excel_source 共用解码与行解析规则。
    """
    sheet_names: list[str] = []
    try:
        if filename.lower().endswith(".csv"):
            validate_csv_upload(content)
        else:
            import io as _io

            import openpyxl

            wb = openpyxl.load_workbook(_io.BytesIO(content), read_only=True)
            try:
                sheet_names = list(wb.sheetnames)
            finally:
                wb.close()
            parse_excel_bytes(content, filename)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"文件解析失败: {exc}") from exc
    return sheet_names


def _ext_of(name: str) -> str:
    """取小写扩展名（含点）；无扩展名返回空串。"""
    return f".{name.rsplit('.', 1)[-1].lower()}" if "." in name else ""


@router.patch("/{file_id}")
def rename_file(
    file_id: int,
    body: FileRename,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """重命名文件（Run50-B）：只改展示名，内容/id 不变。

    - 扩展名须与原文件一致：.csv 与 .xlsx 解析路径不同（引擎按文件名后缀选
      csv/openpyxl 分支），改名换后缀会改变运行期解析行为，直接 422 拦截；
    - 允许重名（同目录下出现同名文件由前端弹窗提示，不阻断）；
    - 审计 action=rename，detail 带 old_name/new_name（不涉及敏感内容）。
    """
    asset = _file_asset(db, user, file_id, need="write")
    new_name = body.filename.strip()
    if not new_name:
        raise HTTPException(status_code=422, detail="文件名不能为空")
    old_ext = _ext_of(asset.filename)
    new_ext = _ext_of(new_name)
    if old_ext not in EXCEL_EXTENSIONS or new_ext != old_ext:
        raise HTTPException(
            status_code=422,
            detail=f"重命名不能修改扩展名（须保持 {old_ext or '(原扩展名)'}）",
        )
    old_name = asset.filename
    asset.filename = new_name
    write_audit(
        db,
        user,
        "rename",
        RESOURCE_FILE,
        asset.id,
        {"old_name": old_name, "new_name": new_name},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(asset, attribute_names=["updated_at"])
    return _row(asset)


def _read_replacement(asset: FileAsset, file: UploadFile) -> tuple[dict, bytes]:
    """预览与实际覆盖共用校验。同步路由在线程池读取和解析，避免阻塞事件循环。"""
    filename = (file.filename or "").strip()
    old_ext = _ext_of(asset.filename)
    new_ext = _ext_of(filename)
    if old_ext not in EXCEL_EXTENSIONS or new_ext != old_ext:
        raise HTTPException(
            status_code=422,
            detail=f"替换文件扩展名须与原名一致（{old_ext}），收到: {filename or '(无名文件)'}",
        )
    content = file.file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=422, detail="文件超过 10MB 上限")
    if not content:
        raise HTTPException(status_code=422, detail="文件内容为空")
    try:
        sheet_names = _validate_and_parse(filename, content)
    except HTTPException as exc:
        # 第三方解析器的底层错误可能带有原始数据。
        raise HTTPException(status_code=422, detail="文件解析失败，请检查格式或重新另存后再试") from exc
    return {
        "filename": filename, "content_type": file.content_type or "",
        "size": len(content), "sheet_names": sheet_names,
    }, content


@router.post("/{file_id}/replacement-preview")
def preview_replacement(
    file_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """核对替换影响，不持久化上传内容，也不修改草稿、版本或文件资产。"""
    asset = _file_asset(db, user, file_id, need="write", content=True)
    incoming, content = _read_replacement(asset, file)
    refs = _find_file_refs(db, user, file_id)
    return replacement_preview(_row(asset), asset.content, incoming, content, refs)


@router.post("/{file_id}/replace")
def replace_file(
    file_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    expected_revision: Annotated[str | None, Form(max_length=128)] = None,
):
    """覆盖内容并保留文件 ID、名称和归属。旧客户端可继续只上传 file。"""
    asset = _file_asset(db, user, file_id, need="write", content=expected_revision is not None)
    incoming, content = _read_replacement(asset, file)
    current = _row(asset)
    original = asset.content if expected_revision is not None else None
    # 文件可能在解析时被改名、删除或替换。条件更新与审计在同一事务内完成。
    target = db.query(FileAsset).filter(
        FileAsset.id == file_id, FileAsset.owner_id == asset.owner_id,
        FileAsset.org_id == asset.org_id, FileAsset.filename == asset.filename,
        FileAsset.created_at == asset.created_at, FileAsset.updated_at == asset.updated_at,
    )
    if asset.org_id is not None and not user.is_admin:
        target = target.filter(FileAsset.org_id.in_(
            db.query(OrgMember.org_id).filter(
                OrgMember.user_id == user.id, OrgMember.role.in_(("owner", "admin", "editor")),
            )
        ))
    if expected_revision is not None:
        target = target.filter(FileAsset.content == original)
    updated = target.update({
        FileAsset.content: content, FileAsset.content_type: incoming["content_type"],
        FileAsset.size: incoming["size"], FileAsset.sheet_names: incoming["sheet_names"],
    }, synchronize_session=False)
    if updated != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="原文件已变化，请刷新列表并重新核对")

    if expected_revision is not None:
        # 已取得文件写锁。按旧快照与当前引用复核，出现冲突则回滚，不写替换审计。
        refs = _find_file_refs(db, user, file_id)
        actual = replacement_revision(current, original or b"", incoming, content, refs)
        if not hmac.compare_digest(expected_revision.encode(), actual.encode()):
            db.rollback()
            raise HTTPException(status_code=409, detail="文件或引用流程已变化，请重新核对后再替换")

    write_audit(
        db,
        user,
        "replace",
        RESOURCE_FILE,
        asset.id,
        {"filename": asset.filename, "old_size": current["size"], "new_size": len(content)},
        ip=client_ip(request),
    )
    db.refresh(asset, attribute_names=["content_type", "size", "sheet_names", "updated_at"])
    result = _row(asset)
    db.commit()
    return result


class PrepareFileRequest(IssueQuery):
    sheet: str = ""
    encoding: str = "auto"
    import_spec: ImportSpec | None = None


def _prepare_import(
    asset: FileAsset, body: PrepareFileRequest, issue_sink: IssueSink | None = None,
) -> PreparedFile:
    if not asset.content:
        raise HTTPException(status_code=404, detail="文件内容缺失，无法读取")
    try:
        return prepare_file(
            asset.content, asset.filename, body.sheet, body.encoding, body.import_spec,
            query=body, issue_sink=issue_sink,
        )
    except FileRevisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{file_id}/prepare")
def prepare_import(
    file_id: int,
    body: PrepareFileRequest,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PreparedFile:
    """读取原始表头和样本。提交映射时预览修正后的值，不修改文件资产。"""
    response.headers["Cache-Control"] = "no-store"
    return _prepare_import(_file_asset(db, user, file_id, content=True), body)


@router.post("/{file_id}/issues.csv", response_class=StreamingResponse)
def export_import_issues(
    file_id: int,
    body: PrepareFileRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """按已提交的映射和修正导出所有匹配问题，不导出未确认的批量预览。"""
    asset = _file_asset(db, user, file_id, content=True)
    if body.focus or body.batch:
        raise HTTPException(status_code=422, detail="请先结束单元格定位和批量预览，再下载问题清单")
    output = IssueCsv()
    try:
        try:
            report = _prepare_import(asset, body, output.append)
            length = output.rewind()
        except OSError as exc:
            raise HTTPException(status_code=507, detail="暂时无法生成问题清单，请按列或原值筛选后重试") from exc
        write_audit(
            db, user, "file_download", RESOURCE_FILE, asset.id,
            {"kind": "import_issues", "count": report.issue_filtered}, ip=client_ip(request),
        )
        db.commit()
        return StreamingResponse(
            output.chunks(),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="file-{file_id}-issues.csv"',
                "Content-Length": str(length),
                "Cache-Control": "no-store",
            },
            background=BackgroundTask(output.stream.close),
        )
    except BaseException:
        output.stream.close()
        raise


@router.get("/{file_id}/preview")
def preview_file(
    file_id: int,
    rows: int = Query(default=5, ge=1, le=50),
    sheet: str = Query(default=""),
    has_header: bool = Query(default=True),
    encoding: str = Query(default="auto"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """按节点配置解析文件并返回前 N 行（属性面板即时预览）。

    encoding 仅 .csv 生效（auto=自动检测；显式编码失败报可读错误），
    与运行期 excel_source 解析共用同一解码路径，预览与结果一致。
    """
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    try:
        df = parse_excel_bytes(asset.content, asset.filename, sheet, has_header, encoding)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"解析失败: {exc}") from exc
    return {
        "schema": [c.model_dump() for c in df.schema],
        "records": df.records[:rows],
        "total": df.row_count,
    }


@router.get("/{file_id}/refs")
def file_refs(
    file_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """删除前引用查询：扫描可见流程的 DSL，返回引用该文件的流程列表。

    管理员扫描全部流程，普通用户仅自己的个人流程及所在组织的可见流程。
    按流程去重计入可恢复草稿和所有仍保留的发布版本。
    """
    _file_asset(db, user, file_id)
    refs = [ref.summary() for ref in _find_file_refs(db, user, file_id)]
    return {"total": len(refs), "flows": refs}


@router.get("/{file_id}/download")
def download_file(
    file_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """下载原始文件（Run53-B）：资产闭环「上传→预览→下载→删除」的最后一步。

    - 归属校验 get_owned_or_404：越权/不存在统一 404（不泄露存在性）；
    - 内容缺失（BLOB 存库场景的「磁盘缺失」等价语义，content 为空）→ 404；
    - 响应 attachment 带原始上传名（RFC 5987 filename* 支持中文，仿 export_flow
      先例）+ Content-Type 按扩展名推断（_content_type_for，未知 octet-stream）；
    - 审计 action=file_download / resource=file，resource_id=file id，
      detail 带文件名（名称/ID 级别，无敏感内容）。
    """
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    if not asset.content:
        raise HTTPException(status_code=404, detail="文件内容缺失，无法下载")
    write_audit(
        db,
        user,
        "file_download",
        RESOURCE_FILE,
        asset.id,
        {"filename": asset.filename},
        ip=client_ip(request),
    )
    db.commit()
    return Response(
        content=asset.content,
        media_type=_content_type_for(asset.filename),
        headers={"Content-Disposition": _content_disposition_attachment(asset.filename)},
    )


@router.delete("/{file_id}", status_code=204)
def delete_file(
    file_id: int,
    force: bool = Query(default=False, description="有引用时是否强制删除"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """删除文件。被 excel_source 节点引用时默认 409 拦截（detail 列出引用流程）；
    前端弹窗显式确认后带 ?force=true 强制删除——引用它的流程运行时才会报错。"""
    asset = _file_asset(db, user, file_id, need="delete")
    refs = [] if force else _find_file_refs(db, user, file_id)
    if refs:
        names = "、".join(f"「{f.name}」" for f in refs)
        raise HTTPException(
            status_code=409,
            detail=(
                f"文件「{asset.filename}」被 {len(refs)} 个流程引用（{names}），"
                "删除后这些流程将无法运行。请先解除引用，或确认强制删除。"
            ),
        )
    db.delete(asset)
    db.commit()
