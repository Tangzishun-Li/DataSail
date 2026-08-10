#!/usr/bin/env python3
"""Run O4 E2E 冒烟：默认口令强制改密全流程（隔离新库）。

覆盖：
1) API 直测：首启新库 admin/admin123 登录响应 must_change_password=true；
2) 浏览器：admin/admin123 登录 → 断言跳转 #/settings?tab=security
   且设置页出现醒目横幅（data-testid=banner-must-change-password）；
3) 安全 tab 改密 → toast 成功 → 横幅即时消失 → localStorage 标志清除；
4) 登出 → 新密码登录 → 跳转 #/dashboard（不再强制改密）→ 横幅不存在；
5) API 复测：新密码登录响应 must_change_password=false；
6) 全程 0 JS error。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runO4.py [base_url] [api_url]
前置: 隔离新库后端(8017) + vite dev(5181) 已启动。
"""
import json
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5181"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8017"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=90) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def main():
    new_pwd = "O4newpass2026"
    js_errors: list[str] = []

    # ---------- API 直测：首启新库默认管理员强制改密 ----------
    # first-run 仅在用户表为空时为 true；启动时 init_db 已创建默认管理员，
    # 故运行期恒为 false（登录页提示逻辑为存量能力，本卡只保留不新增断言）
    st, body = api("/api/auth/first-run")
    first_run = body.get("first_run") if st == 200 else None
    print(f"  INFO first-run={first_run}（运行期 init_db 已建 admin，false 属预期）")

    st, body = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    check("API 登录 200", st == 200, str(st))
    token = body.get("access_token", "")
    check("API 登录响应 must_change_password=true", body.get("must_change_password") is True, str(body.get("must_change_password")))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page_errors: list[str] = []
        page.on(
            "console",
            lambda m: js_errors.append(m.text)
            if m.type == "error" and "Failed to load resource" not in m.text
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ---------- 登录页：默认账号登录（firstRun 提示仅用户表为空时渲染，运行期不出现） ----------
        page.goto(BASE + "/#/login")
        if first_run:
            page.wait_for_selector("text=默认账号", timeout=30000)
            check("登录页 firstRun 默认账号提示存在", True)
        else:
            print("  INFO 跳过 firstRun 提示断言（运行期 first_run=false，提示不渲染）")
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")

        # 成功过渡 450ms + 跳转：等待落在设置页安全 tab
        page.wait_for_url("**/#/settings?tab=security", timeout=30000)
        check("登录后跳转 /settings?tab=security", True, page.url)

        page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=20000)
        check("设置页强制改密横幅可见", True)
        check("安全 tab 处于激活（改密表单可见）", page.is_visible("input[placeholder='请输入当前密码']"))

        flag = page.evaluate("() => localStorage.getItem('datasail_must_change_password')")
        check("localStorage 强制改密标志已写入", flag == "1", str(flag))

        # ---------- 改密：横幅消失 + 标志清除 ----------
        page.fill("input[placeholder='请输入当前密码']", "admin123")
        page.fill("input[placeholder='设置新密码']", new_pwd)
        page.fill("input[placeholder='再次输入新密码']", new_pwd)
        page.click("button:has-text('修改密码')")
        page.wait_for_selector("text=密码已修改", timeout=45000)
        check("改密成功 toast", True)
        page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
        check("改密后横幅即时消失", True)
        flag2 = page.evaluate("() => localStorage.getItem('datasail_must_change_password')")
        check("localStorage 强制改密标志已清除", flag2 is None, str(flag2))

        # ---------- 登出 → 新密码登录：不再强制 ----------
        page.click("button:has-text('退出登录')")
        page.wait_for_selector("input[type=password]", timeout=45000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", new_pwd)
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=30000)
        check("新密码登录跳转 /dashboard（不再强制改密）", True, page.url)
        page.goto(BASE + "/#/settings")
        page.wait_for_timeout(600)
        check("设置页横幅不再出现", page.locator("[data-testid=banner-must-change-password]").count() == 0)

        # 旧密码失效（API）
        st2, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        check("旧密码登录被拒 401", st2 == 401, str(st2))
        st3, body3 = api("/api/auth/login", "POST", {"username": "admin", "password": new_pwd})
        check("新密码登录响应 must_change_password=false", st3 == 200 and body3.get("must_change_password") is False, str(body3.get("must_change_password")))

        browser.close()

    check("全程 0 JS error", not js_errors and not page_errors, "; ".join((js_errors + page_errors)[:3]))

    print(f"\nRun O4 冒烟: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
