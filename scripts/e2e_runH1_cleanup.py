#!/usr/bin/env python3
"""Run H1 E2E 冒烟：运行历史清理 —— 单条删除（确认弹窗）+ 批量清理（保留最近 N 条）

覆盖：
1) 登录 → 建流程（常量 DSL，无需数据源）→ 画布「试运行」产生第 1 条记录；
2) 监控页运行历史：该行有「删除」按钮 → 点击弹确认框（防误删）→ 确认 →
   行消失、接口侧该 run id 已删（GET 404）；
3) 再补 5 条试运行记录 → 「清理历史」弹窗：保留最近 3 条 → 二次确认 →
   Toast「已清理 2 条运行记录」→ 列表刷新后剩 3 条（接口核对）；
4) 清理弹窗含保留条数/早于日期输入与二次确认页；
5) 全程 0 JS error；结束清理冒烟流程。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH1_cleanup.py [base_url] [api_url]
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


def wait_new_run(token, flow_id, known_ids, timeout=15):
    """轮询 /api/runs，直到出现一条不在 known_ids 里的记录，返回其 id。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, data = api(f"/api/runs?flow_id={flow_id}&limit=50", token=token)
        for item in data.get("items", []):
            if item["id"] not in known_ids:
                return item["id"]
        time.sleep(0.5)
    return None


def main():
    # ---------- API 预置：登录 + 常量 DSL 流程（无需数据源） ----------
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"H1清理冒烟-{stamp}"
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "H1 冒烟备注", "dsl": dsl}, token)
    flow_id = f["id"]
    created_ids = [flow_id]

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 1. 登录 → 建流程（API 预置）→ 画布试运行 ============
        ui_login(page)
        check("登录落地工作台", "#/dashboard" in page.url)
        page.goto(BASE + f"/#/flows/{flow_id}")
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        page.wait_for_selector("button:has-text('试运行')", timeout=10000)
        check("编辑器渲染（节点面板）", page.locator('[data-testid="node-palette"]').count() == 1)

        _, runs0 = api(f"/api/runs?flow_id={flow_id}&limit=50", token=token)
        known = {x["id"] for x in runs0.get("items", [])}
        page.locator("button:has-text('试运行')").first.click()
        rid_ui = wait_new_run(token, flow_id, known)
        check("画布试运行产生运行记录", rid_ui is not None, f"run_id={rid_ui}")
        if rid_ui is None:
            browser.close()
            for fid in created_ids:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            return sys.exit(summary("Run H1 E2E"))

        # ============ 2. 监控页：单条删除（确认弹窗防误删） ============
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("text=运行历史", timeout=10000)
        page.wait_for_selector(f"table.tbl >> text={flow_name}", timeout=10000)
        row = page.locator("table.tbl tr", has_text=flow_name).first
        check("运行历史出现该流程记录", row.count() == 1)
        check("行内「删除」按钮存在", row.locator("button:has-text('删除')").count() >= 1)

        row.locator("button:has-text('删除')").first.click()
        dialog = page.get_by_role("dialog", name="删除运行记录")
        check("删除弹出确认框（防误删）", dialog.count() == 1)
        check("确认框提示不可恢复", "不可恢复" in dialog.inner_text())
        dialog.get_by_role("button", name="删除", exact=True).click()

        # 接口侧核对：该 run id 已删、列表不再出现
        _, runs1 = api(f"/api/runs?flow_id={flow_id}&limit=50", token=token)
        ids1 = [x["id"] for x in runs1.get("items", [])]
        check("删除后接口列表不再出现该记录", rid_ui not in ids1, f"remaining={ids1}")
        status, _ = api(f"/api/runs/{rid_ui}", token=token)
        check("已删 run id 详情返回 404", status == 404, f"status={status}")
        page.wait_for_selector(f"table.tbl >> text={flow_name}", state="detached", timeout=10000)
        check("列表刷新后该行消失", True)

        # ============ 3. 批量清理：补 5 条 → 保留最近 3 条 → 删 2 条 ============
        for _ in range(5):
            api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
        _, runs2 = api(f"/api/runs?flow_id={flow_id}&limit=50", token=token)
        check("补充 5 条后共 5 条记录", len(runs2.get("items", [])) == 5)

        page.click('[data-testid="btn-cleanup"]')
        check("「清理历史」弹窗打开", page.get_by_role("dialog", name="清理运行历史").count() == 1)
        page.fill('[data-testid="cleanup-keep"]', "3")
        check("保留条数输入 + 早于日期输入存在", page.locator('[data-testid="cleanup-before"]').count() == 1)
        page.click('[data-testid="cleanup-next"]')
        confirm_text = page.get_by_role("dialog", name="清理运行历史").inner_text()
        check("二次确认页提示不可恢复", "此操作不可恢复" in confirm_text)
        page.click('[data-testid="cleanup-confirm"]')

        page.wait_for_selector("text=已清理 2 条运行记录", timeout=10000)
        check("Toast 显示删除数量「已清理 2 条」", True)
        page.wait_for_selector('[data-testid="cleanup-keep"]', state="detached", timeout=10000)
        check("清理弹窗自动关闭", True)

        # 列表刷新后剩 3 条（接口核对）
        _, runs3 = api(f"/api/runs?flow_id={flow_id}&limit=50", token=token)
        ids3 = [x["id"] for x in runs3.get("items", [])]
        check("批量清理后剩 3 条", len(ids3) == 3, f"remaining={len(ids3)}")
        page.wait_for_selector("text=共 3 条", timeout=10000)
        check("列表页显示共 3 条", True)

        # ============ 4. 0 JS error ============
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        browser.close()

    # ============ 5. 清理：删除冒烟流程 ============
    for fid in created_ids:
        api(f"/api/flows/{fid}", "DELETE", token=token)
    _, runs_after = api(f"/api/runs?flow_id={flow_id}&limit=50", token=token)
    check("冒烟流程删除后无残留运行", len(runs_after.get("items", [])) == 0)

    return sys.exit(summary("Run H1 E2E"))


if __name__ == "__main__":
    main()
