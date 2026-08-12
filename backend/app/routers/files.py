"""文件资产：Excel/CSV 上传与预览（Run 13：excel_source 数据源节点的数据来源）。

- POST /api/files：multipart 上传 .xlsx/.xlsm/.csv（上限 10MB），解析 sheet 名后落库
- GET  /api/files/{id}/preview：返回前 N 行解析结果（属性面板预览）
- GET  /api/files/{id}/refs：删除前引用查询（O5，仿数据源 refs 先例）——
  扫描可见流程 DSL，找 excel_source 节点 config.file_id 命中，返回 {total, flows:[{id,name}]}
- DELETE /api/files/{id}：有引用时 409 拦截（detail 列出引用流程）；
  前端弹窗显式确认后带 ?force=true 强制删除（引用它的流程运行时才会报错）
- GET  /api/files/stats：存储统计（Run48-E）——{count, total_bytes, orphan_count}，
  orphan = 引用计数 0 的文件数；归属隔离与列表一致（普通用户仅自己，管理员全量）
- POST /api/files/cleanup-orphans：批量删除引用计数 0 的文件（Run48-E 资产膨胀控制）——
  owner 隔离（默认只清自己的）；管理员带 all_users=true 清全量；审计汇总一行
  action=file_cleanup 带 deleted 计数；无孤儿幂等返回 {deleted: 0}
文件内容以 BLOB 存库，归属隔离与其它资源一致（普通用户仅见自己的文件）。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session

from ..audit import RESOURCE_FILE, client_ip, write_audit
from ..db import get_db
from ..engine.nodes import EXCEL_EXTENSIONS, parse_excel_bytes
from ..models import FileAsset, Flow, User
from .deps import get_current_user, get_owned_or_404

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

    sheet_names: list[str] = []
    # 上传时先做一次解析校验：文件损坏/空表尽早报错；xlsx 顺便拿到 sheet 名
    try:
        if lower.endswith(".csv"):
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
