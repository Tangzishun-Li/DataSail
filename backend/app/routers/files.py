"""文件资产：Excel/CSV 上传与预览（Run 13：excel_source 数据源节点的数据来源）。

- POST /api/files：multipart 上传 .xlsx/.xlsm/.csv（上限 10MB），解析 sheet 名后落库
- GET  /api/files/{id}/preview：返回前 N 行解析结果（属性面板预览）
- DELETE /api/files/{id}：删除（引用它的流程节点运行时才会报错）
文件内容以 BLOB 存库，归属隔离与其它资源一致（普通用户仅见自己的文件）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from ..db import get_db
from ..engine.nodes import EXCEL_EXTENSIONS, parse_excel_bytes
from ..models import FileAsset, User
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


@router.get("")
def list_files(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(FileAsset)
    if not user.is_admin:
        q = q.filter(FileAsset.owner_id == user.id)
    return [_row(a) for a in q.order_by(FileAsset.id.desc()).all()]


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
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """按节点配置解析文件并返回前 N 行（属性面板即时预览）。"""
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    try:
        df = parse_excel_bytes(asset.content, asset.filename, sheet, has_header)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"解析失败: {exc}") from exc
    return {
        "schema": [c.model_dump() for c in df.schema],
        "records": df.records[:rows],
        "total": df.row_count,
    }


@router.delete("/{file_id}", status_code=204)
def delete_file(
    file_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    asset = get_owned_or_404(db, FileAsset, file_id, user)
    db.delete(asset)
    db.commit()
