"""图形验证码服务：生成 SVG 验证码 + 内存存储 + 300 秒过期。

无外部依赖（不使用 Pillow），生成带噪线/噪点的 SVG 图片。
SVG → base64 data URI 直接在前端 <img> 中渲染。
"""
from __future__ import annotations

import base64
import math
import random
import string
import time
from dataclasses import dataclass, field


_CAPTCHA_TTL = 300  # 300 秒 = 5 分钟过期
_CAPTCHA_LEN = 4    # 4 位数字


@dataclass
class CaptchaEntry:
    """内存中的验证码条目。"""
    answer: str
    created_at: float = field(default_factory=time.time)


# 内存存储：captcha_id → CaptchaEntry
_store: dict[str, CaptchaEntry] = {}


def _generate_id() -> str:
    """生成随机 captcha_id。"""
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=16))


def _cleanup_expired() -> None:
    """清理过期验证码。"""
    now = time.time()
    expired = [k for k, v in _store.items() if now - v.created_at > _CAPTCHA_TTL]
    for k in expired:
        del _store[k]


def generate_captcha() -> tuple[str, str]:
    """生成验证码。

    Returns:
        (captcha_id, svg_base64_data_uri)
        - captcha_id: 前端提交时携带
        - svg_base64_data_uri: 'data:image/svg+xml;base64,...' 可直接放 <img src>
    """
    _cleanup_expired()

    # 生成 4 位随机数字
    answer = "".join(random.choices(string.digits, k=_CAPTCHA_LEN))
    captcha_id = _generate_id()
    _store[captcha_id] = CaptchaEntry(answer=answer)

    svg = _render_svg(answer)
    svg_b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    data_uri = f"data:image/svg+xml;base64,{svg_b64}"
    return captcha_id, data_uri


def verify_captcha(captcha_id: str, user_answer: str) -> bool:
    """验证用户提交的验证码。

    Args:
        captcha_id: 生成时返回的 ID
        user_answer: 用户输入的答案

    Returns:
        True 表示验证通过（同时删除该验证码，防止重放）
    """
    entry = _store.get(captcha_id)
    if entry is None:
        return False

    # 检查过期
    if time.time() - entry.created_at > _CAPTCHA_TTL:
        del _store[captcha_id]
        return False

    # 比较（忽略前后空格）
    if entry.answer.strip() == user_answer.strip():
        del _store[captcha_id]  # 一次性使用
        return True

    return False


# ── SVG 渲染 ──

def _render_svg(answer: str) -> str:
    """渲染带噪线/噪点的 SVG 验证码图片。"""
    width, height = 160, 60
    # 字体颜色
    colors = ["#1a1a2e", "#2563eb", "#dc2626", "#059669", "#7c3aed", "#ea580c"]

    # 构建 SVG
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
        f'<rect width="{width}" height="{height}" fill="#f8fafc" rx="6"/>',
    ]

    # 噪线（3-5 条）
    for _ in range(random.randint(3, 5)):
        x1 = random.randint(0, width)
        y1 = random.randint(0, height)
        x2 = random.randint(0, width)
        y2 = random.randint(0, height)
        color = random.choice(["#d1d5db", "#9ca3af", "#6b7280"])
        stroke_w = random.uniform(0.5, 1.5)
        parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
            f'stroke="{color}" stroke-width="{stroke_w:.1f}" opacity="0.6"/>'
        )

    # 噪点（20-40 个小圆点）
    for _ in range(random.randint(20, 40)):
        cx = random.randint(5, width - 5)
        cy = random.randint(5, height - 5)
        r = random.uniform(0.8, 1.8)
        color = random.choice(["#d1d5db", "#9ca3af", "#e5e7eb"])
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r:.1f}" fill="{color}"/>')

    # 数字字符（带随机位移和旋转）
    char_spacing = width // (len(answer) + 1)
    for i, ch in enumerate(answer):
        x = char_spacing * (i + 1)
        y = height // 2 + random.randint(-8, 8)
        rotate = random.randint(-15, 15)
        color = random.choice(colors)
        font_size = random.randint(24, 32)
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="middle" '
            f'dominant-baseline="central" font-family="monospace,sans-serif" '
            f'font-size="{font_size}" font-weight="bold" fill="{color}" '
            f'transform="rotate({rotate},{x},{y})">{ch}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def get_captcha_count() -> int:
    """返回当前存活的验证码数量（监控用）。"""
    _cleanup_expired()
    return len(_store)
