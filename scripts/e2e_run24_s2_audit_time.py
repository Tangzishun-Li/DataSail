#!/usr/bin/env python3
"""Run 24 E2E 冒烟：S2 审计日志时间范围筛选（t_fb2a1596）

覆盖：
1) 审计页无筛选 → 三条种子记录（S2SMOKE-A/B/C，时间戳 now-6d/-4d/-2d）与登录审计同在列表；
2) start_at=今天-5d → A（now-6d）被排除，B/C 保留；
3) 区间 今天-5d ~ 今天-3d → 仅 B 保留（含边界语义：日期串 start 00:00:00 / end 23:59:59）；
4) 重置 → 全部恢复可见；
5) 非法日期（路由改写 start_at=not-a-date）→ 错误横幅显示后端 422 detail「无效的时间参数」；
6) 全程 0 JS error / 0 console error。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24_s2_audit_time.py [base_url] [api_url]
依赖: 后端已用隔离库启动（DATASAIL_DATABASE_URL=sqlite:////tmp/t_fb2a1596_smoke.db），vite dev 已起。
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
META_DB = "/tmp/t_fb2a1596_smoke.db"

passed: list[str] = []
failed: list[str] = []
js_errors: list[str] = []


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
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def seed_audit_rows():
    """直插三条审计行（naive UTC 口径与库一致），时间 now-6d / -4d / -2d。"""
    now = datetime.now()
    stamps = [("S2SMOKE-A", now - timedelta(days=6)), ("S2SMOKE-B", now - timedelta(days=4)),
              ("S2SMOKE-C", now - timedelta(days=2))]
    con = sqlite3.connect(META_DB)
    try:
        # 先清掉上次冒烟残留的同名种子
        con.execute("DELETE FROM audit_logs WHERE detail LIKE '%S2SMOKE-%'")
        for marker, ts in stamps:
            con.execute(
                "INSERT INTO audit_logs (user_id, action, resource_type, resource_id, detail, ip, created_at) "
                "VALUES (?, 'login', 'auth', NULL, ?, '127.0.0.1', ?)",
                (1, json.dumps({"username": "admin", "seed": marker}), ts.strftime("%Y-%m-%d %H:%M:%S")),
            )
        con.commit()
    finally:
        con.close()


def date_str(days_ago: int) -> str:
    return (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def main():
    seed_audit_rows()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    # 直连 API 预检：非法日期 422 带 detail
    st, body = api("/api/admin/audit-logs?start_at=not-a-date", token=token)
    detail = body.get("detail", "") if isinstance(body, dict) else ""
    check("API 非法日期 422 带 detail", st == 422 and "无效的时间参数" in str(detail), str(st))
    st, body = api("/api/admin/audit-logs?start_at=" + date_str(5), token=token)
    markers = [it["detail"].get("seed") for it in body.get("items", [])]
    check("API start 过滤：A 排除 B/C 保留",
          "S2SMOKE-A" not in markers and "S2SMOKE-B" in markers and "S2SMOKE-C" in markers, str(markers))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.on("pageerror", lambda e: js_errors.append(f"pageerror: {e}"))
        def on_console(m):
            text = m.text
            # 资源加载失败（含本脚本故意触发的 422）是浏览器网络噪音，不算应用 JS error
            if text.startswith("Failed to load resource"):
                return
            if m.type == "error":
                js_errors.append(f"console: {text}")
        page.on("console", on_console)

        # 登录
        page.goto(BASE + "/#/login")
        page.fill('input[autocomplete="username"]', "admin")
        page.fill('input[autocomplete="current-password"]', "admin123")
        page.press('input[autocomplete="current-password"]', "Enter")
        page.wait_for_selector("text=审计日志", timeout=15000)
        page.click("text=审计日志")
        page.wait_for_selector("text=记录关键操作", timeout=15000)
        page.wait_for_timeout(800)  # 等列表加载

        def visible_markers():
            rows = page.locator("table.tbl tbody tr")
            texts = [rows.nth(i).inner_text() for i in range(rows.count())]
            return [m for m in ("S2SMOKE-A", "S2SMOKE-B", "S2SMOKE-C") if any(m in t for t in texts)]

        # 1) 无筛选：A/B/C 全在
        vm = visible_markers()
        check("无筛选 A/B/C 全可见", vm == ["S2SMOKE-A", "S2SMOKE-B", "S2SMOKE-C"], str(vm))

        # 2) 仅开始日期：A 排除
        page.fill('input[aria-label="开始日期"]', date_str(5))
        page.click('button:has-text("查询")')
        page.wait_for_timeout(800)
        vm = visible_markers()
        check("开始日期过滤：A 排除 B/C 保留", vm == ["S2SMOKE-B", "S2SMOKE-C"], str(vm))

        # 3) 区间：仅 B
        page.fill('input[aria-label="结束日期"]', date_str(3))
        page.click('button:has-text("查询")')
        page.wait_for_timeout(800)
        vm = visible_markers()
        check("区间过滤：仅 B 保留", vm == ["S2SMOKE-B"], str(vm))

        # 4) 重置：全恢复
        page.click('button:has-text("重置")')
        page.wait_for_timeout(800)
        vm = visible_markers()
        check("重置后 A/B/C 全可见", vm == ["S2SMOKE-A", "S2SMOKE-B", "S2SMOKE-C"], str(vm))

        # 5) 非法日期 → 友好 422 提示（前端 type=date 拦不住手工构造，路由改写模拟）
        def rewrite_invalid(route):
            url = route.request.url.replace("start_at=", "start_at=not-a-date&")
            route.continue_(url=url)

        page.route("**/api/admin/audit-logs*", rewrite_invalid)
        page.fill('input[aria-label="开始日期"]', date_str(5))
        page.click('button:has-text("查询")')
        page.wait_for_timeout(800)
        banner = page.locator("text=无效的时间参数").count()
        check("非法日期 → 错误横幅显示 422 detail", banner > 0)
        page.unroute("**/api/admin/audit-logs*")
        page.click('button:has-text("重置")')
        page.wait_for_timeout(500)

        browser.close()

    check("0 JS error / 0 console error", not js_errors, "; ".join(js_errors[:3]))
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
