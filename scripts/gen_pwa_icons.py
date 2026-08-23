"""M0 PWA 图标栅格化：按 App.tsx 品牌 Logo 同款几何与配色重绘 192/512 PNG。

风格沿用（frontend/src/App.tsx Logo 组件，48×48 viewBox）：
- 渐变色块圆角矩形：#60a5fa → #3b82f6 (45%) → #8b5cf6，对角线方向
- 白色双帆 + 桅杆 + 波浪，描边高光 rgba(255,255,255,0.22)

any 用途：图标满幅（同 Logo 视觉）；maskable 用途：内容缩至安全区 66%，背景延伸到边缘。
"""
from PIL import Image, ImageDraw
import math
import os

GRAD = [(0x60, 0xA5, 0xFA), (0x3B, 0x82, 0xF6), (0x8B, 0x5C, 0xF6)]


def grad_color(t: float) -> tuple:
    a, b = GRAD[0], GRAD[1]
    c, d = GRAD[1], GRAD[2]
    if t < 0.45:
        u = t / 0.45
        return tuple(round(a[i] + (b[i] - a[i]) * u) for i in range(3))
    u = (t - 0.45) / 0.55
    return tuple(round(c[i] + (d[i] - c[i]) * u) for i in range(3))


def draw_logo(size: int, scale: float = 1.0, radius_ratio: float = 13 / 46) -> Image.Image:
    """在 size×size 画布上绘制品牌 Logo；scale 控制整体缩放（maskable 用 <1）。"""
    s = size * scale
    off = (size - s) / 2
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # 渐变层：沿 Logo 的对角渐变轴 (4,2)→(44,46)，逐行铺色后裁出圆角矩形
    grad = Image.new("RGBA", (size, size))
    gd = ImageDraw.Draw(grad)
    x0, y0, x1, y1 = 4 / 48, 2 / 48, 44 / 48, 46 / 48
    ax, ay = (x1 - x0), (y1 - y0)
    denom = ax * ax + ay * ay
    px = [
        grad_color(
            max(0.0, min(1.0, ((xx / size - x0) * ax + (yy / size - y0) * ay) / denom))
        )
        + (255,)
        for yy in range(size)
        for xx in range(size)
    ]
    grad.putdata(px)

    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    r = round(s * radius_ratio)
    md.rounded_rectangle([off, off, off + s, off + s], radius=r, fill=255)
    img.paste(grad, (0, 0), mask)

    dr = ImageDraw.Draw(img)
    k = s / 48  # Logo 坐标系 → 目标尺寸

    def P(x: float, y: float) -> tuple:
        return (off + x * k, off + y * k)

    # 前帆：三角 (14.5,36.5)-(23.5,11.5)-(32.5,36.5)，白 95%
    dr.polygon([P(14.5, 36.5), P(23.5, 11.5), P(32.5, 36.5)], fill=(255, 255, 255, 242))
    # 后帆：(23.5,11.5)-(30.5,24.5)-(23.5,24.5)，白 45%
    dr.polygon([P(23.5, 11.5), P(30.5, 24.5), P(23.5, 24.5)], fill=(255, 255, 255, 115))
    # 桅杆：竖线 (23.5,11.5)→(23.5,36.5)，宽 1.6，白 85%
    mw = max(1, round(1.6 * k))
    dr.line([P(23.5, 11.5), P(23.5, 36.5)], fill=(255, 255, 255, 217), width=mw)
    # 波浪：两段圆弧 (11,41.5)→(22,41.5)→(33,41.5)，宽 2，白 75%
    # SVG: M11 41.5c3.6,-2.6 7.4,-2.6 11,0 s7.4,2.6 11,0 —— 前半上拱、后半下拱
    ww = max(1, round(2 * k))
    pts = []
    steps = 24
    for i in range(steps + 1):
        u = i / steps
        pts.append(P(11 + 11 * u, 41.5 - 2.0 * math.sin(math.pi * u)))
    for i in range(1, steps + 1):
        u = i / steps
        pts.append(P(22 + 11 * u, 41.5 + 2.0 * math.sin(math.pi * u)))
    dr.line(pts, fill=(255, 255, 255, 191), width=ww, joint="curve")
    return img


out = "frontend/public/icons"
import os

os.makedirs(out, exist_ok=True)
draw_logo(192).save(f"{out}/icon-192.png", optimize=True)
draw_logo(512).save(f"{out}/icon-512.png", optimize=True)
# maskable：内容 66% 安全区，底色延伸到边缘（Android 圆形/圆角裁切不切帆）
draw_logo(192, scale=0.72).save(f"{out}/icon-maskable-192.png", optimize=True)
draw_logo(512, scale=0.72).save(f"{out}/icon-maskable-512.png", optimize=True)
print("icons written:", os.listdir(out))
