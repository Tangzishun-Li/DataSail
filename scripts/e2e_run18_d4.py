#!/usr/bin/env python3
"""Run 18 E2E 冒烟：D4 空状态引导化（可复用 EmptyState + 下一步动作按钮）

覆盖（全部在「空数据」前提下验证一键开始正确动作）：
1) 流程页空状态 → 「从模板新建」打开模板弹窗、「新建流程」展开创建表单；
2) 数据源页空状态 → 「新增数据源」展开连接表单；
3) API Key 页空状态 → 引导文案「先发布一个流程」+「去发布流程」跳转流程页；
4) 定时任务页空状态 → 「新建定时任务」打开创建弹窗（无已发布流程时附「去发布流程」）；
5) 监控页空状态 → 「去试运行」跳转流程页；
6) 全程 0 JS 错误（无 console error / pageerror）。

前置：全新数据库（backend/datasail.db 不存在或为空），默认 admin/admin123。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run18_d4.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        def goto(path: str):
            page.goto(BASE + "/#/" + path)
            page.wait_for_load_state("networkidle")

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=还没有流程", timeout=10000)
        check("admin 登录成功且流程页呈现空状态", True)

        # ============ 1. 流程页空状态：从模板新建 / 新建流程 ============
        page.wait_for_selector("text=从模板新建", timeout=10000)
        tpl_btns = page.locator("text=从模板新建")
        # 空状态里的按钮（顶部工具条也有一枚，取空状态卡片内的主按钮）
        es_btn = page.locator(".card button:has-text('从模板新建')")
        check("流程空状态提供「从模板新建」主按钮", es_btn.count() >= 1, f"count={es_btn.count()}")
        es_btn.first.click()
        page.wait_for_selector("text=从模板新建流程", timeout=5000)  # 模板弹窗标题
        check("「从模板新建」打开模板弹窗", True)
        page.keyboard.press("Escape")
        page.wait_for_selector("text=从模板新建流程", state="detached", timeout=5000)

        es_btn2 = page.locator(".card button:has-text('新建流程')")
        check("流程空状态提供「新建流程」次要按钮", es_btn2.count() >= 1, f"count={es_btn2.count()}")
        es_btn2.first.click()
        page.wait_for_selector("input[placeholder='流程名称，如：库存查询']", timeout=5000)
        check("「新建流程」展开创建表单", True)
        page.click("button:has-text('取消')")
        page.wait_for_selector("input[placeholder='流程名称，如：库存查询']", state="detached", timeout=5000)

        # ============ 2. 数据源页空状态：新增数据源 → 展开表单 ============
        goto("datasources")
        page.wait_for_selector("text=还没有数据源", timeout=10000)
        es_ds = page.locator(".card button:has-text('新增数据源')")
        check("数据源空状态提供「新增数据源」按钮", es_ds.count() >= 1, f"count={es_ds.count()}")
        es_ds.first.click()
        page.wait_for_selector("input[placeholder='名称（必填）']", timeout=5000)
        check("「新增数据源」展开连接表单（弹窗）", True)
        # 关闭弹窗，避免遮挡后续页面（a1-patch 后表单为 Modal，无「收起表单」切换）
        page.click("button:has-text('取消')")

        # ============ 3. API Key 页空状态：引导文案 + 跳流程页 ============
        goto("apikeys")
        page.wait_for_selector("text=还没有 API Key", timeout=10000)
        page.wait_for_selector("text=先发布一个流程", timeout=5000)
        check("API Key 空状态含引导文案「先发布一个流程」", True)
        es_key = page.locator("button:has-text('去发布流程')")
        check("API Key 空状态提供「去发布流程」按钮", es_key.count() >= 1, f"count={es_key.count()}")
        es_key.first.click()
        page.wait_for_url("**/#/flows", timeout=10000)
        check("「去发布流程」跳转流程页", "/#/flows" in page.url)

        # ============ 4. 定时任务页空状态：新建定时任务（无已发布流程时附去发布） ============
        goto("schedules")
        page.wait_for_selector("text=还没有定时任务", timeout=10000)
        es_sched = page.locator("td button:has-text('新建定时任务')")
        check("定时任务空状态提供「新建定时任务」按钮", es_sched.count() >= 1, f"count={es_sched.count()}")
        page.wait_for_selector("td button:has-text('去发布流程')", timeout=5000)
        check("无已发布流程时附「去发布流程」次要按钮", True)
        es_sched.first.click()
        page.wait_for_selector("text=创建定时任务", timeout=5000)
        check("「新建定时任务」打开创建弹窗", True)
        page.keyboard.press("Escape")
        page.wait_for_selector("text=创建定时任务", state="detached", timeout=5000)

        # ============ 5. 监控页空状态：去试运行 → 跳流程页 ============
        goto("monitor")
        page.wait_for_selector("text=还没有运行记录", timeout=10000)
        es_mon = page.locator(".card button:has-text('去试运行')")
        check("监控空状态提供「去试运行」按钮", es_mon.count() >= 1, f"count={es_mon.count()}")
        es_mon.first.click()
        page.wait_for_url("**/#/flows", timeout=10000)
        check("「去试运行」跳转流程页", "/#/flows" in page.url)

        # ============ 6. JS 错误 ============
        time.sleep(1)
        check("全程 0 JS console error", len(js_errors) == 0, f"{len(js_errors)} 条: {js_errors[:3]}")
        check("全程 0 pageerror", len(page_errors) == 0, f"{len(page_errors)} 条: {page_errors[:3]}")

        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    for n in failed:
        print(f"  FAILED: {n}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
