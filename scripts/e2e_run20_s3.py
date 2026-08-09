#!/usr/bin/env python3
"""Run 20 E2E 冒烟：S3 API Key 到期预警（≤7 天行标黄 + 已过期标红置灰 + 顶部预警条 + 排序）

覆盖：
1) API 造 3 个 Key：3 天后过期 / 已过期 1 天 / 永久；
2) 即将到期行 row-warn + 「N 天后过期」橙色徽标；已过期行 row-expired + 「已过期」红色徽标 + 置灰(opacity<1)；
   永久行无任何预警样式；
3) 顶部预警条「有 1 个 Key 即将到期、1 个已过期」；点 ✕ 关闭后消失，刷新后仍不出现（sessionStorage 记忆）；
4) 列表按 expires_at 升序：已过期 → 即将到期 → 永久（无过期时间排最后）；
5) 删掉临期/过期 Key 后，全新会话（新 context）页面零预警条；
6) 全程 0 JS 错误；结束清理（删除 3 个测试 Key）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_s3.py [base_url] [api_url]
前置: 后端 + 前端已启动（vite dev --host 127.0.0.1）。
"""
import json
import math
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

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
        return e.code, json.loads(e.read() or b"null")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def login(page):
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.locator("input:not([type=password])").fill("admin")
    page.locator("input[type=password]").fill("admin123")
    page.click("button[type=submit], button:has-text('登录')")
    page.wait_for_url("**/#/flows", timeout=10000)
    page.wait_for_selector("text=新建流程", timeout=10000)


def main():
    _, login_resp = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login_resp["access_token"]

    stamp = str(int(time.time()))
    now = datetime.now(timezone.utc)
    names = {
        "soon": f"S3临期-{stamp}",
        "expired": f"S3过期-{stamp}",
        "perm": f"S3永久-{stamp}",
    }
    _, soon = api("/api/apikeys", "POST", {"name": names["soon"], "expires_at": iso(now + timedelta(days=3))}, token)
    _, expd = api("/api/apikeys", "POST", {"name": names["expired"], "expires_at": iso(now - timedelta(days=1))}, token)
    _, perm = api("/api/apikeys", "POST", {"name": names["perm"]}, token)
    ids = [soon["id"], expd["id"], perm["id"]]
    check("API 造数：3 个测试 Key", all(ids), str(ids))

    # 造数后立即断言：预期「3 天后过期」（ceil 保证写库后仍是 3）
    exp_days = math.ceil(((now + timedelta(days=3)) - datetime.now(timezone.utc)).total_seconds() / 86400)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            login(page)
            check("admin 登录成功", "/#/flows" in page.url)

            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("table.tbl tbody tr", timeout=10000)
            page.wait_for_timeout(300)

            # ============ 1. 顶部预警条 ============
            banner_text = "有 1 个 Key 即将到期、1 个已过期"
            check("预警条文案「有 1 个 Key 即将到期、1 个已过期」", page.locator(f"text={banner_text}").count() > 0)

            # ============ 2. 行样式与徽标 ============
            soon_row = page.locator(f"tbody tr.row-warn:has-text('{names['soon']}')")
            check("临期行标黄（row-warn）", soon_row.count() == 1)
            check(f"临期行橙色徽标「{exp_days} 天后过期」", soon_row.locator(f"text={exp_days} 天后过期").count() == 1)

            expd_row = page.locator(f"tbody tr.row-expired:has-text('{names['expired']}')")
            check("过期行标红（row-expired）", expd_row.count() == 1)
            check("过期行红色徽标「已过期」", expd_row.locator("text=已过期").count() == 1)
            op = expd_row.locator("td").first.evaluate("el => getComputedStyle(el).opacity")
            check("过期行置灰（opacity < 1）", float(op) < 1.0, op)

            perm_row = page.locator(f"tbody tr:has-text('{names['perm']}')")
            perm_cls = perm_row.evaluate("el => el.className")
            check("永久行无预警样式", "row-warn" not in perm_cls and "row-expired" not in perm_cls, perm_cls)

            # ============ 3. 排序：已过期 → 即将到期 → 永久 ============
            def row_index(name: str) -> int:
                return page.locator(f"tbody tr:has-text('{name}')").evaluate(
                    "el => Array.prototype.indexOf.call(el.parentElement.children, el)"
                )

            i_exp, i_soon, i_perm = row_index(names["expired"]), row_index(names["soon"]), row_index(names["perm"])
            check("排序：已过期 → 即将到期 → 永久", i_exp < i_soon < i_perm, f"{i_exp}<{i_soon}<{i_perm}")

            # ============ 4. 关闭预警条：消失 + 刷新仍不出现（sessionStorage） ============
            page.click("button[title='关闭（本次会话不再提示）']")
            page.wait_for_timeout(200)
            check("点 ✕ 后预警条消失", page.locator(f"text={banner_text}").count() == 0)
            page.reload()
            page.wait_for_selector("table.tbl tbody tr", timeout=10000)
            page.wait_for_timeout(300)
            check("刷新后仍不显示（sessionStorage 记忆）", page.locator(f"text={banner_text}").count() == 0)

            # ============ 5. 全正常：新会话零预警条 ============
            for k in ids[:2]:
                api(f"/api/apikeys/{k}", "DELETE", token=token)
            ctx2 = browser.new_context(viewport={"width": 1440, "height": 900})
            page2 = ctx2.new_page()
            page2.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page2.on("pageerror", lambda e: page_errors.append(str(e)))
            login(page2)
            page2.goto(BASE + "/#/apikeys")
            page2.wait_for_selector("table.tbl tbody tr", timeout=10000)
            page2.wait_for_timeout(300)
            check(
                "全正常（仅永久 Key）：零预警条",
                page2.locator("text=即将到期").count() == 0 and page2.locator("text=已过期").count() == 0,
            )

            check("全程 0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, "; ".join((js_errors + page_errors)[:3]))
            ctx2.close()
            ctx.close()
            browser.close()
    finally:
        for k in ids:
            api(f"/api/apikeys/{k}", "DELETE", token=token)

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
