#!/usr/bin/env python3
"""Run20-E 通知中心游标分页冒烟：60 条通知 → 首屏 50 + 「加载更早」→ 点击追加剩余 10 → 按钮消失「已显示全部」

覆盖（验收标准）：
1) 首屏 50 条 + 未读徽标 60 + 「加载更早」按钮可见；
2) 点击「加载更早」→ 追加剩余 10 条（共 60），按钮消失、显示「已显示全部」；
3) 「全部已读」与分页共存：已读后列表仍 60 条、徽标消失；
4) 重开抽屉 → 分页状态重置回最新 50 条 + 按钮重新可见；
5) API 直连断言：limit=50 首屏 has_more=true；before_id=末条 id → 10 条 has_more=false；
6) 全程 0 JS 错误；结束清理（删除临时通知）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_e1_notif_paging.py [base_url] [api_url] [meta_db]
前置: 后端(独立 meta_db) + 前端(vite dev --host 127.0.0.1) 已启动。
"""
import json
import sqlite3
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_run20e/meta.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def inject_many(count: int):
    """直接向元数据库批量插入通知（系统事件由后端 notify 模块写入，此处模拟）。id 递增 → 新→旧。"""
    conn = sqlite3.connect(META_DB)
    rows = [(1, "run_failed", f"N{i:02d}", "") for i in range(count)]
    conn.executemany(
        "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
        " VALUES (?, ?, ?, ?, NULL, NULL, NULL, datetime('now'))",
        rows,
    )
    conn.commit()
    conn.close()


def api_get(path: str, token: str):
    req = urllib.request.Request(API + path, method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def main():
    # 幂等：清空历史通知
    conn = sqlite3.connect(META_DB)
    conn.execute("DELETE FROM notifications")
    conn.commit()
    conn.close()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

        try:
            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)
            check("admin 登录成功", True)

            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("拿到登录 token", bool(token))

            # ============ 1. 造 60 条通知 → 徽标 60 ============
            inject_many(60)
            page.reload()
            page.wait_for_selector('[data-testid="notification-badge"]', timeout=10000)
            badge = page.locator('[data-testid="notification-badge"]')
            check("未读徽标 60", badge.inner_text() == "60", badge.inner_text())

            # ============ 2. 首屏：50 条 + 「加载更早」按钮 ============
            page.click('[data-testid="notification-bell"]')
            page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 50", timeout=8000
            )
            items = page.locator('[data-testid="notification-item"]')
            check("首屏正好 50 条", items.count() == 50, str(items.count()))
            check("首屏最新一条为 N59", "N59" in items.first.inner_text(), items.first.inner_text()[:40])

            btn = page.locator('[data-testid="notification-load-more"]')
            check("「加载更早」按钮存在", btn.count() == 1)
            check("按钮文案为 加载更早", "加载更早" in btn.inner_text(), btn.inner_text())

            # ============ 3. 点击加载更早 → 追加剩余 10 条，按钮消失 ============
            scroll = page.locator('[data-testid="notification-drawer"] .overflow-y-auto')
            scroll.evaluate("(el) => { el.scrollTop = el.scrollHeight }")
            page.wait_for_timeout(300)
            check("滚动到底后按钮可见", btn.is_visible())
            btn.click()
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 60", timeout=8000
            )
            check("追加后共 60 条", items.count() == 60, str(items.count()))
            check("加载到底按钮消失", page.locator('[data-testid="notification-load-more"]').count() == 0)
            end = page.locator('[data-testid="notification-end"]')
            check("显示「已显示全部」", end.count() == 1 and "已显示全部" in end.inner_text(), end.inner_text())

            # ============ 4. 全部已读与分页共存 ============
            page.click('[data-testid="notification-read-all"]')
            page.wait_for_timeout(600)
            check("全部已读后徽标消失", page.locator('[data-testid="notification-badge"]').count() == 0)
            check("列表仍保留 60 条", items.count() == 60, str(items.count()))

            # ============ 5. 重开抽屉 → 分页状态重置回最新 50 条 ============
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            page.click('[data-testid="notification-bell"]')
            page.wait_for_function(
                "document.querySelectorAll('[data-testid=notification-item]').length === 50", timeout=8000
            )
            check("重开抽屉重置回 50 条", items.count() == 50, str(items.count()))
            check("「加载更早」按钮重新出现", page.locator('[data-testid="notification-load-more"]').count() == 1)

            # ============ 6. API 直连：has_more / before_id 翻页 ============
            st, first = api_get("/api/notifications?limit=50", token)
            check("API 首屏 50 条 + has_more=true", st == 200 and len(first["items"]) == 50 and first["has_more"] is True)
            last_id = first["items"][-1]["id"]
            st, second = api_get(f"/api/notifications?limit=50&before_id={last_id}", token)
            check("before_id 翻页剩余 10 条 + has_more=false",
                  st == 200 and len(second["items"]) == 10 and second["has_more"] is False)
            check("翻页后条目不重复", second["items"][0]["id"] < last_id)
            st, empty = api_get(f"/api/notifications?limit=50&before_id={second['items'][-1]['id']}", token)
            check("before_id 无更早记录 → items 空 + has_more=false",
                  st == 200 and empty["items"] == [] and empty["has_more"] is False)
        finally:
            # 清理：删除冒烟造的临时通知，恢复空态
            conn = sqlite3.connect(META_DB)
            conn.execute("DELETE FROM notifications")
            conn.commit()
            conn.close()
            browser.close()

    check("全程 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:3]))
    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
