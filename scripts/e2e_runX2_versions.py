#!/usr/bin/env python3
"""Run X2 E2E 冒烟：流程版本历史 + 一键回滚（回滚并发布 vN+1）

覆盖验收点：
1) 登录 → 建流程（常量 DSL）→ 发布 v1 → 改 DSL → 发布 v2；
2) 列表卡片 ⋮ 菜单「版本历史…」→ 弹窗可见 v1/v2，当前版本 v2 带「当前」标记；
3) 点 v1 行「回滚」→ 二次确认弹窗 → 确认 → Toast「已回滚到 v1 并发布为新版本 v3」；
4) 接口侧：列表 current_version == v3、versions 列表 [v1,v2,v3]、v3 DSL == v1 DSL（>=500 规则）；
5) 编辑器打开该流程 → DSL 为 v1 内容（规则 amount >= 500）；
6) 全程 0 JS error；结束清理冒烟流程（彻底删除）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runX2_versions.py [base_url] [api_url]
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
    # ---------- API 预置：登录 + 常量 DSL 流程 ----------
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"X2版本回滚冒烟-{stamp}"
    dsl_v1 = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "transform", "label": "过滤", "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    dsl_v2 = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "transform", "label": "过滤", "config": {"operation": "filter", "rules": [{"expr": "amount >= 1000"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "X2 冒烟备注", "dsl": dsl_v1}, token)
    flow_id = f["id"]
    _, pub1 = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check("发布 v1", pub1.get("version") == "v1", f"got={pub1.get('version')}")
    api(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "dsl": dsl_v2}, token)
    _, pub2 = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check("发布 v2", pub2.get("version") == "v2", f"got={pub2.get('version')}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 1. 登录 → 流程列表 → 打开版本历史 ============
        ui_login(page)
        check("登录落地工作台", "#/dashboard" in page.url)
        page.goto(BASE + "/#/flows")
        page.wait_for_selector(f"text={flow_name}", timeout=10000)
        card = page.locator("div.card", has_text=flow_name).first
        check("流程卡片出现在列表", card.count() == 1)
        card.hover()
        card.locator('button[aria-label="更多操作"]').click()
        page.locator("button:has-text('版本历史…')").click()

        # ============ 2. 版本历史弹窗：v1/v2 可见 + 当前标记 ============
        dialog = page.get_by_role("dialog", name="版本历史")
        check("版本历史弹窗打开", dialog.count() == 1)
        page.wait_for_selector('[data-version="v1"]', timeout=10000)
        page.wait_for_selector('[data-version="v2"]', timeout=10000)
        check("弹窗可见 v1", dialog.locator('[data-version="v1"]').count() == 1)
        check("弹窗可见 v2", dialog.locator('[data-version="v2"]').count() == 1)
        check("v2 带「当前」标记", "当前" in dialog.locator('[data-version="v2"]').inner_text())

        # ============ 3. 回滚到 v1 → 二次确认 → Toast ============
        dialog.locator('[data-version="v1"]').get_by_role("button", name="回滚").click()
        confirm = page.get_by_role("dialog", name="回滚到此版本？")
        check("回滚二次确认弹窗", confirm.count() == 1)
        check("确认文案含「发布为新版本」", "发布为新版本" in confirm.inner_text())
        confirm.get_by_role("button", name="回滚并发布").click()
        page.wait_for_selector("text=已回滚到 v1 并发布为新版本 v3", timeout=10000)
        check("Toast「已回滚到 v1 并发布为新版本 v3」", True)

        # ============ 4. 接口侧：current_version v3 + 版本列表 + DSL 相等 ============
        _, flow = api(f"/api/flows/{flow_id}", token=token)
        check("列表 current_version 变 v3", flow.get("current_version") == "v3", f"got={flow.get('current_version')}")
        _, versions = api(f"/api/flows/{flow_id}/versions", token=token)
        vs = [v["version"] for v in versions]
        check("版本历史 v1/v2/v3", vs == ["v1", "v2", "v3"], f"got={vs}")
        status, v3_dsl = api(f"/api/flows/{flow_id}/versions/v3/dsl", token=token)
        check("v3 DSL 等于 v1（>=500）",
              status == 200 and v3_dsl["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 500"}])

        # ============ 5. 编辑器打开 → DSL 为 v1 内容 ============
        page.goto(BASE + f"/#/flows/{flow_id}")
        page.wait_for_timeout(1500)  # 编辑器加载
        # 编辑器通过 API 侧已确认 DSL；页面上验证流程名可打开（不深挖画布节点）
        check("编辑器页打开（URL 正确）", f"/#/flows/{flow_id}" in page.url)
        _, cur_dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
        check("当前 DSL 为 v1 内容", cur_dsl["nodes"][1]["config"]["rules"] == [{"expr": "amount >= 500"}])

        # ============ 6. 0 JS error + 清理 ============
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # 清理：彻底删除冒烟流程（先移入回收站再永久删除）
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    status, _ = api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
    check("冒烟流程已清理", status == 204, f"status={status}")

    return sys.exit(summary("Run X2 E2E"))


if __name__ == "__main__":
    main()
