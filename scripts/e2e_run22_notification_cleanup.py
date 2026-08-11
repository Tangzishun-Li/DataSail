#!/usr/bin/env python3
"""P2 通知清理冒烟：登录 → 伪造 2 已读+1 未读 → 清空已读（剩未读）→ 伪造老已读 → 清理 30 天前 → 0 JS 错误

覆盖（验收标准）：
1) 抽屉底部「清理」区：清空已读 / 清理 30 天前 两个按钮 + 二次确认弹窗；
2) 清空已读（only_read=true）：删 2 条已读，未读保留，徽标不变；toast「已清理 2 条通知，剩余 1 条」；
3) 清理 30 天前（keep_days=30, only_read=false）：删 40 天前的已读，未读保留；toast「已清理 1 条通知，剩余 1 条」；
4) 全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_notification_cleanup.py [base_url] [api_url] [meta_db]
前置: 后端(8000，DATASAIL_DATABASE_URL 指向 meta_db) + 前端(5173) 已启动。
"""
import sqlite3
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_f7_smoke/meta.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def inject(user_id: int, kind: str, title: str, *, age_days: int = 0, read: bool = False):
    """直接向元数据库插入一条通知（系统事件由后端 notify 模块写入，此处模拟）。"""
    conn = sqlite3.connect(META_DB)
    if read:
        conn.execute(
            "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
            " VALUES (?, ?, ?, '', NULL, NULL, datetime('now'), datetime('now', ?))",
            (user_id, kind, title, f"-{age_days} days"),
        )
    else:
        conn.execute(
            "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
            " VALUES (?, ?, ?, '', NULL, NULL, NULL, datetime('now', ?))",
            (user_id, kind, title, f"-{age_days} days"),
        )
    conn.commit()
    conn.close()


def main():
    # 幂等：清空历史通知，避免上次运行残留影响计数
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

        # 登录
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.locator("input[type=password]").press("Enter")
        page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)
        check("登录后顶栏可见铃铛", True)

        # 伪造 2 已读 + 1 未读
        inject(1, "schedule_failed", "定时任务「每日汇总」执行失败", read=True)
        inject(1, "key_expiring", "API Key「测试Key」即将过期", read=True)
        inject(1, "run_failed", "流程「订单查询」开放端口运行失败")
        page.reload()
        page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)

        badge = page.locator('[data-testid="notification-badge"]')
        page.wait_for_selector('[data-testid="notification-badge"]', timeout=10000)
        check("未读红点显示 1", badge.inner_text() == "1", badge.inner_text())

        # 打开抽屉：3 条（2 已读 + 1 未读），底部有清理区两个按钮
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=5000
        )
        check("抽屉列出 3 条通知", page.locator('[data-testid="notification-item"]').count() == 3)
        check("清理区「清空已读」按钮可见", page.locator('[data-testid="notification-cleanup-read"]').count() == 1)
        check("清理区「清理 30 天前」按钮可见", page.locator('[data-testid="notification-cleanup-old"]').count() == 1)

        # 清空已读：确认弹窗 → 清理 → 剩 1 条未读
        page.click('[data-testid="notification-cleanup-read"]')
        page.wait_for_selector("text=清空已读通知", timeout=5000)
        check("清空已读弹窗出现", True)
        page.click('[role="dialog"] button:has-text("清理")')  # 弹窗确认按钮（dialog 作用域，避免误点抽屉内「清理」文本）
        page.wait_for_selector("text=已清理 2 条通知，剩余 1 条", timeout=8000)
        check("toast 提示已清理 2 条、剩余 1 条", True)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 1", timeout=5000
        )
        check("清理后列表剩 1 条未读", page.locator('[data-testid="notification-item"]').count() == 1)
        check("剩余 1 条为未读（有红点）", page.locator('[data-testid="notification-unread-dot"]').count() == 1)
        check("未读徽标仍为 1", badge.inner_text() == "1", badge.inner_text())

        # 清理 30 天前：伪造 40 天前已读 → 重开抽屉 → 2 条 → 清理 → 剩 1 条未读
        inject(1, "schedule_failed", "定时任务「夜间同步」执行失败（40 天前）", age_days=40, read=True)
        page.reload()
        page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 2", timeout=5000
        )
        check("注入老已读后列表 2 条", page.locator('[data-testid="notification-item"]').count() == 2)

        page.click('[data-testid="notification-cleanup-old"]')
        page.wait_for_selector("text=清理 30 天前的已读通知", timeout=5000)
        check("清理 30 天前弹窗出现", True)
        page.click('[role="dialog"] button:has-text("清理")')  # 弹窗确认按钮
        page.wait_for_selector("text=已清理 1 条通知，剩余 1 条", timeout=8000)
        check("toast 提示已清理 1 条、剩余 1 条", True)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 1", timeout=5000
        )
        check("清理后列表剩 1 条未读", page.locator('[data-testid="notification-item"]').count() == 1)
        titles = page.locator('[data-testid="notification-item"]').all_inner_texts()
        check("剩余为未读的开放端口失败通知", any("订单查询" in t for t in titles), "|".join(titles))
        check("未读徽标仍为 1", badge.inner_text() == "1", badge.inner_text())

        browser.close()

    check("全程 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:3]))
    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
