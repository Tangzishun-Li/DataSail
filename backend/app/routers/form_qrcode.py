"""表单二维码 API（Run65-P7-4）。

- GET  /api/forms/{id}/qrcode?size=medium&format=png — 单个表单 QR 码（PNG/SVG）
- POST /api/forms/qrcode/batch — 批量生成 → ZIP（QR 图片 + index.html 打印页）

QR 指向公开填写链接 /form/{token}。未发布表单同样可生成（扫码后由
form_public 的状态检查提示「表单未发布或已关闭」），见卡片验收第 5 条。
路由前缀 /api/forms 与 forms.py 共用；本文件端点均带 /qrcode 段，无路径冲突。
"""
from __future__ import annotations

import io
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Form, FormShare, User
from ..services.qrcode_service import VALID_FORMATS, generate_batch, generate_qrcode, resolve_format
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-qrcode"])

# 批量上限：防止一次打包过大拖垮 worker
MAX_BATCH = 50


def _ensure_share_token(db: Session, form: Form, user: User) -> str:
    """为二维码生成一个专用分享链接。

    form_shares 只存 token 哈希（明文不可逆），无法复用已有链接的明文；
    产品语义允许多链接并存（见 forms.py create_share），因此每次生成
    QR 都新建一个 token——旧链接不失效，撤销某个 QR 等价于撤销对应链接。
    """
    from .forms import _share_token_pair

    token, token_hash = _share_token_pair()
    share = FormShare(
        form_id=form.id,
        token_hash=token_hash,
        token_prefix=token[:8],
        created_by=user.id,
    )
    db.add(share)
    db.commit()
    return token


def _fill_url(request: Request, token: str) -> str:
    """公开填写页绝对 URL（后端同源 /form/{token}，nginx 反代后即公网地址）。"""
    base = str(request.base_url).rstrip("/")
    return f"{base}/form/{token}"


@router.get("/{form_id}/qrcode")
def get_form_qrcode(
    form_id: int,
    request: Request,
    size: str = Query(default="medium", description="small(200)/medium(400)/large(800)"),
    format: str = Query(default="png", description="png / svg"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """GET /api/forms/{id}/qrcode — 单个表单 QR 码图片。

    未发布表单也可生成（扫码后显示「表单未发布」提示）。
    """
    form = get_owned_or_404(db, Form, form_id, user)
    fmt = resolve_format(format)
    token = _ensure_share_token(db, form, user)
    url = _fill_url(request, token)
    data, media_type = generate_qrcode(url, size=size, fmt=fmt)
    ext = "svg" if media_type == "image/svg+xml" else "png"
    filename = f"form_{form.id}_qrcode.{ext}"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


class QrCodeBatchRequest(BaseModel):
    """批量生成请求体。"""

    form_ids: list[int] = Field(..., min_length=1, max_length=MAX_BATCH)
    size: str = "medium"
    format: str = "png"
    layout: str = "grid"


@router.post("/qrcode/batch")
def batch_qrcode(
    body: QrCodeBatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """POST /api/forms/qrcode/batch — 批量生成 QR 码 ZIP。

    ZIP 内容：qr/<表单名>_<id>.<png|svg> + index.html（A4 打印页）。
    """
    if body.format not in VALID_FORMATS:
        raise HTTPException(422, f"format 仅支持 {VALID_FORMATS}")
    if body.layout not in ("grid", "list"):
        raise HTTPException(422, 'layout 仅支持 "grid" / "list"')
    ids = list(dict.fromkeys(body.form_ids))  # 去重保序
    if len(ids) > MAX_BATCH:
        raise HTTPException(422, f"一次最多 {MAX_BATCH} 个表单")

    items: list[dict] = []
    missing: list[int] = []
    for fid in ids:
        try:
            form = get_owned_or_404(db, Form, fid, user)
        except HTTPException:
            missing.append(fid)
            continue
        token = _ensure_share_token(db, form, user)
        url = _fill_url(request, token)
        data, media_type = generate_qrcode(url, size=body.size, fmt=body.format)
        items.append({
            "id": form.id,
            "name": form.name,
            "title": form.title,
            "url": url,
            "image_bytes": data,
            "media_type": media_type,
        })

    if not items:
        raise HTTPException(404, f"表单不存在或无权访问: {missing}")

    zip_bytes = generate_batch(items, layout=body.layout)
    # 完整性自检：ZIP 结构必须可读且包含 index.html
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        if "index.html" not in zf.namelist():
            raise HTTPException(500, "ZIP 打包异常：缺少 index.html")

    headers = {
        "Content-Disposition": 'attachment; filename="form_qrcodes.zip"',
        "X-Qr-Count": str(len(items)),
    }
    if missing:
        headers["X-Qr-Missing"] = ",".join(map(str, missing))
    return Response(content=zip_bytes, media_type="application/zip", headers=headers)
