#!/usr/bin/env python3
"""Run 15 E2E 冒烟：A4 登录页安全加固（不再预填 admin/admin123）

覆盖：登录页输入框留空（不预填凭据）→ 正常状态（已有管理员）不展示明文默认账号提示 →
首启状态（系统零用户）展示默认账号提示 → 登录流程仍可用 → 全程 0 JS 错误。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run15.py [base_url] [api_url] [meta_db]
  meta_db 可选：后端元数据库路径（SQLite）。传入后脚本会：
    1) 先验证「已有用户 → 无提示」；
    2) 直接清空 users 表模拟首启 → 验证提示出现（仅当用户数 <= 3，防误删真实库）。
"""
import json
import sqlite3
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
META_DB = sys.argv[3] if len(sys.argv) > 3 else None

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


HINT_TEXT = "默认账号 admin / admin123"


def main():
    # ============ 0. 后端首启接口（API 层） ============
    fr = api("/api/auth/first-run")
    check("first-run 接口存在且可匿名访问", fr.get("first_run") is False, json.dumps(fr))
    check("first-run 返回结构正确", set(fr.keys()) == {"first_run"})

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 1. 登录页：不预填 + 正常状态无明文提示 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.wait_for_timeout(600)  # 等 first-run 请求返回

        user_input = page.locator("input:not([type=password])")
        pwd_input = page.locator("input[type=password]")
        check("用户名输入框为空（不再预填 admin）", user_input.input_value() == "", repr(user_input.input_value()))
        check("密码输入框为空（不再预填 admin123）", pwd_input.input_value() == "", repr(pwd_input.input_value()))
        check("已有用户时登录页不显示默认账号提示",
              page.locator(f"text={HINT_TEXT}").count() == 0)

        # ============ 2. 登录流程仍可用 ============
        user_input.fill("admin")
        pwd_input.fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin/admin123 登录成功并进入流程列表", "/#/flows" in page.url)

        # 正常路径（登录页 + 登录后流程列表）必须是 0 JS 错误
        real_errors = [e for e in js_errors if "favicon" not in e.lower()]
        check("正常路径无 JS 错误", len(real_errors) == 0 and len(page_errors) == 0,
              "; ".join((real_errors + page_errors)[:3]))

        # ============ 3. 首启模拟：零用户 → 提示默认账号 ============
        if META_DB:
            # 从这开始允许「已删用户的旧 token → 401 资源加载失败」这类预期噪声，
            # 但真实 JS 异常（pageerror）和其余 console error 仍然必须是 0
            js_errors.clear()
            page_errors.clear()

            # 备份用户行（测试后原样还原，避免 E2E 留下破坏性副作用）
            conn = sqlite3.connect(META_DB)
            user_rows = conn.execute("SELECT * FROM users").fetchall()
            n = len(user_rows)
            if n > 3:
                print(f"  SKIP 首启模拟：users 表有 {n} 行，拒绝清空（防误删真实库）")
            else:
                conn.execute("DELETE FROM users")
                conn.commit()
            conn.close()

            fr2 = api("/api/auth/first-run")
            check("清空用户后 first-run 返回 true", fr2.get("first_run") is True, json.dumps(fr2))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.wait_for_timeout(600)
            check("首启时登录页展示默认账号提示", page.locator(f"text={HINT_TEXT}").count() > 0)
            check("首启时输入框依然为空",
                  page.locator("input:not([type=password])").input_value() == ""
                  and page.locator("input[type=password]").input_value() == "")

            # 还原用户行 → first-run 恢复 false（登录页提示随之消失）
            if user_rows:
                conn = sqlite3.connect(META_DB)
                for r in user_rows:
                    conn.execute(
                        "INSERT INTO users VALUES (" + ",".join("?" * len(r)) + ")", r)
                conn.commit()
                conn.close()
            fr3 = api("/api/auth/first-run")
            check("还原用户后 first-run 恢复 false", fr3.get("first_run") is False, json.dumps(fr3))

            # 强制整页重新加载（仅改 hash 是 same-document 导航，不会重跑组件 effect）
            page.reload()
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.wait_for_timeout(600)
            check("还原后登录页提示消失", page.locator(f"text={HINT_TEXT}").count() == 0)

            # 首启提示阶段：无真实 JS 异常；console error 仅允许已删用户的预期 401
            unexpected = [e for e in js_errors
                          if "favicon" not in e.lower() and "401" not in e and "Unauthorized" not in e]
            check("首启阶段无异常 JS 错误（预期 401 除外）",
                  len(unexpected) == 0 and len(page_errors) == 0,
                  "; ".join((unexpected + page_errors)[:3]))

        # ============ 4. 全程无 JS 错误（真实 JS 异常必须为 0） ============
        check("全程无 JS 异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
