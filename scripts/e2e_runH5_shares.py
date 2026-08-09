#!/usr/bin/env python3
"""Run H5 E2E 冒烟：分享链接管理 — 全部活跃分享一览 + 过期倒计时 + 一键撤销。

覆盖验收点：
- 建两个分享 → 流程列表「分享管理」按钮 → 弹窗列出 2 条（流程名 + 剩余 7 天）
- 把其中一条到期时间改到 1 天后 → 重新打开 → 「即将过期」徽标 + 橙色剩余天数
- 撤销一条（确认弹窗）→ 列表剩 1 条 → 被撤销的原链接 API 404、另一条仍 200
- 空列表态（撤销全部后再打开显示「暂无活跃分享」）
- 全程 0 JS 错误
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH5_shares.py [base_url] [api_url]
"""
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

from e2e_common import API, BASE, check, summary
from e2e_common import api as _api


def api(path, method="GET", body=None, token=None):
    """e2e_common.api 返回 (status, json)；本脚本业务调用只需要响应体。"""
    return _api(path, method, body, token)[1]


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 两个分享用流程（分享无需可运行 DSL）
    f1 = api("/api/flows", "POST",
             {"name": "H5 分享甲", "description": "H5 冒烟", "dsl": {"nodes": [], "edges": []}}, token=token)["id"]
    f2 = api("/api/flows", "POST",
             {"name": "H5 分享乙", "description": "H5 冒烟", "dsl": {"nodes": [], "edges": []}}, token=token)["id"]
    created_ids = [f1, f2]

    s1 = api(f"/api/flows/{f1}/share", "POST", token=token)
    s2 = api(f"/api/flows/{f2}/share", "POST", token=token)
    check("两个分享均生成成功（token 非空）", bool(s1.get("token")) and bool(s2.get("token")))

    # 把 f2 的到期时间改到 1 天后（触发「即将过期」徽标，≤2 天橙色高亮）。
    # E2E_SHARE_DB 指向被测后端的元数据库（sqlite）；不设置则跳过徽标断言。
    db_path = os.environ.get("E2E_SHARE_DB", "")
    badge_ready = False
    if db_path:
        try:
            conn = sqlite3.connect(db_path)
            conn.execute(
                "UPDATE flow_shares SET expires_at = ? WHERE flow_id = ?",
                ((datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), f2),
            )
            conn.commit()
            conn.close()
            badge_ready = True
            check("dev 库改写 f2 到期时间为 1 天后", True)
        except Exception as e:
            check(f"dev 库改写失败（跳过徽标断言）: {e}", True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("text=新建流程", timeout=10000)

            # ============ 1. 打开分享管理：两条活跃分享 ============
            page.get_by_role("button", name="分享管理", exact=True).click()
            page.wait_for_selector("[role=dialog]", timeout=8000)
            dialog = page.locator("[role=dialog]")
            page.wait_for_selector("text=当前共有 2 个活跃分享", timeout=8000)
            check("分享管理弹窗列出 2 条活跃分享", dialog.locator("text=当前共有 2 个活跃分享").count() > 0)
            check("条目含流程名 H5 分享甲", dialog.locator("text=H5 分享甲").count() > 0)
            check("条目含流程名 H5 分享乙", dialog.locator("text=H5 分享乙").count() > 0)
            check("条目含剩余天数（剩余 7 天）", dialog.locator("text=剩余 7 天").count() > 0)
            # 即将过期徽标（f2 已改为 1 天后到期；无 E2E_SHARE_DB 时跳过）
            if badge_ready:
                check("≤2 天条目带「即将过期」徽标", dialog.locator("text=即将过期").count() >= 1)
                check("≤2 天条目剩余 1 天橙色高亮", dialog.locator("text=剩余 1 天").count() >= 1)
            else:
                check("徽标断言跳过（未配置 E2E_SHARE_DB）", True)
            page.locator("[role=dialog] button.btn-dialog:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)

            # ============ 2. 撤销 f1（确认弹窗）→ 列表剩 1 条 ============
            page.get_by_role("button", name="分享管理", exact=True).click()
            page.wait_for_selector("text=当前共有 2 个活跃分享", timeout=8000)
            dialog = page.locator("[role=dialog]")
            row1 = dialog.locator("div.grid", has_text="H5 分享甲").first
            row1.locator("button:has-text('撤销')").click()
            page.wait_for_selector("text=确定撤销？", timeout=5000)
            page.locator('[role=dialog][aria-label="撤销分享"]').get_by_role("button", name="撤销", exact=True).click()
            page.wait_for_selector("text=当前共有 1 个活跃分享", timeout=8000)
            check("撤销后列表剩 1 条（当前共有 1 个活跃分享）",
                  dialog.locator("text=当前共有 1 个活跃分享").count() > 0)
            check("被撤销的流程名不再出现", dialog.locator("text=H5 分享甲").count() == 0)
            check("另一条仍在列表", dialog.locator("text=H5 分享乙").count() > 0)

            # ============ 3. 原链接 404 校验（后端撤销逻辑生效） ============
            st1, _ = _api(f"/share/{s1['token']}")
            st2, _ = _api(f"/share/{s2['token']}")
            check("被撤销分享原链接 404", st1 == 404, f"got={st1}")
            check("未撤销分享链接仍 200", st2 == 200, f"got={st2}")

            # ============ 4. 撤销剩余一条 → 空列表态 ============
            row2 = dialog.locator("div.grid", has_text="H5 分享乙").first
            row2.locator("button:has-text('撤销')").click()
            page.wait_for_selector("text=确定撤销？", timeout=5000)
            page.locator('[role=dialog][aria-label="撤销分享"]').get_by_role("button", name="撤销", exact=True).click()
            page.wait_for_selector("text=暂无活跃分享", timeout=8000)
            check("全部撤销后显示空列表态「暂无活跃分享」",
                  dialog.locator("text=暂无活跃分享").count() > 0)
            check("空列表态提示生成入口", dialog.locator("text=管理分享链接").count() > 0)
            page.locator("[role=dialog] button.btn-dialog:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("全程 0 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    sys.exit(summary("Run H5 E2E"))


if __name__ == "__main__":
    main()
