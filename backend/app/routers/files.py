"""文件资产：Excel/CSV 上传与预览（Run 13：excel_source 数据源节点的数据来源）。

- POST /api/files：multipart 上传 .xlsx/.xlsm/.csv（上限 10MB），解析 sheet 名后落库
- GET  /api/files/{id}/preview：返回前 N 行解析结果（属性面板预览）
- POST /api/files/{id}/prepare：按原始行号预览和映射列，返回可修正的单元格问题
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

import json
import mimetypes
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit import RESOURCE_FILE, client_ip, write_audit
from ..db import get_db
from ..engine.dsl import ImportSpec
from ..engine.nodes import EXCEL_EXTENSIONS, parse_excel_bytes
from ..engine.nodes.file_import import PreparedFile, prepare_file
from ..models import FileAsset, Flow, User
from ..schemas import FileRename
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


def _find_file_refs(db: Session, user: User, file_id: int) -> list[Flow]:
    """扫描可见流程 DSL，返回引用该文件的流程（excel_source 节点 config.file_id 命中）。

    与数据源 refs 同构：管理员扫描全部流程，普通用户仅自己创建的流程；
    已归档流程同样计入（归档不代表永久弃用，删除后恢复即失效）。
    兼容字符串/数字两种存法（导入文件可能把 id 写成字符串）。
    """
    q = db.query(Flow)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    return [
        flow
        for flow in q.order_by(Flow.id).all()
        if any(
            node.get("type") == "excel_source"
            and str((node.get("config") or {}).get("file_id")) == str(file_id)
            for node in (flow.dsl or {}).get("nodes", [])
        )
    ]


def _file_ref_counts(db: Session, user: User) -> dict[int, int]:
    """一次扫描可见流程 DSL，统计每个文件被多少个流程引用（列表引用数徽标）。"""
    q = db.query(Flow)
    if not user.is_admin:
        q = q.filter(Flow.owner_id == user.id)
    counts: dict[int, int] = {}
    for flow in q.all():
        seen: set[int] = set()
        for node in (flow.dsl or {}).get("nodes", []):
            if node.get("type") != "excel_source":
                continue
            raw = (node.get("config") or {}).get("file_id")
            if raw is None:
                continue
            try:
                fid = int(raw)
            except (TypeError, ValueError):
                continue
            if fid not in seen:
                seen.add(fid)
                counts[fid] = counts.get(fid, 0) + 1
    return counts


def _visible(db: Session, user: User):
    """可见文件查询（Run48-E）：管理员全量，普通用户仅自己的——列表/统计/清理统一口径。"""
    q = db.query(FileAsset)
    if not user.is_admin:
        q = q.filter(FileAsset.owner_id == user.id)
    return q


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
):
    """文件列表（Run49-A 搜索 + 排序）。归属隔离沿 _visible 口径不变：
    keyword 只过滤当前用户可见的文件，sort 只在可见集内生效。"""
    q = _visible(db, user)
    if keyword is not None and keyword.strip():
        q = q.filter(FileAsset.filename.ilike(_like_pattern(keyword.strip()), escape="\\"))
    assets = q.order_by(*_files_order_by(sort, order)).all()
    counts = _file_ref_counts(db, user)
    rows = [_row(a) for a in assets]
    for row in rows:
        row["ref_count"] = counts.get(row["id"], 0)
    return rows


@router.get("/stats")
def file_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """存储统计（Run48-E）：可见文件数 / 总占用字节 / 无引用文件数。

    orphan = 引用计数 0 的文件数（_file_ref_counts 同口径：按可见流程扫描
    excel_source 节点）；归属隔离与列表一致——普通用户只看自己的文件，
    管理员全量。查询只取 id/size 两列，不加载 BLOB 内容（膨胀控制场景下
    统计本身不能成为新的内存开销）。
    """
    rows = _visible(db, user).with_entities(FileAsset.id, FileAsset.size).all()
    counts = _file_ref_counts(db, user)
    return {
        "count": len(rows),
        "total_bytes": sum(r.size for r in rows),
        "orphan_count": sum(1 for r in rows if counts.get(r.id, 0) == 0),
    }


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
    q = _visible(db, user)
    if not all_users:
        q = q.filter(FileAsset.owner_id == user.id)
    rows = q.with_entities(FileAsset.id, FileAsset.size).all()
    counts = _file_ref_counts(db, user)
    orphan_ids = [r.id for r in rows if counts.get(r.id, 0) == 0]
    deleted = 0
    if orphan_ids:
        deleted = db.query(FileAsset).filter(FileAsset.id.in_(orphan_ids)).delete(synchronize_session=False)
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
    seen: set[int] = set()
    doomed: list[FileAsset] = []
    skipped: list[dict[str, Any]] = []
    for file_id in body.ids:
        if file_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(file_id)
        asset = db.get(FileAsset, file_id)
        if asset is None:
            skipped.append({"id": file_id, "filename": None, "reason": "not_found"})
            continue
        if not can_access(user, asset):
            skipped.append({"id": file_id, "filename": asset.filename, "reason": "forbidden"})
            continue
        refs = _find_file_refs(db, user, file_id)
        if refs and not body.force:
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
    seen: set[int] = set()
    entries: list[FileAsset] = []
    skipped: list[dict[str, Any]] = []
    for file_id in body.ids:
        if file_id in seen:  # 同一请求内重复 id 只处理一次
            continue
        seen.add(file_id)
        asset = db.get(FileAsset, file_id)
        if asset is None:
            skipped.append({"id": file_id, "filename": None, "reason": "not_found"})
            continue
        if not can_access(user, asset):
            skipped.append({"id": file_id, "filename": asset.filename, "reason": "forbidden"})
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
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=422, detail="文件超过 10MB 上限")
    if not content:
        raise HTTPException(status_code=422, detail="文件内容为空")
    sheet_names = _validate_and_parse(filename, content)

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
    db.refresh(asset)
    return _row(asset)


def _validate_and_parse(filename: str, content: bytes) -> list[str]:
    """上传/替换共用校验：解析前先做一次校验，文件损坏/空表尽早报错。

    返回 xlsx 的 sheet 名列表（csv 返回空——csv 无 sheet 概念，列表页显示 1）。
    与运行期 excel_source 解析共用同一代码路径，预览与结果一致。
    """
    sheet_names: list[str] = []
    try:
        if filename.lower().endswith(".csv"):
            parse_excel_bytes(content, filename)
        else:
            import io as _io

            import openpyxl

            wb = openpyxl.load_workbook(_io.BytesIO(content), read_only=True)
            sheet_names = list(wb.sheetnames)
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
    asset = get_owned_or_404(db, FileAsset, file_id, user)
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
    db.refresh(asset)
    return _row(asset)


@router.post("/{file_id}/replace")
async def replace_file(
    file_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """替换上传（Run50-B）：用新内容覆盖旧文件，文件 id 不变。

    - 扩展名须与原文件一致（同 rename 口径：换后缀改变解析行为，422 拦截）；
    - 大小上限与解析校验复用上传逻辑（_validate_and_parse）；
    - 更新 content/size/content_type/sheet_names/updated_at，created_at/owner 不变；
    - id 不变 → 引用它的 excel_source 节点无需改动，下次运行自动用新数据
      （每日新增订单的 CSV 更新场景：不再需要删了重传、流程节点重选文件）；
    - 审计 action=replace，detail 带 filename/old_size/new_size。
    """
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    filename = (file.filename or "").strip()
    old_ext = _ext_of(asset.filename)
    new_ext = _ext_of(filename)
    if old_ext not in EXCEL_EXTENSIONS or new_ext != old_ext:
        raise HTTPException(
            status_code=422,
            detail=f"替换文件扩展名须与原名一致（{old_ext}），收到: {filename or '(无名文件)'}",
        )
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=422, detail="文件超过 10MB 上限")
    if not content:
        raise HTTPException(status_code=422, detail="文件内容为空")
    sheet_names = _validate_and_parse(filename, content)

    old_size = asset.size
    asset.content = content
    asset.content_type = file.content_type or ""
    asset.size = len(content)
    asset.sheet_names = sheet_names
    write_audit(
        db,
        user,
        "replace",
        RESOURCE_FILE,
        asset.id,
        {"filename": asset.filename, "old_size": old_size, "new_size": len(content)},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(asset)
    return _row(asset)


class PrepareFileRequest(BaseModel):
    sheet: str = ""
    encoding: str = "auto"
    import_spec: ImportSpec | None = None


@router.post("/{file_id}/prepare")
def prepare_import(
    file_id: int,
    body: PrepareFileRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PreparedFile:
    """读取原始表头和样本。提交映射时预览修正后的值，不修改文件资产。"""
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    try:
        return prepare_file(asset.content, asset.filename, body.sheet, body.encoding, body.import_spec)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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

    与数据源 refs（B3）同构——管理员扫描全部流程；普通用户仅自己创建的流程；
    已归档流程同样计入（归档不代表永久弃用，删除后恢复即失效）。
    """
    get_owned_or_404(db, FileAsset, file_id, user)
    refs = [{"id": f.id, "name": f.name} for f in _find_file_refs(db, user, file_id)]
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
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    refs = _find_file_refs(db, user, file_id)
    if refs and not force:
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
