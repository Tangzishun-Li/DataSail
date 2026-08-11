#!/usr/bin/env python3
"""Run19-C 路由 404 页冒烟：未知 URL 不再渲染空白 Layout，出现「页面不存在」兜底 UI。

验收覆盖：
1) 登录后访问 #/nonexistent（未知路径）→ Layout 主区出现「404 · 页面不存在」+
   说明文案「地址可能有误，或分享链接已失效」+「返回工作台」按钮，顶栏导航仍可用；
2) 点「返回工作台」→ 跳回 /dashboard，工作台正常渲染；
3) 直接访问 #/dashboard 与 #/flows（现有路由）不受影响，不出现 404 文案；
4) 未登录访问未知路径 → 仍重定向 /login（RequireAuth 行为不变，catch-all 仍受保护）；
5) 全程 0 JS error。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runC1_404.py [base_url] [api_url]
前置: 后端 + 前端(vite, VITE_PROXY_TARGET=后端) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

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
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def new_page(browser, js_errors: list[str], page_errors: list[str]):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.set_default_timeout(90000)
    page.set_default_navigation_timeout(180000)

    def on_console(m):
        if m.type != "error":
            return
        if "Failed to load resource" in m.text:
            return
        js_errors.append(m.text)

    page.on("console", on_console)
    page.on("pageerror", lambda e: page_errors.append(str(e)))

    def goto(url: str):
        for attempt in (1, 2):
            try:
                page.goto(url, timeout=120000, wait_until="domcontentloaded")
                return
            except Exception as e:
                print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
                page.wait_for_timeout(5000)
        raise RuntimeError(f"goto {url} failed twice")

    page.goto_fn = goto  # type: ignore[attr-defined]
    return page


def main():
    js_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ============ 0. 登录 ============
        page = new_page(browser, js_errors, page_errors)
        page.goto_fn(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=90000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=60000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))
        page.wait_for_selector('[data-testid="btn-new-flow"]', timeout=30000)
        check("工作台正常渲染（新建流程按钮可见）", True)

        # ============ 1. 未知路径 #/nonexistent → 404 兜底页 ============
        page.goto_fn(BASE + "/#/nonexistent")
        page.wait_for_selector("text=404 · 页面不存在", timeout=30000)
        check("未知路径出现「404 · 页面不存在」", True)
        body = page.locator("body").inner_text()
        check("说明文案「地址可能有误，或分享链接已失效」",
              "地址可能有误，或分享链接已失效" in body)
        back_btn = page.locator('[data-testid="btn-back-dashboard"]')
        check("「返回工作台」按钮可见", back_btn.is_visible())
        check("顶栏导航仍可用（工作台入口在）",
              page.locator('nav a[href="#/dashboard"], a:has-text("工作台")').count() >= 1
              or "工作台" in page.locator("nav, header").first.inner_text())
        check("URL 保持未知路径（未自动跳走）", page.url.endswith("/#/nonexistent"), page.url)

        # ============ 2. 点「返回工作台」→ /dashboard ============
        back_btn.click()
        page.wait_for_url("**/#/dashboard", timeout=30000)
        page.wait_for_selector('[data-testid="btn-new-flow"]', timeout=30000)
        check("点「返回工作台」回到 /dashboard 且工作台正常", True)

        # ============ 3. 现有路由不受影响 ============
        page.goto_fn(BASE + "/#/dashboard")
        page.wait_for_selector('[data-testid="btn-new-flow"]', timeout=30000)
        check("直接访问 #/dashboard 正常", True)
        page.goto_fn(BASE + "/#/flows")
        page.wait_for_timeout(1200)
        body = page.locator("body").inner_text()
        check("直接访问 #/flows 正常（无 404 文案）",
              "404 · 页面不存在" not in body and page.url.endswith("/#/flows"), page.url)
        # 分享链接场景：share 路由在 catch-all 外层，不受本卡影响（不登录也会先弹登录）
        page.goto_fn(BASE + "/#/share/whatever")
        page.wait_for_timeout(1500)
        body = page.locator("body").inner_text()
        check("分享链接路由未被 404 劫持（未见 404 文案）", "404 · 页面不存在" not in body)

        # ============ 4. 未登录访问未知路径 → 仍重定向 /login ============
        anon = new_page(browser, js_errors, page_errors)
        anon.goto_fn(BASE + "/#/nonexistent")
        anon.wait_for_url("**/#/login", timeout=30000)
        check("未登录访问未知路径重定向 /login（RequireAuth 不变）", True)
        anon.close()

        # ============ 5. 收尾 ============
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} page={page_errors[:2]}")
        browser.close()

    print(f"\n===== C1-404 冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
