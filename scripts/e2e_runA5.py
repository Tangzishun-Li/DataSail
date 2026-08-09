#!/usr/bin/env python3
"""Run A5 E2E 冒烟：版本历史下拉拆分「查看历史」+「复制调用地址」按钮

覆盖：发布两版（versions>1）→ 版本历史下拉选中版本不再复制（剪贴板哨兵不变、
无「已复制」flash）→ 独立「复制调用地址」按钮复制当前版本 URL + flash 成功提示
→ 页面 0 JS error。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_runA5.py [base_url] [api_url]
"""
import sys
import json
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"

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
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 专用测试流程：发布两次 → v1、v2
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    created = api("/api/flows", "POST",
                  {"name": "E2E A5 版本历史流程", "description": "A5 冒烟", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)   # v1
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)   # v2
    vers = api(f"/api/flows/{FLOW_ID}/versions", token=token)
    check("发布两次产生两个版本", [v["version"] for v in vers] == ["v1", "v2"], str([v["version"] for v in vers]))

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                      permissions=["clipboard-read", "clipboard-write"])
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

            # 打开编辑器（多版本 → 版本历史下拉 + 复制按钮同时出现）
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            check("标题栏显示已发布徽标", page.locator("text=已发布 · v2").count() > 0)
            check("版本历史下拉存在（占位含版本数）", page.locator("text=版本历史 (2)").count() > 0)
            check("「复制调用地址」按钮存在", page.locator("button:has-text('复制调用地址')").count() == 1)

            # ---- 剪贴板哨兵：先写入哨兵值 ----
            page.evaluate("navigator.clipboard.writeText('SENTINEL-A5')")
            page.wait_for_timeout(200)

            # ---- 版本历史下拉：只查看，选中不得复制 ----
            page.click("text=版本历史 (2)")
            page.wait_for_selector("text=/v1 · /", timeout=5000)
            # 下拉列出各版本时间（v1/v2 均出现）
            check("下拉列出 v1（含时间）", page.locator("text=/v1 · /").count() >= 1)
            check("下拉列出 v2（含时间）", page.locator("text=/v2 · /").count() >= 1)
            # 选中 v1 —— 只做查看，不复制
            page.locator("text=/v1 · /").first.click()
            page.wait_for_timeout(400)
            clip = page.evaluate("navigator.clipboard.readText()")
            check("选中版本不复制（剪贴板仍是哨兵）", clip == "SENTINEL-A5", str(clip)[:40])
            check("选中版本无「已复制」flash", page.locator("text=已复制 v1").count() == 0)

            # ---- 复制调用地址按钮：复制当前版本 + flash ----
            page.click("button:has-text('复制调用地址')")
            page.wait_for_timeout(400)
            clip2 = page.evaluate("navigator.clipboard.readText()")
            expect_url = f"{BASE}/api/open/{FLOW_ID}/v2"
            check("复制按钮写入当前版本调用地址", clip2 == expect_url, str(clip2))
            check("复制按钮 flash 成功提示", page.locator(f"text=已复制 v2 调用地址").count() > 0)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        try:
            api(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
