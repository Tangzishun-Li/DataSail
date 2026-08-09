#!/usr/bin/env python3
"""W10 生产模式验证：ErrorBoundary 兜底 UI 在生产构建下不显示错误详情（仅通用文案）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_w10_prod.py [base_url]
"""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5187"
TITLE = "页面出现异常"
DEV_MSG = "W10 冒烟注入"
passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors: list[str] = []
    page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

    # 1. 生产构建下登录页崩溃 → 兜底 UI（外层边界，无需登录）
    page.goto(BASE + "/#/login?w10crash")
    page.wait_for_selector(f"text={TITLE}", timeout=10000)
    check("生产模式兜底标题出现", page.get_by_text(TITLE).count() >= 1)
    check("生产模式不泄露错误详情（无注入文案）", page.get_by_text(DEV_MSG).count() == 0)
    check("「刷新重试」按钮", page.get_by_role("button", name="刷新重试").count() >= 1)
    check("「返回流程列表」按钮", page.get_by_role("button", name="返回流程列表").count() >= 1)

    # 2. 恢复路径：返回流程列表 → 无 token 被重定向到登录页（无崩溃参数）→ 正常渲染
    page.get_by_role("button", name="返回流程列表").click()
    page.wait_for_selector("input[type=password]", timeout=10000)
    check("「返回流程列表」→ 登录页正常渲染", page.locator("input[type=password]").count() >= 1)
    check("登录页无兜底 UI", page.get_by_text(TITLE).count() == 0)

    # 3. 生产模式兜底留痕（componentDidCatch console.error 在构建后依然生效）
    page.goto(BASE + "/#/login?w10crash")
    page.wait_for_selector(f"text={TITLE}", timeout=10000)
    page.wait_for_timeout(500)
    boundary_logs = [e for e in js_errors if "[ErrorBoundary]" in e]
    check("生产模式 console 留有 [ErrorBoundary] 留痕", len(boundary_logs) >= 1, f"{len(boundary_logs)} 条")

    browser.close()

print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
for n in failed:
    print(f"  FAILED: {n}")
sys.exit(1 if failed else 0)
