#!/usr/bin/env python3
"""Run 12 E2E 冒烟：新增功能逐项验证
（HTTP 请求节点 / CSV 数据节点 / 模板库创建 / JSON 导入按钮 / 画布复制粘贴 / 常量 JSON 导入）
用法: python3 scripts/e2e_run12.py [base_url] [api_url]
"""
import sys
import json
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:5175"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8010"
FLOW_ID = None

from playwright.sync_api import sync_playwright

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def main():
    global FLOW_ID
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 清理历史残留的同名测试流程（多次运行会累积，且旧流程里的复制节点会遮挡点击）
    for f in api("/api/flows", token=token) or []:
        if f["name"] == "CSV 快速分析":
            try:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
            except Exception:
                pass
    print("[setup] 已清理历史测试流程")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=15000)
        check("登录并进入流程列表", True)

        # ---- 列表页：新增按钮可见 ----
        page.wait_for_selector("text=从模板新建", timeout=10000)
        check("「从模板新建」按钮可见", True)
        # C2 起「导入 JSON」按钮文案统一为「导入」（title=导入 .flow.json 流程包）
        check("「导入」按钮可见", page.locator("button:has-text('导入'):not(:has-text('导入中'))").count() > 0)

        # ---- P0-1：新建流程（空画布起步）自动带「开始」节点 ----
        page.click("button:has-text('新建流程')")
        page.fill("form input[placeholder*='流程名称']", "E2E 空画布测试")
        page.click("button:has-text('创建并打开')")
        page.wait_for_url("**/#/flows/*", timeout=15000)
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(1000)
        empty_nodes = page.locator(".react-flow__node").count()
        check("新建流程自动带「开始」节点", empty_nodes == 1, f"nodes={empty_nodes}")
        for f in api("/api/flows", token=token) or []:
            if f["name"] == "E2E 空画布测试":
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=从模板新建", timeout=10000)

        # ---- 从模板创建「CSV 快速分析」（快速上手分类下，先切分类再点卡片） ----
        page.click("button:has-text('从模板新建')")
        page.click("button:has-text('快速上手')")
        page.wait_for_selector("text=CSV 快速分析", timeout=10000)
        check("模板弹窗快速上手分类展示模板", page.locator("button:has-text('API 数据演示')").count() > 0 and page.locator("button:has-text('常量数据演示')").count() > 0)
        page.click("button:has-text('销售分析')")
        page.wait_for_selector("text=销售汇总", timeout=5000)
        check("销售分析分类含销售汇总", page.locator("button:has-text('销售汇总')").count() > 0)
        page.click("button:has-text('快速上手')")
        page.wait_for_selector("text=CSV 快速分析", timeout=5000)
        page.click("button:has-text('CSV 快速分析')")
        page.wait_for_timeout(300)
        # C3 模板弹窗（create 模式）：选卡片后需填流程名并提交（Enter 或「创建」）
        page.locator("input.input").last.fill("E2E 模板流程")
        page.keyboard.press("Enter")
        page.wait_for_url("**/#/flows/*", timeout=15000)
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(1200)
        node_count = page.locator(".react-flow__node").count()
        check("模板流程已创建并打开（4 节点）", node_count == 4, f"nodes={node_count}")
        # 记录测试流程 id 用于清理（取最新创建的那个）
        flows = api("/api/flows", token=token) or []
        for f in flows:
            if f["name"] == "CSV 快速分析":
                if FLOW_ID is None or f["id"] > FLOW_ID:
                    FLOW_ID = f["id"]
        print(f"[setup] 模板流程 id={FLOW_ID}")

        # ---- 节点库含新节点 ----
        page.wait_for_selector("text=HTTP 请求", timeout=10000)
        check("节点库包含「HTTP 请求」", True)
        check("节点库包含「CSV 数据」", page.locator("text=CSV 数据").count() > 0)

        # ---- 试运行：CSV 聚合出 2 行 ----
        page.click("button:has-text('试运行')")
        page.wait_for_selector("table", timeout=15000)
        page.wait_for_timeout(800)
        rows = page.locator("table tbody tr").count()
        first_row = page.locator("table tbody tr").first.inner_text()
        check("试运行输出 2 行汇总", rows == 2, f"rows={rows}")
        check("汇总数值正确（苹果 630）", "630" in first_row, first_row.replace("\n", "|"))

        # ---- 点击 CSV 节点 → 属性面板含「填入示例数据」 ----
        page.locator(".react-flow__node", has_text="CSV 数据").first.click()
        page.wait_for_selector("text=填入示例数据", timeout=10000)
        check("CSV 节点属性面板可用（示例按钮）", True)

        # ---- 新增 HTTP 请求节点：点击节点库 ----
        palette_item = page.locator("text=HTTP 请求").first
        palette_item.click()
        page.wait_for_timeout(600)
        node_count2 = page.locator(".react-flow__node").count()
        check("点击节点库添加 HTTP 节点", node_count2 == 5, f"nodes={node_count2}")
        page.locator(".react-flow__node", has_text="HTTP 请求").first.click()
        page.wait_for_selector("text=请求方法", timeout=10000)
        url_input = page.locator("input[placeholder*='api.example.com']")
        check("HTTP 属性面板含请求地址输入框", url_input.count() > 0)

        # ---- 画布复制粘贴：选中节点 → Ctrl+C → Ctrl+V ----
        # 先点画布空白处清空选中（原生鼠标点击，绕过可点击性检查），再点 CSV 节点
        page.mouse.click(700, 450)
        page.wait_for_timeout(300)
        # force：新加的 HTTP 节点可能部分遮挡 CSV 节点，强制点击以选中
        page.locator(".react-flow__node", has_text="CSV 数据").first.click(force=True)
        page.wait_for_timeout(200)
        page.keyboard.press("Control+c")
        page.wait_for_timeout(300)
        page.keyboard.press("Control+v")
        page.wait_for_timeout(600)
        node_count3 = page.locator(".react-flow__node").count()
        check("Ctrl+C/V 复制节点（+1）", node_count3 == node_count2 + 1, f"nodes={node_count3}")

        # ---- Ctrl+D 快速复制 ----
        page.keyboard.press("Control+d")
        page.wait_for_timeout(600)
        node_count4 = page.locator(".react-flow__node").count()
        check("Ctrl+D 快速复制（再 +1）", node_count4 == node_count3 + 1, f"nodes={node_count4}")

        # ---- Ctrl+Z 撤销（撤销 Ctrl+D 的那次粘贴） ----
        page.keyboard.press("Control+z")
        page.wait_for_timeout(400)
        check("Ctrl+Z 撤销粘贴", page.locator(".react-flow__node").count() == node_count3, f"nodes={page.locator('.react-flow__node').count()}")

        # ---- 无 JS 控制台错误（除 favicon 外） ----
        real_errors = [e for e in console_errors if "favicon" not in e]
        check("无前端 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

        browser.close()

    # ---- 清理：删除测试流程 ----
    if FLOW_ID:
        api(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
        print(f"[cleanup] 已删除测试流程 {FLOW_ID}")

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
