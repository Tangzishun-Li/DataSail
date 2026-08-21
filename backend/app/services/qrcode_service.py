"""表单二维码生成服务（Run65-P7-4）。

- generate_qrcode(url, size, format)：单个 QR 码（PNG 位图 / SVG 矢量）
- generate_batch(forms_with_qr, layout)：批量 → ZIP（QR 图片 + index.html 打印页）
- generate_print_page(items, layout)：A4 打印页 HTML（黑白、切割线、每格含表单名 + 链接文字）

参照 00-完整架构设计.md 第六节「QR 码入口」+ 卡片 P7-4 body。
依赖：qrcode[pil]（轨道文本新依赖审批清单内）。
"""
from __future__ import annotations

import base64
import html
import io
import zipfile
from typing import Any

import qrcode
from qrcode.constants import ERROR_CORRECT_M
from qrcode.image.pil import PilImage
from qrcode.image.svg import SvgPathImage

# 尺寸档位：small(200px) / medium(400px) / large(800px)
SIZE_MAP: dict[str, int] = {"small": 200, "medium": 400, "large": 800}
DEFAULT_SIZE = "medium"

VALID_FORMATS = ("png", "svg")
VALID_LAYOUTS = ("grid", "list")


def resolve_size(size: str | None) -> int:
    """尺寸档位 → 像素；非法值回落 medium。"""
    return SIZE_MAP.get((size or DEFAULT_SIZE).lower(), SIZE_MAP[DEFAULT_SIZE])


def resolve_format(fmt: str | None) -> str:
    fmt = (fmt or "png").lower()
    return fmt if fmt in VALID_FORMATS else "png"


def generate_qrcode(url: str, size: str = DEFAULT_SIZE, fmt: str = "png") -> tuple[bytes, str]:
    """生成单个二维码。返回 (图片字节, media_type)。

    - png：qrcode[pil] 位图输出（白底黑码，缩放到档位 px）
    - svg：qrcode.image.svg 矢量输出（打印无损）
    """
    px = resolve_size(size)
    fmt = resolve_format(fmt)
    if not url:
        raise ValueError("url 不能为空")

    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=2)
    qr.add_data(url)
    qr.make(fit=True)

    if fmt == "svg":
        img = qr.make_image(image_factory=SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue(), "image/svg+xml"

    pil_img = qr.make_image(image_factory=PilImage, fill_color="black", back_color="white")
    try:
        resized = pil_img.get_image().resize((px, px))  # PIL Image
        out = io.BytesIO()
        resized.save(out, format="PNG")
        return out.getvalue(), "image/png"
    except Exception:
        # 缩放失败时回退原始位图（仍为有效 PNG）
        buf = io.BytesIO()
        pil_img.save(buf)
        return buf.getvalue(), "image/png"


def generate_print_page(items: list[dict[str, Any]], layout: str = "grid") -> str:
    """生成 A4 打印页 HTML。

    items: [{name, title, url, image_data_uri}]（image_data_uri 为 data:image/…;base64,…）
    - grid：每页 2×2（4 个/页）；list：每页 2 个（大码横排纵列）
    - 黑白配色 + 切割虚线，浏览器打印即用
    """
    esc = html.escape
    layout = layout if layout in VALID_LAYOUTS else "grid"

    cards: list[str] = []
    for it in items:
        name = esc(str(it.get("name") or f"表单 #{it.get('id', '?')}"))
        title = esc(str(it.get("title") or ""))
        url = esc(str(it.get("url") or ""))
        data_uri = it.get("image_data_uri") or ""
        title_html = f'<div class="title">{title}</div>' if title else ""
        cards.append(
            f"""    <div class="card">
      <div class="qr-wrap"><img src="{data_uri}" alt="{name} 二维码" /></div>
      <div class="meta">
        <div class="name">{name}</div>
        {title_html}
        <div class="url">{url}</div>
      </div>
    </div>"""
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>表单二维码打印页</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; color: #000; background: #fff; }}
  .page {{ width: 210mm; min-height: 297mm; margin: 0 auto; padding: 12mm; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8mm; }}
  .list {{ display: flex; flex-direction: column; gap: 10mm; }}
  .card {{
    border: 1px dashed #999;           /* 切割线 */
    border-radius: 4mm;
    padding: 8mm;
    display: flex; flex-direction: column; align-items: center; gap: 4mm;
    page-break-inside: avoid; break-inside: avoid;
  }}
  .grid .card {{ min-height: 120mm; }}
  .list .card {{ flex-direction: row; justify-content: center; min-height: 110mm; }}
  .qr-wrap img {{ width: 70mm; height: 70mm; display: block; }}
  .meta {{ text-align: center; max-width: 90mm; word-break: break-all; }}
  .list .meta {{ text-align: left; }}
  .name {{ font-size: 14pt; font-weight: 700; }}
  .title {{ font-size: 11pt; margin-top: 1.5mm; color: #222; }}
  .url {{ font-size: 8.5pt; margin-top: 2mm; color: #444; font-family: ui-monospace, monospace; }}
  .hint {{ text-align: center; font-size: 10pt; margin-bottom: 6mm; color: #333; }}
  @media print {{
    body {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
    .page {{ padding: 0; width: auto; }}
    .card {{ border-color: #666; }}
  }}
  @page {{ size: A4; margin: 12mm; }}
</style>
</head>
<body>
  <div class="page">
    <p class="hint">手机扫码填写 · DataSail 表单</p>
    <div class="{layout}">
{chr(10).join(cards)}
    </div>
  </div>
</body>
</html>
"""


def generate_batch(
    forms_with_qr: list[dict[str, Any]],
    layout: str = "grid",
) -> bytes:
    """打包 ZIP：每个表单一张 QR 图（qr/ 子目录）+ index.html 打印页。

    forms_with_qr: [{id, name, title, url, image_bytes, media_type}]
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        print_items: list[dict[str, Any]] = []
        for it in forms_with_qr:
            ext = "svg" if it.get("media_type") == "image/svg+xml" else "png"
            safe_name = _safe_filename(str(it.get("name") or f"form_{it.get('id')}"))
            arcname = f"qr/{safe_name}_{it.get('id')}.{ext}"
            zf.writestr(arcname, it["image_bytes"])
            print_items.append({
                "id": it.get("id"),
                "name": it.get("name"),
                "title": it.get("title"),
                "url": it.get("url"),
                "image_data_uri": _data_uri(it["image_bytes"], it.get("media_type") or "image/png"),
            })
        zf.writestr("index.html", generate_print_page(print_items, layout=layout))
    return buf.getvalue()


def _data_uri(data: bytes, media_type: str) -> str:
    return f"data:{media_type};base64," + base64.b64encode(data).decode("ascii")


def _safe_filename(name: str) -> str:
    """文件名安全化：保留中英文数字，其余替换为下划线。"""
    out = []
    for ch in name.strip():
        if ch.isalnum() or ch in "-_":
            out.append(ch)
        else:
            out.append("_")
    return "".join(out) or "form"
