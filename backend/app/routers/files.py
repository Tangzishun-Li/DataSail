"""文件资产：Excel/CSV 上传与预览（Run 13：excel_source 数据源节点的数据来源）。

- POST /api/files：multipart 上传 .xlsx/.xlsm/.csv（上限 10MB），解析 sheet 名后落库
- GET  /api/files/{id}/preview：返回前 N 行解析结果（属性面板预览）
- GET  /api/files/{id}/refs：删除前引用查询（O5，仿数据源 refs 先例）——
  扫描可见流程 DSL，找 excel_source 节点 config.file_id 命中，返回 {total, flows:[{id,name}]}
- DELETE /api/files/{id}：有引用时 409 拦截（detail 列出引用流程）；
  前端弹窗显式确认后带 ?force=true 强制删除（引用它的流程运行时才会报错）
文件内容以 BLOB 存库，归属隔离与其它资源一致（普通用户仅见自己的文件）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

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


@router.get("")
def list_files(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(FileAsset)
    if not user.is_admin:
        q = q.filter(FileAsset.owner_id == user.id)
    assets = q.order_by(FileAsset.id.desc()).all()
    counts = _file_ref_counts(db, user)
    rows = [_row(a) for a in assets]
    for row in rows:
        row["ref_count"] = counts.get(row["id"], 0)
    return rows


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
