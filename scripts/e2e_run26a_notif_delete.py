#!/usr/bin/env python3
"""Run26-A 通知单条删除冒烟：登录 → 伪造 2 条未读 → hover × 删 1 条 → 剩 1 条且未读数=1 → 删光 → 既有空态 → 0 JS 错误

覆盖（验收标准）：
1) 每条通知 hover 显示删除 ×（右侧，aria-label「删除通知」，data-testid=notification-delete）；
2) 点击 × 先弹二次确认（ConfirmDialog danger「删除通知」）→ 确认后 DELETE 成功，toast「通知已删除」；
3) 删除后本地移除该条：2 条未读删 1 条 → 列表剩 1 条、未读徽标 2→1、未读红点仍在；
4) 单条删除到空 → 显示既有空态「暂无通知」，未读徽标消失（count=0 不渲染）；
5) 全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run26a_notif_delete.py [base_url] [api_url] [meta_db]
前置: 后端 + 前端（vite preview 8050 或 dev 5173）已启动，meta_db 为本次隔离库。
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


def inject(user_id: int, kind: str, title: str):
    """直接向元数据库插入一条未读通知（系统事件由后端 notify 模块写入，此处模拟）。"""
    conn = sqlite3.connect(META_DB)
    conn.execute(
        "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
        " VALUES (?, ?, ?, '', NULL, NULL, NULL, datetime('now'))",
        (user_id, kind, title),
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

        # 伪造 2 条未读通知
        inject(1, "schedule_failed", "定时任务「每日汇总」执行失败")
        inject(1, "key_expiring", "API Key「测试Key」即将过期")
        page.reload()
        page.wait_for_selector('[data-testid="notification-badge"]', timeout=10000)

        badge = page.locator('[data-testid="notification-badge"]')
        check("未读红点显示 2", badge.inner_text() == "2", badge.inner_text())

        # 打开抽屉：2 条通知，每条都有 hover 删除按钮（aria-label 删除通知）
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 2", timeout=5000
        )
        check("抽屉列出 2 条通知", page.locator('[data-testid="notification-item"]').count() == 2)
        del_btns = page.locator('[data-testid="notification-delete"]')
        check("每条通知都有删除按钮（×）", del_btns.count() == 2)
        check("删除按钮 aria-label=删除通知", del_btns.first.get_attribute("aria-label") == "删除通知")

        # hover 第一条 → 删除按钮可见 → 点击 → 二次确认弹窗 → 确认 → toast + 列表剩 1
        first_item = page.locator('[data-testid="notification-item"]').first
        first_item.hover()
        first_delete = del_btns.first
        # opacity 过渡 150ms：等 transition 完成再读（否则读到中间值）
        page.wait_for_function(
            "getComputedStyle(document.querySelector('[data-testid=notification-delete]')).opacity === '1'",
            timeout=3000,
        )
        check("hover 后删除按钮可见（opacity 1）", first_delete.evaluate("el => getComputedStyle(el).opacity") == "1")
        first_delete.click()
        page.wait_for_selector("text=删除通知", timeout=5000)
        check("点击 × 弹出二次确认「删除通知」", True)
        page.click('[role="dialog"] button:has-text("删除")')  # dialog 作用域，避免误点
        page.wait_for_selector("text=通知已删除", timeout=8000)
        check("toast 提示通知已删除", True)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 1", timeout=5000
        )
        check("删除后列表剩 1 条", page.locator('[data-testid="notification-item"]').count() == 1)
        check("未读徽标降为 1", badge.inner_text() == "1", badge.inner_text())
        check("剩余 1 条仍有未读红点", page.locator('[data-testid="notification-unread-dot"]').count() == 1)
        titles = page.locator('[data-testid="notification-item"]').all_inner_texts()
        check("剩余的是未删的那条", any("每日汇总" in t for t in titles), "|".join(titles))

        # 单条删除到空：删掉最后一条 → 既有空态「暂无通知」+ 未读徽标消失
        page.locator('[data-testid="notification-item"]').first.hover()
        page.locator('[data-testid="notification-delete"]').first.click()
        page.wait_for_selector("text=删除通知", timeout=5000)
        page.click('[role="dialog"] button:has-text("删除")')
        page.wait_for_selector("text=暂无通知", timeout=8000)
        check("删到空显示既有空态「暂无通知」", True)
        check("空态描述文案出现", page.locator("text=定时任务失败、API Key 预警、开放端口运行失败都会在这里留痕。").count() == 1)
        check("未读徽标消失（count=0 不渲染）", page.locator('[data-testid="notification-badge"]').count() == 0)

        browser.close()

    check("全程 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:3]))
    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
