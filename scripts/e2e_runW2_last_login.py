#!/usr/bin/env python3
"""W2 用户「最后登录时间」E2E 冒烟：登录打点 + 用户列表列展示

覆盖（对照验收清单）：
1) API：admin 登录后 /api/users 中 admin 的 last_login_at 非空；
2) API：新建用户 last_login_at 为 null（从未登录）；
3) API：新用户登录一次后 last_login_at 变为非空；
4) UI：用户管理页表头含「最近登录」列；admin 行该列有值（相对时间，非「从未登录」）；
5) UI：新建用户行「最近登录」显示灰色「从未登录」；
6) 全程 0 JS error；结束清理测试用户（用户管理无删除 API，直连隔离库删行）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runW2_last_login.py [base_url] [api_url] [meta_db]
前置: 后端 + vite 已运行（VITE_PROXY_TARGET 指向后端）；meta_db 为后端所用库（清理用，可缺省）
"""
import json
import os
import sqlite3
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5196"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8022"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_w2_lastlogin.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "w2-last-login")
PREFIX = "w2-"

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


def cleanup(db_path: str):
    """直连隔离库删除测试用户及其审计行（用户管理无删除 API）。"""
    if os.path.exists(db_path):
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM audit_logs WHERE user_id IN (SELECT id FROM users WHERE username LIKE ?)", (PREFIX + "%",))
        conn.execute("DELETE FROM users WHERE username LIKE ?", (PREFIX + "%",))
        conn.commit()
        conn.close()


def user_row(page, name: str):
    return page.locator("table.tbl tbody tr", has_text=name)


def main():
    stamp = str(int(time.time()))
    new_name = f"{PREFIX}smoke{stamp}"
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(META_DB)
    os.makedirs(SHOTS, exist_ok=True)
    try:
        # ---------- API 层 ----------
        users = api("/api/users", token=token)
        admin = next(u for u in users if u["username"] == "admin")
        check("API：admin 登录后 last_login_at 非空", admin["last_login_at"] is not None,
              str(admin["last_login_at"])[:19])

        created = api("/api/users", "POST", {"username": new_name, "password": "pass123456", "is_admin": False}, token=token)
        check("API：新建用户 last_login_at 为 null", created["last_login_at"] is None)
        users = api("/api/users", token=token)
        new_user = next(u for u in users if u["username"] == new_name)
        check("API：列表透出新建用户 null", new_user["last_login_at"] is None)

        # 新用户登录一次 → last_login_at 非空
        api("/api/auth/login", "POST", {"username": new_name, "password": "pass123456"})
        users = api("/api/users", token=token)
        new_user = next(u for u in users if u["username"] == new_name)
        check("API：新用户登录后 last_login_at 非空", new_user["last_login_at"] is not None,
              str(new_user["last_login_at"])[:19])

        # ---------- UI 层 ----------
        # 建一个从未登录的用户供 UI 断言「—」（API 层已登录过 new_name）
        fresh_name = f"{PREFIX}fresh{stamp}"
        api("/api/users", "POST", {"username": fresh_name, "password": "pass123456", "is_admin": False}, token=token)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            c = browser.new_context(viewport={"width": 1600, "height": 950})
            page = c.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/users")
            page.wait_for_url("**/#/users", timeout=10000)
            page.wait_for_selector("text=用户管理", timeout=10000)
            page.wait_for_selector("table.tbl tbody tr", timeout=10000)

            check("UI：表头含「最近登录」列", page.locator("table.tbl thead th", has_text="最近登录").count() == 1)

            # admin 行（第 1 行）：「最近登录」列（第 5 列）有值且非「从未登录」
            admin_row = user_row(page, "admin")
            cell = admin_row.locator("td:nth-child(5)")
            text = cell.inner_text()
            check("UI：admin 行「最近登录」有值", cell.count() == 1 and text not in ("—", "", "-", "从未登录"), text)

            # 从未登录用户（API 已建，未登录过）→ 该行「最近登录」显示灰色「从未登录」
            new_row = user_row(page, fresh_name)
            cell2 = new_row.locator("td:nth-child(5)")
            check("UI：从未登录用户行「最近登录」显示 从未登录", cell2.count() == 1 and cell2.inner_text() == "从未登录",
                  cell2.inner_text() if cell2.count() else "none")
            page.screenshot(path=f"{SHOTS}/1_users_last_login.png")

            # UI 建一个新用户 → 行内也显示「从未登录」
            page.locator("form input").first.fill(f"{PREFIX}ui{stamp}")
            page.locator("form input[type=password]").fill("pass123456")
            page.click("button:has-text('创建用户')")
            page.wait_for_selector(f"text={PREFIX}ui{stamp}", timeout=10000)
            ui_row = user_row(page, f"{PREFIX}ui{stamp}")
            check("UI：页面新建用户行「最近登录」显示 从未登录",
                  ui_row.locator("td:nth-child(5)").inner_text() == "从未登录")
            page.screenshot(path=f"{SHOTS}/2_new_user_dash.png")

            check("0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  "; ".join((js_errors + page_errors)[:3]))
            browser.close()
    finally:
        cleanup(META_DB)

    print(f"\n===== W2 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
