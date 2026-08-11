#!/usr/bin/env python3
"""Run20-D 调度 cron 即时校验 + 下次运行预览 E2E 冒烟

覆盖（对照验收清单）：
1) API 层：GET /api/schedules/next_runs 合法 cron 返回 3 次递增时间；非法 cron 400；
2) 新建弹窗输入 `99 * * * *` → 输入框标红 + 「第 1 段（分）」错误文案 + 保存按钮禁用；
3) 输入 `0 9 * * *` → 「✓ 表达式有效」+ 「下次运行：」3 个 MM-DD HH:mm 预览；
4) 4 段表达式 → 「当前 4 段」错误提示；
5) 编辑态回填 cron → 同样即时校验 + 预览生效；
6) 全程 0 JS 错误；结束清理测试数据。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runD_cron.py [base_url] [api_url]
前置: 后端 + vite dev（VITE_PROXY_TARGET 指向后端）已运行。
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5297"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8033"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run20d-cron")
PREFIX = "run20d-cron"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, _tries: int = 4) -> dict:
    """请求后端；高负载环境下超时重试（指数退避），避免整机 pytest 风暴时误报。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    last: Exception | None = None
    for i in range(_tries):
        try:
            with urllib.request.urlopen(req, data=data, timeout=45) as r:
                raw = r.read()
                out = json.loads(raw) if raw else {}
                return out if isinstance(out, dict) else {}
        except urllib.error.HTTPError as exc:
            try:
                out = json.loads(exc.read() or b"null")
                return out if isinstance(out, dict) else {}
            except Exception:  # noqa: BLE001
                return {}
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (i + 1))
    raise last  # type: ignore[misc]


