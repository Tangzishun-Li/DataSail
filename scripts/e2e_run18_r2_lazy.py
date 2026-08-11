#!/usr/bin/env python3
"""Run 18 R2 E2E 冒烟：React.lazy 路由级懒加载（每页独立 chunk）

覆盖：
- 登录页首屏渲染（懒加载无白屏 / 无 JS error）；断言 Dashboard/FlowEditor 等页面 chunk
  在登录页阶段【未被请求】（证明代码真正按需加载，而非全量打进首屏 bundle）；
- 登录 → 工作台 Dashboard 正常渲染（data-testid=dashboard-page，懒加载 chunk 到位）；
- 进入流程编辑器（重组件：画布）正常渲染 .react-flow；断言 FlowEditorPage chunk 仅在
  进入编辑器后才被请求；
- 抽查监控页 / 文档页（更多懒加载 chunk 路径）+ 全程 0 JS error；
- 结束清理：删除冒烟流程 + 关闭浏览器。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run18_r2_lazy.py [base_url] [api_url]
"""
import os
import sys
import time

from playwright.sync_api import sync_playwright

from e2e_common import API, BASE, check, summary
from e2e_common import api as _api


def api(path, method="GET", body=None, token=None):
    """e2e_common.api 返回 (status, json)；本脚本只需要响应体。"""
    return _api(path, method, body, token)[1]


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 最小可用 DSL：开始 → 输出（画布渲染即可，不跑真实数据）
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    FLOW_ID = api("/api/flows", "POST",
                  {"name": "E2E R2 懒加载冒烟流程", "description": "R2 冒烟", "dsl": dsl}, token=token)["id"]
    created_ids = [FLOW_ID]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # 记录页面 chunk 模块的请求（vite dev 下懒加载 = 进入路由时才请求该模块图）
            fetched: list[str] = []
            page.on("request", lambda r: fetched.append(r.url) if "/src/pages/" in r.url else None)

            # ============ 1. 登录页首屏：懒加载无白屏 / 无 JS error ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.wait_for_timeout(600)  # 等首屏模块图稳定
            check("登录页渲染出密码输入框（无白屏）", page.locator("input[type=password]").count() == 1)
            login_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("登录页 0 JS error", len(login_errors) == 0, "; ".join(login_errors[:3]))

            # 懒加载证据：登录页阶段只该有 LoginPage 模块，Dashboard/FlowEditor 等不应被请求
            login_modules = [u for u in fetched if "/src/pages/" in u]
            check("登录页仅加载 LoginPage chunk（懒加载生效）",
                  any("LoginPage" in u for u in login_modules) and
                  not any("DashboardPage" in u or "FlowEditorPage" in u or "MonitorPage" in u for u in login_modules),
                  f"login_modules={[u.split('/src/pages/')[-1] for u in login_modules]}")

            # ============ 2. 登录 → 工作台 Dashboard ============
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.wait_for_selector("[data-testid=dashboard-page]", timeout=10000)
            check("登录后 Dashboard 正常渲染", page.locator("[data-testid=dashboard-page]").count() == 1)
            dash_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("Dashboard 加载 0 JS error", len(dash_errors) == 0, "; ".join(dash_errors[:3]))
            check("Dashboard chunk 已按需加载", any("DashboardPage" in u for u in fetched))
            check("编辑器 chunk 在 Dashboard 阶段仍未加载",
                  not any("FlowEditorPage" in u for u in fetched))

            # ============ 3. 进入流程编辑器（重组件：画布，懒加载收益最大） ============
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            try:
                page.wait_for_selector(".react-flow", timeout=20000)
            except Exception:
                print("DIAG url:", page.url)
                print("DIAG body:", page.inner_text("body")[:400].replace("\n", " | "))
                print("DIAG errors:", [e for e in console_errors if "favicon" not in e.lower()][:5])
                raise
            page.wait_for_timeout(800)
            check("编辑器画布 .react-flow 正常渲染", page.locator(".react-flow").count() >= 1)
            check("FlowEditorPage chunk 进入编辑器后才加载", any("FlowEditorPage" in u for u in fetched))
            editor_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("编辑器加载 0 JS error", len(editor_errors) == 0, "; ".join(editor_errors[:3]))

            # ============ 4. 抽查更多懒加载路由（监控/文档） ============
            page.goto(BASE + "/#/monitor")
            page.wait_for_timeout(1500)
            page.goto(BASE + "/#/docs")
            page.wait_for_timeout(1500)
            check("Monitor/Docs chunk 按需加载",
                  any("MonitorPage" in u for u in fetched) and any("DocsPage" in u for u in fetched))
            final_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(final_errors) == 0, "; ".join(final_errors[:3]))

            browser.close()
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    sys.exit(summary("Run 18 R2 懒加载 E2E"))


if __name__ == "__main__":
    main()
