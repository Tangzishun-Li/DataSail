#!/usr/bin/env python3
"""Run16 UI audit — runtime verification (screen ratio + interaction consistency).

Covers at 1280x800 and 1440x900:
- SettingsPage: no horizontal scroll, density
- RunDetailDrawer (from MonitorPage): fits viewport, Esc/overlay close
- AboutDialog: fits viewport, Esc/overlay close
- AI GenerateDialog (FlowEditor): fits viewport, Esc close
- note card + context menu on canvas
Usage: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/audit_run16_ui.py
Pre: backend(8000) + frontend(5174) running.
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5174"
API = "http://127.0.0.1:8000"

passed, failed = [], []


def check(name, ok, extra=""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path, method="GET", body=None, token=""):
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
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def no_hscroll(page, name):
    sw = page.evaluate("document.documentElement.scrollWidth")
    cw = page.evaluate("document.documentElement.clientWidth")
    check(f"{name}: 无横向滚动", sw <= cw + 1, f"scrollW={sw} clientW={cw}")


def main():
    # ---------- seed data ----------
    code, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("登录拿 token", code == 200 and bool(token))

    flow_name = f"audit-r16-{int(time.time())}"
    fid = None
    code, flows = api("/api/flows", token=token)
    for f in flows:
        if f.get("name") == flow_name:
            fid = f["id"]
    if not fid:
        code, created = api("/api/flows", "POST", {"name": flow_name, "description": "audit", "dsl": {"nodes": [], "edges": []}}, token)
        fid = created.get("id")
    check("建流程", bool(fid), f"id={fid}")

    dsl = {
        "nodes": [
            {"id": "n_start", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 60, "y": 140}},
            {"id": "n_sql", "type": "sql_source", "label": "订单", "config": {
                "datasource_id": None, "sql": "SELECT city, amount FROM orders",
                "mock_rows": 3,
                "mock_columns": [{"name": "city", "type": "string"}, {"name": "amount", "type": "number"}]},
             "position": {"x": 220, "y": 140}},
            {"id": "n_win", "type": "window", "label": "排名", "config": {
                "function": "row_number", "partition_by": ["city"],
                "order_by": [{"field": "amount", "direction": "desc"}], "alias": "rn"},
             "position": {"x": 420, "y": 140}},
            {"id": "n_val", "type": "validate", "label": "质检", "config": {
                "mode": "report",
                "rules": [{"field": "amount", "type": "type", "params": {"expect": "integer"}}]},
             "position": {"x": 620, "y": 140}},
            {"id": "n_out", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 840, "y": 140}},
        ],
        "edges": [
            {"id": "e1", "source": "n_start", "target": "n_sql"},
            {"id": "e2", "source": "n_sql", "target": "n_win"},
            {"id": "e3", "source": "n_win", "target": "n_val"},
            {"id": "e4", "source": "n_val", "target": "n_out"},
        ],
    }
    code, _ = api(f"/api/flows/{fid}", "PUT", {"name": flow_name, "description": "", "dsl": dsl}, token)
    check("写入 DSL", code == 200)
    code, dbg = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
    check("试运行生成 run 记录", code == 200 and "output" in dbg, f"code={code}")
    code, pub = api(f"/api/flows/{fid}/publish", "POST", {}, token)
    check("发布", code == 200)

    shots = "/tmp/audit-r16-shots"
    import os
    os.makedirs(shots, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        for vw, vh in [(1280, 800), (1440, 900)]:
            ctx = browser.new_context(viewport={"width": vw, "height": vh})
            page = ctx.new_page()
            js_errors = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))
            tag = f"{vw}x{vh}"

            # 后端未配置 AI Key 时 /api/ai/status 返回 501 → 前端隐藏 AI 按钮；
            # mock 成 enabled，让 AI 弹窗可打开以校验几何尺寸（只拦 status/generate）
            def route_ai(route):
                if route.request.url.endswith("/api/ai/status"):
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps({"enabled": True, "reason": None}))
                elif route.request.url.endswith("/api/ai/generate"):
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps({
                                      "flow_dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 0, "y": 0}}], "edges": []},
                                      "nodes_summary": [{"name": "开始", "label": "开始", "type": "start"}],
                                      "edges_count": 0, "warnings": [],
                                  }))
                else:
                    route.continue_()

            page.route("**/api/ai/*", route_ai)

            # login
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button:has-text('登录')")
            page.wait_for_timeout(900)

            # ---------- SettingsPage ----------
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=设置", timeout=8000)
            page.wait_for_timeout(600)
            no_hscroll(page, f"[{tag}] 设置页")
            page.screenshot(path=f"{shots}/settings-{tag}.png")
            # switch tabs
            page.click("text=安全")
            page.wait_for_timeout(250)
            page.click("text=偏好")
            page.wait_for_timeout(250)
            page.screenshot(path=f"{shots}/settings-prefs-{tag}.png")
            no_hscroll(page, f"[{tag}] 设置页-偏好")

            # ---------- AboutDialog ----------
            page.click("text=关于")
            page.wait_for_selector("[role=dialog]", timeout=5000)
            page.wait_for_timeout(500)
            box = page.locator("[role=dialog]").bounding_box()
            check(f"[{tag}] 关于弹窗不超视口",
                  box and box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= vw + 1 and box["y"] + box["height"] <= vh + 1,
                  f"box={box}")
            page.screenshot(path=f"{shots}/about-{tag}.png")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check(f"[{tag}] 关于弹窗 Esc 关闭", page.locator("[role=dialog]").count() == 0)

            # ---------- MonitorPage -> RunDetailDrawer ----------
            page.goto(BASE + "/#/monitor")
            page.wait_for_timeout(1000)
            # click first run row (recent runs section)
            clicked = False
            try:
                page.locator("text=运行监控").first.wait_for(timeout=6000)
                page.wait_for_timeout(800)
                rows = page.locator("tr[title*='运行详情']")
                n = rows.count()
                check(f"[{tag}] 监控页有运行记录", n > 0, f"rows={n}")
                if n > 0:
                    rows.nth(0).click()
                    page.wait_for_timeout(600)
                    clicked = True
            except Exception as e:
                check(f"[{tag}] 监控页有运行记录", False, str(e)[:100])
            if clicked:
                d = page.locator("[data-testid=run-detail-drawer]")
                check(f"[{tag}] 运行详情抽屉打开", d.count() == 1)
                if d.count() == 1:
                    box = d.bounding_box()
                    check(f"[{tag}] 抽屉不超视口",
                          box and box["x"] >= 0 and box["width"] <= vw + 1 and box["height"] <= vh + 1,
                          f"box={box}")
                    sw = page.evaluate("document.documentElement.scrollWidth")
                    cw = page.evaluate("document.documentElement.clientWidth")
                    check(f"[{tag}] 抽屉打开时页面无横向滚动", sw <= cw + 1, f"scrollW={sw} clientW={cw}")
                    page.screenshot(path=f"{shots}/rundetail-{tag}.png")
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(350)
                    check(f"[{tag}] 抽屉 Esc 关闭", d.count() == 0)
                    # reopen + overlay click close
                    rows = page.locator("tr[title*='运行详情']")
                    if rows.count() > 0:
                        rows.nth(0).click()
                        page.wait_for_timeout(500)
                        page.mouse.click(30, 30)  # click overlay area
                        page.wait_for_timeout(350)
                        check(f"[{tag}] 抽屉遮罩点击关闭", page.locator("[data-testid=run-detail-drawer]").count() == 0)

            # ---------- ApiKeysPage -> DebugDrawer（同款固定遮罩，回归顶栏截获） ----------
            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(1000)
            try:
                page.click("text=打开调试台")
                page.wait_for_timeout(600)
                dd = page.get_by_text("在线调试台", exact=True)
                check(f"[{tag}] 调试台抽屉打开", dd.count() > 0)
                top = page.evaluate("""() => {
                  const el = document.elementFromPoint(60, 26)
                  return (el.className || '').toString().slice(0, 40)
                }""")
                check(f"[{tag}] 调试台遮罩覆盖顶栏", "fixed inset-0" in top, top)
                page.mouse.click(60, 26)
                page.wait_for_timeout(400)
                check(f"[{tag}] 调试台遮罩点击关闭", dd.count() == 0)
            except Exception as e:
                check(f"[{tag}] 调试台抽屉打开", False, str(e)[:100])

            # ---------- FlowEditor: AI dialog + note node + context menu ----------
            page.goto(BASE + f"/#/flows/{fid}")
            page.wait_for_selector(".react-flow__node", timeout=8000)
            page.wait_for_timeout(700)
            # AI dialog opens (ribbon 编辑 tab)
            try:
                page.click("text=编辑")
                page.wait_for_timeout(300)
                page.click("text=AI 生成")
                page.wait_for_selector("[role=dialog]", timeout=4000)
                page.wait_for_timeout(400)
                box = page.locator("[role=dialog]").bounding_box()
                check(f"[{tag}] AI 弹窗不超视口",
                      box and box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= vw + 1 and box["y"] + box["height"] <= vh + 1,
                      f"box={box}")
                page.screenshot(path=f"{shots}/ai-dialog-{tag}.png")
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                check(f"[{tag}] AI 弹窗 Esc 关闭", page.locator("[role=dialog]").count() == 0)
            except Exception as e:
                check(f"[{tag}] AI 弹窗不超视口", False, str(e)[:100])

            # note node: add via API? simpler: right-click canvas to open context menu
            page.mouse.click(400, 400, button="right")
            page.wait_for_timeout(400)
            ctxm = page.locator(".ds-pop", has_text="适应画布")
            check(f"[{tag}] 画布右键菜单弹出", ctxm.count() > 0)
            if ctxm.count() > 0:
                box = ctxm.first.bounding_box()
                check(f"[{tag}] 右键菜单不超视口",
                      box and box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= vw + 1 and box["y"] + box["height"] <= vh + 1,
                      f"box={box}")
                page.screenshot(path=f"{shots}/ctxmenu-{tag}.png")
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)

            check(f"[{tag}] 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:2]))
            ctx.close()

        browser.close()

    # cleanup
    code, _ = api(f"/api/flows/{fid}", "DELETE", token=token)
    check("清理临时流程", code in (200, 204), f"code={code}")

    failed_list = [n for n in failed if not n.startswith("__")]
    print(f"\nRun16 UI audit runtime: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:")
        for f_ in failed:
            print("  -", f_)
        sys.exit(1)
    print(f"截图目录: {shots}")


if __name__ == "__main__":
    main()
