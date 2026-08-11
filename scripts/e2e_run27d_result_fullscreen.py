#!/usr/bin/env python3
"""Run27-D E2E 冒烟：试运行结果面板「全屏查看」（大结果集沉浸浏览，复用 ResultTable）。

验收覆盖（对照任务卡）：
1) 造数：流程 A 常量 250 行 × 12 列 → 输出（触发面板 A3 截断：前 8 列 × 前 20 行）；
   流程 B 常量（cat/val）→ 图表节点（bar）→ 输出（图表放大展示场景）；
2) 基线：试运行后面板出现 + 截断提示文案（「仅显示前 8 列 · 前 20 行」）；
3) 点「全屏」→ 全屏浮层出现（debug-fullscreen），复用 ResultTable——
   吸顶表头（th position sticky）、全部 12 列、前 200 行 + 「加载更多」按钮；
4) 加载更多 → 250 行全量；
5) Esc 退出 → 浮层关闭、面板原样保留、编辑器正常（功能区/画布节点还在）；
6) 再次打开 → 右上「退出」按钮关闭 → 面板保留（状态不丢失）；
7) 图表流程：全屏内图表放大展示（图表预览（全屏放大）+ ECharts canvas）；
8) 浮层期间编辑器快捷键让位：全屏内按 Ctrl+Enter 不触发重新试运行（面板不闪骨架）、
   Delete 不删除画布节点（节点数不变）；
9) 全程 0 JS error；结束清理冒烟流程（DELETE 软删除 + permanent 彻底删除）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run27d_result_fullscreen.py
前置: 本分支后端(5300) + 前端 preview(8050) 已启动（隔离库，见 run_e2e_run27d_smoke.sh）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def visible(page, selector: str) -> bool:
    el = page.locator(selector)
    return el.count() > 0 and el.first.is_visible()


def main():
    stamp = str(int(time.time()))
    # 流程 A：常量 250 行 × 12 列 → 输出（面板触发 A3 截断，全屏验证全部列/行/加载更多）
    cols = [f"c{i}" for i in range(12)]
    rows_a = []
    for i in range(250):
        r: dict = {}
        for j, c in enumerate(cols):
            r[c] = f"row{i}-{j}"
        rows_a.append(r)
    dsl_a = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量A", "config": {"fields": cols, "rows": rows_a}, "position": {"x": 96, "y": 96}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 900, "y": 96}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    # 流程 B：常量（cat/val）→ 图表（bar，终端节点——图表输出走 debug.output.chart 场景）
    dsl_b = {
        "nodes": [
            {"id": "m1", "type": "constant", "label": "常量", "config": {"fields": ["cat", "val"], "rows": [{"cat": "甲", "val": 10}, {"cat": "乙", "val": 20}, {"cat": "丙", "val": 15}]}, "position": {"x": 96, "y": 96}},
            {"id": "m2", "type": "chart", "label": "图表", "config": {"chart_type": "bar", "x_field": "cat", "series": [{"field": "val", "label": "值"}], "aggregate": "sum"}, "position": {"x": 480, "y": 96}},
        ],
        "edges": [{"id": "e1", "source": "m1", "target": "m2"}],
    }

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.set_default_timeout(90000)
        page.set_default_navigation_timeout(180000)
        js_errors: list[str] = []
        page_errors: list[str] = []

        def on_console(m):
            if m.type != "error":
                return
            if "Failed to load resource" in m.text:
                return
            js_errors.append(m.text)

        page.on("console", on_console)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        def goto(url: str):
            for attempt in (1, 2):
                try:
                    page.goto(url, timeout=120000, wait_until="domcontentloaded")
                    return
                except Exception as e:
                    print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
                    page.wait_for_timeout(5000)
            raise RuntimeError(f"goto {url} failed twice")

        # ============ 0. 登录 + 建冒烟流程 ============
        goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=90000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=60000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        def cleanup_flows():
            try:
                status, lst = api("/api/flows", token=token)
                if status == 200:
                    for f in lst:
                        if f.get("name", "").startswith("Run27D全屏"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()
        status, flow_a = api("/api/flows", "POST", {"name": f"Run27D全屏表格-{stamp}", "description": "Run27-D 全屏冒烟-大结果集", "dsl": dsl_a}, token)
        check("API 创建冒烟流程 A（250 行×12 列）", status == 201 and flow_a.get("id"), f"status={status}")
        status, flow_b = api("/api/flows", "POST", {"name": f"Run27D全屏图表-{stamp}", "description": "Run27-D 全屏冒烟-图表", "dsl": dsl_b}, token)
        check("API 创建冒烟流程 B（图表）", status == 201 and flow_b.get("id"), f"status={status}")
        flow_a_id, flow_b_id = flow_a["id"], flow_b["id"]

        # ============ 1. 流程 A：试运行 → 面板截断基线 ============
        editor_a = f"{BASE}/#/flows/{flow_a_id}"
        page.evaluate(
            "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        goto(editor_a)
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_timeout(800)
        page.get_by_text("试运行", exact=True).first.click()
        page.wait_for_selector('[data-testid="debug-panel"]', timeout=60000)
        page.wait_for_selector('[data-testid="debug-panel"] table', timeout=60000)
        page.wait_for_timeout(1200)
        check("试运行：结果面板出现", visible(page, '[data-testid="debug-panel"]'))
        panel = page.locator('[data-testid="debug-panel"]')
        check("试运行：面板截断提示（仅显示前 8 列 · 前 20 行）", panel.get_by_text("仅显示前 8 列 · 前 20 行", exact=False).count() > 0)
        check("试运行：面板「全屏」按钮可见", visible(page, '[data-testid="debug-fullscreen-open"]'))

        # ============ 2. 打开全屏：复用 ResultTable（吸顶/全列/200 行/加载更多） ============
        page.locator('[data-testid="debug-fullscreen-open"]').click()
        page.wait_for_selector('[data-testid="debug-fullscreen"]', timeout=15000)
        page.wait_for_selector('[data-testid="debug-fullscreen"] [data-testid="result-toolbar"]', timeout=15000)
        page.wait_for_timeout(600)
        check("全屏：浮层出现（fixed inset-0）", visible(page, '[data-testid="debug-fullscreen"]'))
        fs = page.locator('[data-testid="debug-fullscreen"]')
        # 吸顶表头：ResultTable stickyHeader → th position sticky
        sticky = fs.evaluate("() => { const th = document.querySelector('[data-testid=\"debug-fullscreen\"] th'); return th ? getComputedStyle(th).position : '' }")
        check("全屏：表头吸顶（stickyHeader）", sticky == "sticky", f"position={sticky}")
        th_count = fs.locator("thead th").count()
        check("全屏：全部 12 列（宽表不再截 8 列）", th_count == 12, f"th={th_count}")
        tr_count = fs.locator("tbody tr").count()
        check("全屏：初始加载 200 行", tr_count == 200, f"tr={tr_count}")
        check("全屏：字段统计行（共 250 行 · 12 列）", fs.get_by_text("共 250 行", exact=False).count() > 0)
        check("全屏：加载更多按钮可见", visible(page, '[data-testid="debug-fullscreen-loadmore"]'))

        # ============ 3. 全屏期间编辑器快捷键让位 ============
        # Ctrl+Enter 不重新试运行：面板不消失（若重新运行会闪骨架）
        page.keyboard.press("Control+Enter")
        page.wait_for_timeout(800)
        check("全屏内 Ctrl+Enter：面板仍在（未触发重新试运行）", visible(page, '[data-testid="debug-fullscreen"]'))
        # Delete 不删除画布节点
        nodes_before = page.locator(".react-flow__node").count()
        page.keyboard.press("Delete")
        page.wait_for_timeout(400)
        nodes_after = page.locator(".react-flow__node").count()
        check("全屏内 Delete：画布节点未被删除（让位生效）", nodes_before == nodes_after and nodes_before == 2, f"{nodes_before}->{nodes_after}")

        # ============ 4. 加载更多 → 250 行全量 ============
        page.locator('[data-testid="debug-fullscreen-loadmore"]').click()
        page.wait_for_timeout(600)
        tr_full = fs.locator("tbody tr").count()
        check("加载更多：250 行全量载入", tr_full == 250, f"tr={tr_full}")
        check("加载更多后按钮消失", page.locator('[data-testid="debug-fullscreen-loadmore"]').count() == 0)

        # ============ 5. Esc 退出 → 面板保留 / 编辑器正常 ============
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        check("Esc 退出：全屏浮层关闭", page.locator('[data-testid="debug-fullscreen"]').count() == 0)
        check("Esc 退出：结果面板原样保留", visible(page, '[data-testid="debug-panel"]'))
        check("Esc 退出：编辑器功能区正常", visible(page, 'button:has-text("视图")'))
        check("Esc 退出：画布节点完好", page.locator('.react-flow__node[data-id="n1"]').count() == 1)

        # ============ 6. 再次打开 → 右上「退出」按钮关闭 ============
        page.locator('[data-testid="debug-fullscreen-open"]').click()
        page.wait_for_selector('[data-testid="debug-fullscreen"]', timeout=15000)
        page.wait_for_selector('[data-testid="debug-fullscreen"] [data-testid="result-toolbar"]', timeout=15000)
        page.locator('[data-testid="debug-fullscreen-exit"]').click()
        page.wait_for_timeout(600)
        check("按钮退出：全屏浮层关闭", page.locator('[data-testid="debug-fullscreen"]').count() == 0)
        check("按钮退出：结果面板保留（状态不丢失）", visible(page, '[data-testid="debug-panel"]'))
        check("按钮退出：截断提示仍在（面板状态未重置）", panel.get_by_text("仅显示前 8 列 · 前 20 行", exact=False).count() > 0)

        # ============ 7. 流程 B：图表全屏放大 ============
        editor_b = f"{BASE}/#/flows/{flow_b_id}"
        goto(editor_b)
        page.wait_for_selector('.react-flow__node[data-id="m1"]', timeout=90000)
        page.wait_for_timeout(800)
        page.get_by_text("试运行", exact=True).first.click()
        # 图表终端流程触发体检面板（缺少「输出」节点是图表流程常态）→「忽略并继续试运行」放行
        page.wait_for_timeout(800)
        ignore_btn = page.locator('button:has-text("忽略并继续试运行")')
        if ignore_btn.count() > 0:
            ignore_btn.click()
        page.wait_for_selector('[data-testid="debug-panel"]', timeout=60000)
        page.wait_for_selector('[data-testid="debug-panel"] canvas', timeout=60000)
        page.wait_for_timeout(1000)
        check("图表流程：面板内图表预览出现", visible(page, '[data-testid="debug-panel"] canvas'))
        page.locator('[data-testid="debug-fullscreen-open"]').click()
        page.wait_for_selector('[data-testid="debug-fullscreen"]', timeout=15000)
        page.wait_for_selector('[data-testid="debug-fullscreen"] canvas', timeout=15000)
        page.wait_for_timeout(600)
        fsb = page.locator('[data-testid="debug-fullscreen"]')
        check("全屏：图表放大展示（图表预览（全屏放大））", fsb.get_by_text("图表预览（全屏放大）", exact=False).count() > 0)
        canvas_count = fsb.locator("canvas").count()
        check("全屏：ECharts canvas 渲染", canvas_count >= 1, f"canvas={canvas_count}")
        # 全屏内表格仍可用（图表流程 records 为聚合结果）
        check("全屏：图表流程结果表可见", fsb.locator("table").count() >= 1)
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        check("图表流程：Esc 退出全屏", page.locator('[data-testid="debug-fullscreen"]').count() == 0)
        check("图表流程：面板保留", visible(page, '[data-testid="debug-panel"]'))

        # ============ 8. 汇总 + 清理 ============
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"console={len(js_errors)} page={len(page_errors)}")
        if js_errors:
            print("  [js errors]", js_errors[:3])

        cleanup_flows()
        browser.close()

    print(f"\nRun27-D 结果全屏冒烟：{len(passed)} PASS / {len(failed)} FAIL")
    for f in failed:
        print("  FAIL:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
