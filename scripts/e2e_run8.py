#!/usr/bin/env python3
# Run 8 E2E 冒烟：开放端口增强（GET/分页/CSV/运行历史 UI）
# 前置：后端 :8000 + 前端 :5173 已运行；开发库里有 e2e 流程（有运行记录）
# 用法：/Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run8.py
from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
SHOTS = "/Users/litz/codespace/DataSail/docs/screenshots"

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("  ok: " if cond else "  FAIL: ") + name + (f"  {extra}" if extra else ""))

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))

    # 1. 登录
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1200)
    check("登录成功", "/flows" in page.url or "流程" in page.content())

    # 2. 打开 e2e 流程（有运行记录）
    page.goto(BASE + "/#/flows")
    page.wait_for_timeout(700)
    opened = False
    for c in page.query_selector_all("[class*='card']"):
        try:
            if "e2e-run8" in c.inner_text():
                c.click()
                opened = True
                break
        except Exception:
            pass
    check("打开 e2e 流程", opened)
    page.wait_for_timeout(1200)
    check("画布出现", page.query_selector(".react-flow") is not None)

    # 3. 调用记录弹窗
    page.click("button:has-text('调用记录')")
    page.wait_for_timeout(900)
    check("调用记录弹窗打开", page.query_selector("text=最近 50 次") is not None)
    body = page.inner_text("body")
    check("记录含开放端口来源", "开放端口" in body)
    check("记录含状态列", "成功" in body or "失败" in body or "限流" in body)
    check("记录含耗时列", "ms" in body)
    page.screenshot(path=f"{SHOTS}/r8_runs_modal.png")
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    check("弹窗可关闭", page.query_selector("text=最近 50 次") is None)

    # 4. 文档页：GET/分页/CSV 章节
    page.goto(BASE + "/#/docs")
    page.wait_for_timeout(800)
    body = page.inner_text("body")
    check("文档含 GET 调用说明", "GET 调用" in body)
    check("文档含分页说明", "分页与 CSV 导出" in body)
    check("文档含运行历史说明", "运行历史" in body)

    # 5. 发布信息栏提示（打开已发布流程后应有发布条？仅在发布后出现 —— 跳过 UI 断言，直接 API 验证）
    # 6. JS 错误
    check("0 JS error", len(js_errors) == 0, f"{js_errors[:3]}")

    browser.close()

print()
fails = [r for r in results if not r[1]]
print(f"E2E Run8: {len(results) - len(fails)}/{len(results)} passed" + (f", FAILED: {[r[0] for r in fails]}" if fails else ""))
