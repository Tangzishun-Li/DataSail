#!/usr/bin/env python3
"""Run 14 E2E 冒烟：UI-A2 API Key 编辑入口（限流/过期/名称，Key 值不变）

覆盖：创建 Key（API）→ 表格渲染 → 点「编辑」表单预填 → 改名/限流/过期 → 保存 →
行内更新且 Key 前缀不变 → API 复核 → 启停开关兼容 → 取消编辑 → 清空过期（永久）→ 0 JS 错误。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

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
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return {"_status": e.code, "_detail": e.read().decode()[:200]}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试 Key：初始 名称/限流/过期
    created = api("/api/apikeys", "POST",
                  {"name": "E2E A2 原始", "rate_limit_per_minute": 60,
                   "expires_at": "2030-01-01T02:00:00Z"}, token=token)
    KEY_ID = created["id"]
    PREFIX = created["key_prefix"]
    check("创建测试 Key", KEY_ID > 0 and PREFIX.startswith("ds_"), PREFIX)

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
            page.wait_for_url("**/#/flows", timeout=10000)

            # 进入 API Key 页
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("text=E2E A2 原始", timeout=10000)
            check("表格渲染 Key 名称", page.locator("text=E2E A2 原始").count() >= 1)
            check("表格渲染限流 60/min", page.locator("text=60/min").count() >= 1)
            check("表格渲染 Key 前缀", page.locator(f"text={PREFIX}").count() >= 1)
            check("操作列有「编辑」按钮", page.locator("button:has-text('编辑')").count() >= 1)

            # 点编辑 → 表单预填
            page.click("button:has-text('编辑')")
            page.wait_for_selector("button:has-text('保存修改')", timeout=5000)
            check("编辑态显示提示条", page.locator("text=正在编辑 Key").count() >= 1)
            name_val = page.locator("input[placeholder*='名称']").input_value()
            rate_val = page.locator("input[type=number]").input_value()
            exp_val = page.locator("input[type=datetime-local]").input_value()
            check("表单预填名称", name_val == "E2E A2 原始", name_val)
            check("表单预填限流", rate_val == "60", rate_val)
            check("表单预填过期时间", exp_val.startswith("2030-01-01"), exp_val)

            # 修改：名称 / 限流 / 过期
            page.fill("input[placeholder*='名称']", "E2E A2 已编辑")
            page.fill("input[type=number]", "120")
            page.fill("input[type=datetime-local]", "2031-06-15T08:30")
            page.click("button:has-text('保存修改')")

            # 表格更新 + Key 前缀不变
            page.wait_for_selector("text=E2E A2 已编辑", timeout=8000)
            check("保存后表格显示新名称", page.locator("text=E2E A2 已编辑").count() >= 1)
            check("保存后表格显示新限流 120/min", page.locator("text=120/min").count() >= 1)
            check("Key 前缀未变", page.locator(f"text={PREFIX}").count() >= 1)
            check("退出编辑态（无提示条/保存按钮）",
                  page.locator("text=正在编辑 Key").count() == 0
                  and page.locator("button:has-text('保存修改')").count() == 0)

            # API 复核
            row = next(k for k in api("/api/apikeys", token=token) if k["id"] == KEY_ID)
            check("API 复核名称/限流", row["name"] == "E2E A2 已编辑" and row["rate_limit_per_minute"] == 120)
            check("API 复核过期时间", (row.get("expires_at") or "").startswith("2031-06-15"), str(row.get("expires_at")))
            check("API 复核 Key 前缀不变", row["key_prefix"] == PREFIX)

            # 启停开关仍可用（旧 ?enabled= 路径）
            page.click("button:has-text('启用')")
            page.wait_for_timeout(600)
            row = next(k for k in api("/api/apikeys", token=token) if k["id"] == KEY_ID)
            check("禁用后 API enabled=false", row["enabled"] is False)
            page.click("button:has-text('禁用')")
            page.wait_for_timeout(600)
            row = next(k for k in api("/api/apikeys", token=token) if k["id"] == KEY_ID)
            check("重新启用后 API enabled=true", row["enabled"] is True)

            # 取消编辑：回到创建态
            page.click("button:has-text('编辑')")
            page.wait_for_selector("button:has-text('保存修改')", timeout=5000)
            page.click("button:has-text('取消')")
            check("取消后回到创建表单", page.locator("button:has-text('创建 Key')").count() >= 1
                  and page.locator("input[placeholder*='名称']").input_value() == "")

            # 清空过期时间 → 永久
            page.click("button:has-text('编辑')")
            page.wait_for_selector("button:has-text('保存修改')", timeout=5000)
            page.fill("input[type=datetime-local]", "")
            page.click("button:has-text('保存修改')")
            page.wait_for_timeout(800)
            row = next(k for k in api("/api/apikeys", token=token) if k["id"] == KEY_ID)
            check("清空过期后 expires_at=null", row["expires_at"] is None, str(row.get("expires_at")))
            check("表格显示「永久」", page.locator("text=永久").count() >= 1)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        try:
            api(f"/api/apikeys/{KEY_ID}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