def api_status(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> int:
    """只取 HTTP 状态码（用于 400/401 断言）。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def sample_px(pg, x: float, y: float) -> tuple:
    """1x1 截图 → (r,g,b)。纯标准库解码 PNG（DataSail venv 无 PIL）。

    注意：headless Chrome 下表单控件 getComputedStyle().borderColor 会返回
    错误值（appearance:auto + light-dark UA 样式干扰 CSSOM），但实际绘制正确
    —— 因此边框颜色断言必须采样像素，不能读 computed style。
    """
    import struct
    import zlib

    raw = pg.screenshot(clip={"x": x, "y": y, "width": 1, "height": 1})
    # 按 chunk 结构收集全部 IDAT 数据（可能分多块）
    pos = 8  # 跳过 PNG 签名
    idat = b""
    while pos < len(raw):
        (length,) = struct.unpack(">I", raw[pos : pos + 4])
        ctype = raw[pos + 4 : pos + 8]
        if ctype == b"IDAT":
            idat += raw[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IEND":
            break
    data = zlib.decompress(idat)  # filter(1) + RGB(3)
    return tuple(data[1:4])


def border_red_pixels(pg, box: dict) -> int:
    """沿输入框 1px 边框环采样，返回红色像素数（danger 红 r>150,g<110,b<110）。"""
    pts = []
    for x in range(int(box["x"]) + 4, int(box["x"] + box["width"]) - 4, 3):
        pts.append((x, box["y"]))
        pts.append((x, box["y"] + box["height"] - 1))
    for y in range(int(box["y"]) + 4, int(box["y"] + box["height"]) - 4, 3):
        pts.append((box["x"], y))
        pts.append((box["x"] + box["width"] - 1, y))
    red = 0
    for x, y in pts:
        r, g, b = sample_px(pg, x, y)
        if r > 150 and g < 110 and b < 110:
            red += 1
    return red


def seed_flow_and_schedule(token: str) -> int:
    """建测试流程 + 发布 + 建 1 条定时任务（供编辑态回填），返回 schedule id。"""
    f = api("/api/flows", "POST", {
        "name": f"{PREFIX} 流程", "dsl": {
            "nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                      {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }}, token=token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    s = api("/api/schedules", "POST", {
        "name": f"{PREFIX} 任务", "flow_id": flow_id, "version": "v1",
        "cron": "0 9 * * *", "params": {"city": "Beijing"}, "enabled": True,
    }, token=token)
    return s["id"]


def cleanup(token: str):
    for s in api("/api/schedules", token=token):
        if s["name"].startswith(PREFIX):
            api(f"/api/schedules/{s['id']}", "DELETE", token=token)
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    sid = seed_flow_and_schedule(token)

    # ---------- 0) API 层直接验证 next_runs ----------
    nr = api("/api/schedules/next_runs?cron=" + urllib.parse.quote("0 9 * * *"), token=token)
    times = nr.get("next_runs", [])
    check("API 合法 cron 返回 3 次", len(times) == 3, f"count={len(times)}")
    check("API 时间严格递增", all(times[i] < times[i + 1] for i in range(len(times) - 1)), ",".join(times))
    check("API 全部 +08:00 上海时区", all(t.endswith("+08:00") for t in times))
    check("API 非法 cron 400", api_status("/api/schedules/next_runs?cron=" + urllib.parse.quote("99 * * * *"), token=token) == 400)
    check("API 未登录 401", api_status("/api/schedules/next_runs?cron=" + urllib.parse.quote("0 9 * * *")) == 401)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login", timeout=120000, wait_until="domcontentloaded")
            page.wait_for_selector("input[type=password]", timeout=60000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=60000)
            page.goto(BASE + "/#/schedules", timeout=120000, wait_until="domcontentloaded")
            page.wait_for_url("**/#/schedules", timeout=60000)
            page.wait_for_selector("text=新建定时任务", timeout=30000)
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length >= 1", timeout=60000,
            )

            # ---------- 1) 新建弹窗：非法 cron 即时标红 + 保存禁用 ----------
            page.click("button:has-text('新建定时任务')")
            page.wait_for_selector("text=创建定时任务", timeout=30000)
            page.wait_for_timeout(600)  # 等 ds-modal-in 入场动画结束，保证像素采样坐标稳定
            cron_input = page.locator("input.font-mono").first
            check("弹窗打开 cron 默认值", cron_input.input_value() == "0 9 * * *", cron_input.input_value())

            cron_input.fill("99 * * * *")
            page.wait_for_selector("text=第 1 段（分）", timeout=10000)
            err_visible = page.locator("text=第 1 段（分）").count() == 1
            has_danger_cls = "input-danger" in (cron_input.get_attribute("class") or "")
            # computed style 在 headless 下不可信，直接采样边框像素验证标红
            red_px = border_red_pixels(page, cron_input.bounding_box())
            check("非法 cron 标红 + 指出第 1 段", err_visible and has_danger_cls, f"red_px={red_px}")
            check("非法 cron 边框像素为红", red_px >= 20, f"red_px={red_px}")
            create_btn = page.locator("button:has-text('创建')")
            check("非法 cron 保存按钮禁用", create_btn.is_disabled())

            # 4 段表达式 → 段数错误提示
            cron_input.fill("0 9 * *")
            page.wait_for_selector("text=当前 4 段", timeout=10000)
            check("4 段表达式提示段数错误", page.locator("text=当前 4 段").count() == 1)

            # ---------- 2) 合法 cron：✓ 有效 + 3 次下次运行预览 ----------
            cron_input.fill("0 9 * * *")
            page.wait_for_selector("text=✓ 表达式有效", timeout=10000)
            page.wait_for_selector("text=下次运行：", timeout=15000)
            preview = page.locator("text=下次运行：").first.inner_text()
            m = re.findall(r"\d{2}-\d{2} \d{2}:\d{2}", preview)
            check("合法 cron 显示 ✓ 表达式有效", True)
            check("下次运行预览含 3 个时间", len(m) == 3, preview)
            create_btn = page.locator("button:has-text('创建')")
            check("合法 cron 保存按钮恢复可用", not create_btn.is_disabled())
            page.screenshot(path=os.path.join(SHOTS, "create-valid-preview.png"))

            # 关闭新建弹窗
            page.click("button:has-text('取消')")
            page.wait_for_selector("text=创建定时任务", state="detached", timeout=10000)

            # ---------- 3) 编辑态回填：同样即时校验 + 预览 ----------
            row = page.locator("table.tbl tbody tr", has_text=f"{PREFIX} 任务").first
            row.locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑定时任务", timeout=30000)
            page.wait_for_timeout(600)  # 等入场动画结束
            page.wait_for_selector("text=✓ 表达式有效", timeout=10000)
            page.wait_for_selector("text=下次运行：", timeout=15000)
            preview = page.locator("text=下次运行：").first.inner_text()
            m = re.findall(r"\d{2}-\d{2} \d{2}:\d{2}", preview)
            check("编辑态回填即校验 ✓ 有效", True)
            check("编辑态回填即有 3 次预览", len(m) == 3, preview)

            edit_input = page.locator("input.font-mono").first
            edit_input.fill("*/15 * * * *")
            page.wait_for_selector("text=✓ 表达式有效", timeout=10000)
            page.wait_for_function(
                "() => { const el = document.querySelector('input.font-mono'); return el && el.value === '*/15 * * * *' }",
                timeout=10000,
            )
            page.wait_for_timeout(1200)  # 等防抖 400ms + 请求返回
            preview = page.locator("text=下次运行：").first.inner_text()
            m = re.findall(r"\d{2}-\d{2} \d{2}:\d{2}", preview)
            check("编辑态改 */15 预览刷新 3 次", len(m) == 3, preview)
            check("*/15 分钟均为 15 的倍数", all(int(x.split(" ")[1].split(":")[1]) % 15 == 0 for x in m), preview)
            page.screenshot(path=os.path.join(SHOTS, "edit-stepped-preview.png"))

            # 取消编辑
            page.click("button:has-text('取消')")
            page.wait_for_selector("text=编辑定时任务", state="detached", timeout=10000)

            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={js_errors[:2]} pageerror={page_errors[:2]}")
    finally:
        cleanup(token)

    print(f"\nRun20-D 冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    import urllib.parse  # noqa: E402  （top 部 import 保持整洁）
    main()
