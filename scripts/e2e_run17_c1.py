#!/usr/bin/env python3
"""Run 17 E2E 冒烟：UI-C1 画布左下角缩放百分比显示 + 50%/100%/适应画布预设

覆盖：
1) 画布左下角控件组含百分比显示（title=当前缩放 N%）与 50% / 100% / 适应画布 三个预设按钮；
2) 初始显示为合法百分比（10~250）；
3) 点击「回到 100%」→ 显示 100%；
4) 点击「缩放到 50%」→ 显示 50%；
5) 点击放大按钮 → 百分比上升；
6) 点击缩小按钮 → 百分比回落；
7) 点击「适应画布」→ 百分比更新为合法值；
8) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_c1.py [base_url] [api_url]
"""
import json
import re
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def read_zoom_pct(page) -> int:
    """读取左下角缩放百分比显示（如 100% → 100）。"""
    el = page.locator('div[title^="当前缩放"]')
    el.wait_for(timeout=5000)
    text = el.inner_text().strip()
    m = re.fullmatch(r"(\d+)%", text)
    return int(m.group(1)) if m else -1


def main():
    stamp = str(int(time.time()))
    name0 = f"C1冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        # ============ 1. 造一个临时流程（3 个节点，fitView 有内容可算） ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {"nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "查询", "config": {"sql": "SELECT 1 AS x", "params": []}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"params": []}},
            ], "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}]},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        # ============ 2. 打开编辑器，等控件组渲染 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        time.sleep(0.6)  # 等视口记忆恢复（80ms 定时器 + 动画）落定

        zoom_disp = page.locator('div[title^="当前缩放"]')
        zoom_disp.wait_for(timeout=5000)
        check("缩放百分比显示存在", zoom_disp.count() == 1, zoom_disp.inner_text().strip())

        pct0 = read_zoom_pct(page)
        check("初始百分比合法(10~250)", 10 <= pct0 <= 250, f"{pct0}%")

        btns = {
            "50%": page.locator('button[title="缩放到 50%"]'),
            "100%": page.locator('button[title="回到 100%"]'),
            "fit": page.locator('button[title="适应画布"]'),
            "in": page.locator('button[title="放大（Ctrl+滚轮）"]'),
            "out": page.locator('button[title="缩小（Ctrl+滚轮）"]'),
        }
        for k, b in btns.items():
            b.wait_for(timeout=5000)
        check("预设按钮齐全(50%/100%/适应画布/放大/缩小)",
              all(btns[k].count() == 1 for k in btns), "")

        # ============ 3. 一键回到 100% ============
        btns["100%"].click()
        page.wait_for_timeout(400)  # 200ms 动画 + 余量
        check("点击「回到 100%」后显示 100%", read_zoom_pct(page) == 100, f"{read_zoom_pct(page)}%")

        # ============ 4. 缩放到 50% ============
        btns["50%"].click()
        page.wait_for_timeout(400)
        check("点击「缩放到 50%」后显示 50%", read_zoom_pct(page) == 50, f"{read_zoom_pct(page)}%")

        # ============ 5. 放大按钮 → 百分比上升（50 → 60） ============
        btns["in"].click()
        page.wait_for_timeout(400)
        pct_in = read_zoom_pct(page)
        check("点击放大后百分比上升", pct_in > 50, f"{pct_in}%")

        # ============ 6. 缩小按钮 → 百分比回落 ============
        btns["out"].click()
        page.wait_for_timeout(400)
        pct_out = read_zoom_pct(page)
        check("点击缩小后百分比回落", pct_out < pct_in, f"{pct_out}% < {pct_in}%")

        # ============ 7. 适应画布 → 百分比更新为合法值 ============
        btns["fit"].click()
        page.wait_for_timeout(500)
        pct_fit = read_zoom_pct(page)
        check("点击「适应画布」后百分比合法", 10 <= pct_fit <= 250, f"{pct_fit}%")

        page.screenshot(path="/tmp/c1_zoom_controls.png")
        print("  截图: /tmp/c1_zoom_controls.png")

        # ============ 8. 清理 + JS 错误检查 ============
        api(f"/api/flows/{fid}", "DELETE", token=token)
        check("临时流程已清理", True)

        real_errors = [e for e in js_errors if "favicon" not in e.lower()]
        check("全程无 JS 错误", len(real_errors) == 0 and len(page_errors) == 0,
              "; ".join((real_errors + page_errors)[:3]))
        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
