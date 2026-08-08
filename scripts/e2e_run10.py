#!/usr/bin/env python3
# Run 10 E2E 冒烟：多用户权限（用户管理页 + 登录态提示 + 归属隔离）
# 前置：后端 :8000 + 前端 :5173 已运行（含最新代码）
# 用法：/Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run10.py
import json
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
API = "http://127.0.0.1:8000"
SHOTS = "/Users/litz/codespace/DataSail/docs/screenshots"

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("  ok: " if cond else "  FAIL: ") + name + (f"  {extra}" if extra else ""))

def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")

USERNAME = "e2e-run10"

def cleanup_user():
    """重置上次 e2e 残留用户：重新启用 + 重置密码，保证可复用。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    _, users = api("/api/users", token=token)
    for u in users:
        if u["username"] == USERNAME:
            api(f"/api/users/{u['id']}", "PATCH", {"is_active": True, "password": "e2e123456"}, token=token)

def main():
    cleanup_user()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})

        # 1. 管理员登录 → 顶栏登录态 + 用户管理入口
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        check("管理员登录成功进入流程页", page.url.endswith("#/flows"))
        chip = page.locator("header").inner_text()
        check("顶栏显示登录态（admin + 管理员）", "admin" in chip and "管理员" in chip, chip.replace("\n", " ")[:80])
        check("顶栏出现「用户管理」入口（管理员）", page.locator('header >> text=用户管理').count() == 1)

        # 2. 用户管理页：创建用户（已存在则复用上轮残留）
        page.click('header >> text=用户管理')
        page.wait_for_url("**/#/users", timeout=10000)
        page.wait_for_timeout(600)
        page.fill('input[placeholder="用户名（必填）"]', USERNAME)
        page.fill('input[placeholder="初始密码（至少 6 位）"]', "e2e123456")
        page.click('button:has-text("创建用户")')
        page.wait_for_timeout(800)
        body = page.locator("tbody").inner_text()
        check("新用户出现在用户列表", USERNAME in body)
        check("新用户角色为「普通用户」", "普通用户" in body)
        page.screenshot(path=f"{SHOTS}/run10-users.png")

        # 3. 退出 → 用新用户登录 → 登录态 + 无管理入口 + 资源隔离
        page.click('header >> text=退出登录')
        page.wait_for_url("**/#/login", timeout=10000)
        # 注意：wait_for_url 只保证 URL 变化，React 可能还没切页（UsersPage 也有同名输入框），
        # 必须等登录页独有的「默认账号」提示出现再填表
        page.wait_for_selector("text=默认账号", timeout=10000)
        page.fill("input:not([type=password])", USERNAME)
        page.fill("input[type=password]", "e2e123456")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_timeout(1500)
        chip2 = page.locator("header").inner_text()
        check("普通用户登录态显示（用户名 + 普通用户）", USERNAME in chip2 and "普通用户" in chip2, chip2.replace("\n", " ")[:80])
        check("普通用户无「用户管理」入口", page.locator('header >> text=用户管理').count() == 0)
        page.wait_for_timeout(600)
        flows_body = page.locator("body").inner_text()
        check("普通用户流程页为空（看不见管理员资源）", "还没有流程" in flows_body or "暂无流程" in flows_body)

        browser.close()

    ok = sum(1 for _, c in results if c)
    print(f"\nE2E run10: {ok}/{len(results)} passed")
    if ok != len(results):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
