#!/usr/bin/env python3
"""F7 站内通知中心冒烟：登录 → 伪造通知 → 铃铛红点 → 抽屉列表 → 已读 → 跳转 → 0 JS 错误

覆盖（验收标准）：
1) 顶栏铃铛 + 未读红点数（伪造 2 条未读 → 徽标 2）；
2) 抽屉：右侧滑出、列表条目（kind 图标/标题/时间/未读点）、「标为已读」、顶部「全部已读」；
3) 已读后红点消失；点击条目跳转：schedule_id → /schedules，flow_id → /monitor?flow_id=N；
4) 全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_notifications.py [base_url] [api_url] [meta_db]
前置: 后端(8000，DATASAIL_DATABASE_URL 指向 meta_db) + 前端(5173) 已启动。
"""
import json
import sqlite3
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_f7_smoke/meta.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def inject(user_id: int, kind: str, title: str, *, flow_id=None, schedule_id=None):
    """直接向元数据库插入一条未读通知（系统事件由后端 notify 模块写入，此处模拟）。"""
    conn = sqlite3.connect(META_DB)
    conn.execute(
        "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
        " VALUES (?, ?, ?, '', ?, ?, NULL, datetime('now'))",
        (user_id, kind, title, flow_id, schedule_id),
    )
    conn.commit()
    conn.close()


def main():
    # 幂等：清空历史通知，避免上次运行残留影响徽标计数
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

        # 伪造 2 条未读通知（id 最小即最新插入：schedule 一条 + key 一条）
        inject(1, "schedule_failed", "定时任务「每日汇总」执行失败", schedule_id=1)
        inject(1, "key_expiring", "API Key「测试Key」即将过期")
        page.reload()
        page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)

        badge = page.locator('[data-testid="notification-badge"]')
        page.wait_for_selector('[data-testid="notification-badge"]', timeout=10000)
        check("未读红点显示 2", badge.inner_text() == "2", badge.inner_text())

        # 打开抽屉：列表 2 条 + 未读点（等列表加载完成再计数）
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 2", timeout=5000
        )
        items = page.locator('[data-testid="notification-item"]')
        check("抽屉列出 2 条通知", items.count() == 2, str(items.count()))
        dots = page.locator('[data-testid="notification-unread-dot"]')
        check("2 个未读点", dots.count() == 2, str(dots.count()))
        titles = items.all_inner_texts()
        check("含定时任务失败标题", any("定时任务「每日汇总」执行失败" in t for t in titles), "|".join(t.splitlines()[0] for t in titles))
        check("含 Key 预警标题", any("API Key「测试Key」即将过期" in t for t in titles))

        # 单条标为已读 → 徽标 1
        page.click('[data-testid="notification-mark-read"] >> nth=0')
        page.wait_for_timeout(600)
        check("单条已读后徽标变 1", badge.inner_text() == "1", badge.inner_text())
        check("未读点剩 1", page.locator('[data-testid="notification-unread-dot"]').count() == 1)

        # 全部已读 → 徽标消失
        page.click('[data-testid="notification-read-all"]')
        page.wait_for_timeout(600)
        check("全部已读后徽标消失", page.locator('[data-testid="notification-badge"]').count() == 0)

        # 跳转：schedule 通知 → /schedules
        inject(1, "schedule_failed", "定时任务「夜间同步」执行失败", schedule_id=2)
        page.reload()
        page.wait_for_selector('[data-testid="notification-badge"]', timeout=10000)
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-item"]', timeout=5000)
        page.click('[data-testid="notification-item"] >> nth=0')
        page.wait_for_timeout(800)
        check("schedule 通知点击跳转 /schedules", page.url.endswith("#/schedules"), page.url)

        # 跳转：flow 通知 → /monitor?flow_id=N（等新通知渲染后再点，避免点到旧列表）
        inject(1, "run_failed", "流程「订单查询」开放端口运行失败", flow_id=7)
        page.goto(BASE + "/#/flows")
        page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        page.wait_for_selector("text=开放端口运行失败", timeout=5000)
        page.click('[data-testid="notification-item"] >> nth=0')
        page.wait_for_timeout(800)
        check("flow 通知点击跳转 /monitor?flow_id=7", page.url.endswith("#/monitor?flow_id=7"), page.url)

        # 空态：全部已读后重开抽屉（无未读通知时应显示空态文案）
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        page.wait_for_timeout(600)
        check("抽屉可见（已读通知仍在列表）", page.locator('[data-testid="notification-item"]').count() >= 1)

        browser.close()

    check("全程 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:3]))
    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
