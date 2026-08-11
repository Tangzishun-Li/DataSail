#!/usr/bin/env python3
"""F1 用户管理页「用户名/昵称搜索」E2E 冒烟

覆盖（对照验收清单）：
1) UI：搜索框存在（aria-label=搜索用户名 / 昵称），placeholder 正确；
2) UI：搜「ali」命中 f1-alice 用户行，且 f1-bob 行隐藏；
3) UI：按昵称搜索（DB 直连设昵称「同事小丽」）→ 搜「小丽」命中 alice 行、bob 行隐藏；
4) UI：搜不存在词 → 显示空态「没有匹配的用户」；
5) UI：Esc 清空 → 恢复全量（bob 行重新出现）；
6) 全程 0 JS error；结束清理测试用户（用户管理无删除 API，直连隔离库删行）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runF1_users_search.py [base_url] [api_url] [meta_db]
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_f1_search.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "f1-users-search")
PREFIX = "f1-"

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


def set_nickname(db_path: str, username: str, nickname: str):
    """直连隔离库给用户设昵称（用户管理无 nickname 写入 API，昵称仅 /api/me 可改）。"""
    if os.path.exists(db_path):
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE users SET nickname=? WHERE username=?", (nickname, username))
        conn.commit()
        conn.close()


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
    alice = f"{PREFIX}alice{stamp}"
    bob = f"{PREFIX}bob{stamp}"
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(META_DB)
    os.makedirs(SHOTS, exist_ok=True)
    try:
        # ---------- API 层造数 ----------
        api("/api/users", "POST", {"username": alice, "password": "pass123456", "is_admin": False}, token=token)
        api("/api/users", "POST", {"username": bob, "password": "pass123456", "is_admin": False}, token=token)
        # 给 alice 直连设昵称，用于昵称匹配断言（与 username 无关的关键词）
        set_nickname(META_DB, alice, "同事小丽")
        users = api("/api/users", token=token)
        names = [u["username"] for u in users]
        check("API：两个测试用户已就位", alice in names and bob in names, f"{len(names)} users")

        # ---------- UI 层 ----------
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

            # 1) 搜索框存在且带无障碍 label
            search = page.locator("input[aria-label='搜索用户名 / 昵称']")
            check("UI：搜索框存在（aria-label）", search.count() == 1)
            check("UI：placeholder 正确", search.first.get_attribute("placeholder") == "搜索用户名 / 昵称")
            total_rows = page.locator("table.tbl tbody tr").count()
            check("UI：初始展示全量用户", total_rows >= 3, str(total_rows))

            # 2) 搜「ali」→ 命中 alice、隐藏 bob
            search.fill("ali")
            page.wait_for_timeout(300)
            check("UI：搜 ali 命中 alice 行", user_row(page, alice).count() == 1)
            check("UI：搜 ali 隐藏 bob 行", user_row(page, bob).count() == 0)
            page.screenshot(path=f"{SHOTS}/1_search_ali.png")

            # 3) 按昵称搜「小丽」→ 命中 alice（昵称匹配）、bob 隐藏
            search.fill("小丽")
            page.wait_for_timeout(300)
            check("UI：按昵称搜「小丽」命中 alice 行", user_row(page, alice).count() == 1)
            check("UI：按昵称搜「小丽」隐藏 bob 行", user_row(page, bob).count() == 0)
            page.screenshot(path=f"{SHOTS}/2_search_nickname.png")

            # 4) 搜不存在词 → 空态「没有匹配的用户」+ 清空按钮
            search.fill("zzz_no_such_user")
            page.wait_for_timeout(300)
            empty = page.locator("text=没有匹配的用户")
            check("UI：搜不存在词显示空态", empty.count() == 1)
            check("UI：空态下无用户行", page.locator("table.tbl tbody tr td[colspan]").count() == 1)
            page.screenshot(path=f"{SHOTS}/3_search_empty.png")

            # 5) Esc 清空 → 恢复全量
            search.press("Escape")
            page.wait_for_timeout(300)
            check("UI：Esc 后输入框清空", search.input_value() == "")
            check("UI：Esc 后恢复全量（bob 行重现）", user_row(page, bob).count() == 1)
            check("UI：Esc 后行数恢复初始值", page.locator("table.tbl tbody tr").count() == total_rows, str(total_rows))

            # 5b) 清空按钮同样生效（fill 后点 ×）
            search.fill("ali")
            page.wait_for_timeout(200)
            page.click("button[aria-label='清空搜索']")
            page.wait_for_timeout(300)
            check("UI：清空按钮后输入框清空", search.input_value() == "")
            check("UI：清空按钮后 bob 行重现", user_row(page, bob).count() == 1)
            page.screenshot(path=f"{SHOTS}/4_cleared.png")

            check("0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  "; ".join((js_errors + page_errors)[:3]))
            browser.close()
    finally:
        cleanup(META_DB)

    print(f"\n===== F1 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
