#!/usr/bin/env python3
"""Run O1 E2E 冒烟：关于弹窗 + 检查更新（自动更新第一步）

覆盖：/api/meta 公开返回 {name, version, environment}（无需登录）；
登录后顶部「关于」→ 弹窗展示产品名 / 当前版本(后端 /api/meta) / 前端构建版本 /
后端地址；「检查更新」在未配置更新源时 Toast 提示「未配置更新源（UPDATE_URL）」
且不报错；弹窗可关闭；页面 0 JS error。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_runO1.py [base_url] [api_url]
"""
import sys
import json
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"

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
        return json.loads(raw) if raw else {}


def main():
    # ---- 后端接口（公开，无需登录） ----
    meta = api("/api/meta")
    check("meta 公开返回产品名 DataSail", meta.get("name") == "DataSail", str(meta.get("name")))
    check("meta 版本为 1.3.1", meta.get("version") == "1.3.1", str(meta.get("version")))
    check("meta 含 environment", isinstance(meta.get("environment"), str) and bool(meta["environment"]))

    try:
        api("/api/meta/updates")
        check("未配置更新源 → 501", False, "意外返回 200")
    except urllib.error.HTTPError as e:
        detail = json.loads(e.read() or b"{}").get("detail", "")
        check("未配置更新源 → 501", e.code == 501 and detail == "未配置更新源（UPDATE_URL）", f"{e.code} {detail}")

    # ---- 浏览器：关于弹窗 + 检查更新 ----
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 打开关于弹窗
            page.click("button:has-text('关于')")
            page.wait_for_selector("text=关于 DataSail 数帆", timeout=10000)
            check("关于弹窗打开", True)
            modal = page.locator(".ds-modal-in")
            check("弹窗展示产品名行", modal.locator("text=产品名").count() == 1)
            check("弹窗展示当前版本行", modal.locator("text=当前版本").count() == 1)
            check("弹窗版本值为 1.3.1（后端 /api/meta）", modal.locator("text=1.3.1").count() >= 1)
            check("弹窗展示前端构建版本行", modal.locator("text=前端构建版本").count() == 1)
            check("弹窗展示后端地址行", modal.locator("text=后端地址").count() == 1)

            # 检查更新：未配置更新源 → Toast 明确提示
            page.click("button:has-text('检查更新')")
            page.wait_for_selector(".ds-toast-in", timeout=10000)
            page.wait_for_timeout(200)
            check("检查更新 Toast 提示「未配置更新源」", page.locator(".ds-toast-in", has_text="未配置更新源").count() > 0)

            # 关闭弹窗
            page.click("button:has-text('关闭')")
            page.wait_for_timeout(200)
            check("弹窗可关闭", page.locator("text=关于 DataSail 数帆").count() == 0)

            # 排除：favicon 缺失；以及本测试故意触发的「检查更新 501」（浏览器网络层会记一条资源错误日志，属预期行为）
            real_errors = [e for e in console_errors if "favicon" not in e.lower() and "status of 501" not in e]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    except Exception as exc:
        check(f"浏览器流程未崩溃（异常：{exc}）", False)
        raise

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
