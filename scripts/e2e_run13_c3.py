#!/usr/bin/env python3
"""C3 E2E 冒烟：流程模板库（场景一键新建 + 空画布引导联动）
验证：列表页「从模板新建」弹窗 → 分类/卡片/字段字典 → 选数据源 → 创建 → 画布 8 节点 →
试运行出结果；空画布引导「从场景模板新建」→ 应用到画布。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run13.py [base_url]
"""
import sys
import json
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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
        return json.loads(r.read() or b"null")


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试数据源：进销存演示库（库存预警模板的真实数据）
    import os
    db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "examples/inventory/inventory.db"))
    ds = api("/api/datasources", "POST",
             {"name": "C3 E2E 进销存", "db_type": "sqlite", "host": "", "port": 0,
              "database": "", "username": "", "password": "",
              "options": {"path": db_path}}, token=token)
    DS_ID = ds["id"]

    # 空 DSL 流程（验证空画布引导联动）
    empty = api("/api/flows", "POST", {"name": "C3 E2E 空流程", "description": "", "dsl": {"nodes": [], "edges": []}}, token=token)
    EMPTY_ID = empty["id"]

    created_flow = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # ---- 登录 ----
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            # ---- 1. 列表页「从模板新建」入口 ----
            page.click("button:has-text('从模板新建')")
            page.wait_for_selector("text=从模板新建流程", timeout=5000)
            check("列表页打开模板弹窗", True)

            # ---- 2. 分类 + 卡片 + 字段字典 ----
            page.click("button:has-text('库存管理')")
            page.click(".ds-modal-in button:has-text('库存预警')")
            check("模板卡片展示（分类切换 + 选中）", True)
            page.wait_for_selector("text=预警标记（预警/正常）", timeout=5000)
            check("模板详情含字段字典/参数说明", True)

            # ---- 3. 选数据源 + 创建 ----
            page.click("[data-testid=ds-select]")
            page.click("div:has-text('C3 E2E 进销存') >> nth=-1")
            page.fill("input[placeholder^='如：库存预警']", "C3 E2E 库存预警")
            page.click("button:has-text('创建并打开')")
            page.wait_for_url("**/#/flows/*", timeout=10000)
            created_flow = int(page.url.rstrip("/").split("/")[-1])
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            node_count = page.locator(".react-flow__node").count()
            check("创建后进入画布且模板节点齐全", node_count == 7, f"{node_count} 节点")

            # ---- 4. 试运行出结果（阈值 20：奥利奥 15 / 火腿肠 7 预警，其余正常） ----
            # P2：模板声明了 threshold 参数，参数栏自动展开——等它出现再点试运行（否则被「请先填写试运行参数」拦下）
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=库存低于阈值，请补货", timeout=15000)
            page.wait_for_timeout(800)
            warn_rows = page.locator("text=库存低于阈值，请补货").count()
            ok_rows = page.locator("text=库存充足").count()
            check("试运行出结果（预警/正常双分支）", warn_rows >= 1 and ok_rows >= 1, f"预警{warn_rows} 正常{ok_rows}")
            page.screenshot(path="/tmp/c3_template_run.png", full_page=False)

            # ---- 5. 空画布引导联动（apply 模式） ----
            # 合并后 UI：空画布直接提供「使用示例模板 / 常量数据演示」按钮（dispatch apply-template 事件），无中间弹窗
            page.goto(BASE + f"/#/flows/{EMPTY_ID}")
            page.wait_for_selector("text=从左侧节点库开始你的第一条数据流", timeout=10000)
            page.click("button:has-text('常量数据演示')")
            page.wait_for_timeout(1500)
            apply_count = page.locator(".react-flow__node").count()
            check("空画布引导 → 模板应用（2 节点）", apply_count == 2, f"{apply_count} 节点")

            # ---- 0 JS 错误 ----
            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

            browser.close()
    finally:
        # 清理
        try:
            if created_flow:
                api(f"/api/flows/{created_flow}", "DELETE", token=token)
            api(f"/api/flows/{EMPTY_ID}", "DELETE", token=token)
            api(f"/api/datasources/{DS_ID}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
