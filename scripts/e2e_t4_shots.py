#!/usr/bin/env python3
# UI-T4 截图：登录页（正常 + 错误抖动）+ 流程列表（新玻璃导航）+ 编辑器（沉浸式隐藏导航）
# 前置：后端 :8012 + 本 worktree vite :5178 已运行（见任务验收命令）
import os
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5178"
SHOTS = os.path.join(os.path.dirname(__file__), "..", "docs", "screenshots", "t4-shell")
os.makedirs(SHOTS, exist_ok=True)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)

        # 1. 登录页
        page.goto(BASE + "/#/login", wait_until="networkidle")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.wait_for_timeout(600)  # 等入场动画（ds-scale-in）结束
        page.screenshot(path=os.path.join(SHOTS, "1_login.png"), full_page=False)

        # 2. 错误态：错误密码 → shake 错误提示
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "wrong-pass")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_selector(".alert-error", timeout=15000)
        page.wait_for_timeout(500)
        page.screenshot(path=os.path.join(SHOTS, "2_login_error.png"), full_page=False)

        # 3. 正确登录 → 流程列表（带新导航）
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=15000)
        page.wait_for_selector("text=个流程", timeout=15000)
        page.wait_for_timeout(600)
        page.screenshot(path=os.path.join(SHOTS, "3_flows_nav.png"), full_page=False)

        # 4. 编辑器页沉浸式（导航隐藏行为保留）—— 打开第一个流程
        # 注意：HashRouter 的 a[href] 形如 "#/flows/8"，需去掉 # 再拼 BASE
        first = page.locator("main a[href*='/flows/']").first
        if first.count():
            href = first.get_attribute("href").lstrip("#")
            page.goto(BASE + "/#" + href, wait_until="networkidle")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            page.screenshot(path=os.path.join(SHOTS, "4_editor_immersive.png"), full_page=False)

        browser.close()
        print("saved to", SHOTS, sorted(os.listdir(SHOTS)))


if __name__ == "__main__":
    main()
