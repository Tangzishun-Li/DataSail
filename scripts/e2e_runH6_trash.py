#!/usr/bin/env python3
"""Run H6 E2E 冒烟：流程软删除 + 回收站 —— 删除进回收站 / 恢复原样 / 彻底删除

覆盖：
1) 登录 → 建流程（常量 DSL，无需数据源）→ 发布；
2) 列表卡片「删除…」→ 确认弹窗（文案含「回收站」）→ 确认 → Toast「已移入回收站」、
   卡片消失；接口侧：列表不含、回收站可见（deleted_at 非空）、详情 404；
3) 切「回收站」filter → 卡片可见（已删除徽标）→ 「恢复」→ Toast「已恢复」→ 卡片消失；
   接口侧：列表恢复可见、DSL 与删除前逐字节一致、详情 200；
4) 再次删除 → 回收站 → 「彻底删除」→ 确认弹窗（不可恢复）→ 确认 → Toast「已彻底删除」、
   空状态「回收站是空的」；接口侧：回收站不含、详情 404、restore 404；
5) 全程 0 JS error；结束清理冒烟流程（已彻底删除无残留）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH6_trash.py [base_url] [api_url]
"""
import sys
import time

from playwright.sync_api import sync_playwright

from e2e_common import API, BASE, check, api, summary


def ui_login(page):
    """登录并等待 F8 工作台落点（Run17 回归适配：先等 /dashboard）。"""
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.locator("input:not([type=password])").fill("admin")
    page.locator("input[type=password]").fill("admin123")
    page.click("button[type=submit], button:has-text('登录')")
    page.wait_for_url("**/#/dashboard", timeout=10000)
    page.wait_for_selector('[data-testid="dashboard-page"]', timeout=10000)


def main():
    # ---------- API 预置：登录 + 常量 DSL 流程（无需数据源） ----------
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"H6回收站冒烟-{stamp}"
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "H6 冒烟备注", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 1. 登录 → 流程列表可见 ============
        ui_login(page)
        check("登录落地工作台", "#/dashboard" in page.url)
        page.goto(BASE + "/#/flows")
        page.wait_for_selector(f"text={flow_name}", timeout=10000)
        card = page.locator("div.card", has_text=flow_name).first
        check("流程卡片出现在列表", card.count() == 1)

        # ============ 2. 删除 → 确认弹窗 → 移入回收站 ============
        card.hover()
        card.locator('button[aria-label="更多操作"]').click()
        page.locator("button:has-text('删除…')").click()
        dialog = page.get_by_role("dialog", name="删除流程")
        check("删除弹出确认框", dialog.count() == 1)
        check("确认框文案含「回收站」", "回收站" in dialog.inner_text())
        dialog.get_by_role("button", name="移入回收站").click()
        page.wait_for_selector("text=已移入回收站", timeout=10000)
        check("Toast「已移入回收站」", True)
        # 范围限定到卡片：Toast 文案也含流程名，避免误匹配
        page.wait_for_selector(f"div.card >> text={flow_name}", state="detached", timeout=10000)
        check("列表刷新后卡片消失", True)

        # 接口侧：列表不含 / 回收站可见 / 详情 404
        _, items = api("/api/flows", token=token)
        check("接口列表不含该流程", all(x["id"] != flow_id for x in items))
        _, trash = api("/api/flows?trash=1", token=token)
        hit = [x for x in trash if x["id"] == flow_id]
        check("回收站可见（deleted_at 非空）", len(hit) == 1 and hit[0]["deleted_at"] is not None)
        status, _ = api(f"/api/flows/{flow_id}", token=token)
        check("已删流程详情 404", status == 404, f"status={status}")

        # ============ 3. 回收站视图：恢复 ============
        page.get_by_role("button", name="回收站", exact=True).click()
        # INTEG 适配：Toast 文案含流程名会抢先命中 text= 等待（同 81 行模式），限定卡片容器再等
        page.wait_for_selector(f"div.card >> text={flow_name}", timeout=10000)
        trash_card = page.locator("div.card", has_text=flow_name).first
        check("回收站卡片可见（已删除徽标）", trash_card.count() == 1 and "已删除" in trash_card.inner_text())
        check("回收站卡片显示删除时间", "删除于" in trash_card.inner_text())
        trash_card.locator("button:has-text('恢复')").click()
        page.wait_for_selector("text=已恢复", timeout=10000)
        check("Toast「已恢复」", True)
        page.wait_for_selector(f"text={flow_name}", state="detached", timeout=10000)
        check("回收站卡片消失", True)

        # 接口侧：列表恢复可见、DSL 原样、详情 200
        _, items2 = api("/api/flows", token=token)
        check("接口列表恢复可见", any(x["id"] == flow_id for x in items2))
        status, dsl_back = api(f"/api/flows/{flow_id}/dsl", token=token)
        check("恢复后 DSL 与删除前一致", status == 200 and dsl_back == dsl, f"status={status}")
        status, _ = api(f"/api/flows/{flow_id}", token=token)
        check("恢复后详情 200", status == 200, f"status={status}")
        _, trash2 = api("/api/flows?trash=1", token=token)
        check("回收站不再包含", all(x["id"] != flow_id for x in trash2))

        # ============ 4. 再次删除 → 彻底删除（不可恢复） ============
        page.get_by_role("button", name="全部", exact=True).click()
        page.wait_for_selector(f"text={flow_name}", timeout=10000)
        card2 = page.locator("div.card", has_text=flow_name).first
        card2.hover()
        card2.locator('button[aria-label="更多操作"]').click()
        page.locator("button:has-text('删除…')").click()
        page.get_by_role("dialog", name="删除流程").get_by_role("button", name="移入回收站").click()
        page.wait_for_selector("text=已移入回收站", timeout=10000)

        page.get_by_role("button", name="回收站", exact=True).click()
        page.wait_for_selector(f"text={flow_name}", timeout=10000)
        trash_card2 = page.locator("div.card", has_text=flow_name).first
        trash_card2.locator("button:has-text('彻底删除')").click()
        dialog2 = page.get_by_role("dialog", name="彻底删除流程")
        check("彻底删除弹出确认框", dialog2.count() == 1)
        check("确认框提示不可恢复", "不可恢复" in dialog2.inner_text())
        dialog2.get_by_role("button", name="彻底删除", exact=True).click()
        page.wait_for_selector("text=已彻底删除", timeout=10000)
        check("Toast「已彻底删除」", True)
        page.wait_for_selector("text=回收站是空的", timeout=10000)
        check("回收站空状态展示", True)

        # 接口侧：彻底删除后不可恢复
        _, trash3 = api("/api/flows?trash=1", token=token)
        check("回收站接口不含", all(x["id"] != flow_id for x in trash3))
        status, _ = api(f"/api/flows/{flow_id}", token=token)
        check("详情 404", status == 404, f"status={status}")
        status, _ = api(f"/api/flows/{flow_id}/restore", "POST", token=token)
        check("restore 404（不可恢复）", status == 404, f"status={status}")

        # ============ 5. 0 JS error ============
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        browser.close()

    return sys.exit(summary("Run H6 E2E"))


if __name__ == "__main__":
    main()
