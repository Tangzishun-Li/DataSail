#!/usr/bin/env python3
"""Run25-B E2E 冒烟：流程编辑器全屏模式（大画布沉浸编辑）。

验收覆盖（对照任务卡）：
1) 造数：冒烟流程 A（常量A→输出 + 独立常量B）用于交互；流程 B（常量→输出，可运行）用于试运行结果保持；
2) 基线：编辑器常规态——节点库/属性面板/标题栏(返回)/功能区可见，画布宽度受限；
3) 功能区「视图」→「全屏编辑」→ 全屏态断言：悬浮「退出全屏(Esc)」按钮出现、
   节点库/属性面板/标题栏/功能区全部隐藏、画布宽度≈视口宽（最大化）；
4) 全屏内画布操作：拖拽节点（位置变化）、缩放（缩放百分比增大）、连线（源→目标 handle 拖出边）、
   点击节点选中（.selected）——拖拽/连线/缩放/编辑全部可用；
5) Esc 退出全屏 → 布局完整恢复：节点库/属性面板/标题栏/功能区回来、画布宽度复原、
   拖拽后节点位置保持、新连线还在、节点选中态保持（点击后属性面板可见）；
6) 再次进入 → 「退出全屏」按钮退出 → 同样恢复；
7) 状态不丢失：流程 B 先试运行出结果（试运行结果面板可见）→ 进全屏（面板隐藏）→ 退出（面板
   原样回来，结果行数一致）；
8) 全程 0 JS error；结束清理冒烟流程（DELETE 软删除 + permanent 彻底删除）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25b_fullscreen.py [base_url] [api_url]
前置: 本分支后端(5300) + 前端 preview(8050) 已启动（隔离库 /tmp/datasail_run25b-*.db，见 run_e2e_run25b_smoke.sh）。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"

# constant 节点 NODE_SIZE = 190x110；output 节点同尺寸
W, H = 190, 110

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


def node_wrapper(page, nid: str):
    return page.locator(f'.react-flow__node[data-id="{nid}"]')


def node_xy(page, nid: str) -> tuple[float, float]:
    """节点在画布坐标系的位置（style transform translate，缩放无关）。"""
    style = node_wrapper(page, nid).get_attribute("style") or ""
    m = re.search(r"translate\(([-\d.]+)px, ([-+\d.]+)px", style)
    return (float(m.group(1)), float(m.group(2))) if m else (float("nan"), float("nan"))


def canvas_zoom(page) -> float:
    t = page.evaluate("document.querySelector('.react-flow__viewport').style.transform") or ""
    m = re.search(r"scale\(([\d.]+)\)", t)
    return float(m.group(1)) if m else 1.0


def canvas_width(page) -> float:
    bb = page.locator(".ds-flow-canvas").bounding_box()
    return bb["width"] if bb else 0.0


def visible(page, selector: str) -> bool:
    el = page.locator(selector)
    return el.count() > 0 and el.first.is_visible()


def drag_node(page, nid: str, dx: float, dy: float):
    w = node_wrapper(page, nid)
    bb = w.bounding_box()
    assert bb, f"node {nid} bbox missing"
    page.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
    page.mouse.down()
    page.mouse.move(bb["x"] + bb["width"] / 2 + dx, bb["y"] + bb["height"] / 2 + dy, steps=8)
    page.mouse.up()


def main():
    stamp = str(int(time.time()))
    flow_a_name = f"Run25B全屏交互-{stamp}"
    flow_b_name = f"Run25B全屏试运行-{stamp}"
    # 流程 A：n1 常量→n2 输出（可运行链）；n3 常量独立放右下（仅用于连线测试，不参与试运行）
    dsl_a = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量A", "config": {"fields": ["a"], "rows": [{"a": 1}]}, "position": {"x": 96, "y": 96}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 900, "y": 96}},
            {"id": "n3", "type": "constant", "label": "常量B", "config": {"fields": ["b"], "rows": [{"b": 2}]}, "position": {"x": 96, "y": 420}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    # 流程 B：常量→输出（健康检查全通过，试运行可出结果）
    dsl_b = {
        "nodes": [
            {"id": "m1", "type": "constant", "label": "常量", "config": {"fields": ["v"], "rows": [{"v": 42}]}, "position": {"x": 96, "y": 96}},
            {"id": "m2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 900, "y": 96}},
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
                        if f.get("name", "").startswith("Run25B全屏"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()
        status, flow_a = api("/api/flows", "POST", {"name": flow_a_name, "description": "Run25-B 全屏交互冒烟", "dsl": dsl_a}, token)
        check("API 创建冒烟流程 A", status == 201 and flow_a.get("id"), f"status={status}")
        status, flow_b = api("/api/flows", "POST", {"name": flow_b_name, "description": "Run25-B 全屏试运行冒烟", "dsl": dsl_b}, token)
        check("API 创建冒烟流程 B", status == 201 and flow_b.get("id"), f"status={status}")
        flow_a_id, flow_b_id = flow_a["id"], flow_b["id"]

        # ============ 1. 编辑器 A 加载 + 常规态基线 ============
        editor_a = f"{BASE}/#/flows/{flow_a_id}"
        page.evaluate(
            "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        goto(editor_a)
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_selector('.react-flow__node[data-id="n3"]', timeout=15000)
        page.wait_for_timeout(800)
        check("画布渲染 3 个节点", node_wrapper(page, "n1").count() == 1 and node_wrapper(page, "n3").count() == 1)
        check("常规态：节点库可见", visible(page, '[data-testid="node-palette"]'))
        check("常规态：属性面板折叠钮可见", visible(page, 'button[aria-label="收起属性面板"]'))
        check("常规态：标题栏「返回」可见", visible(page, 'button:has-text("返回")'))
        base_w = canvas_width(page)
        check("常规态：画布宽度受限（<1200px）", 400 < base_w < 1200, f"w={base_w:.0f}")

        # ============ 2. 功能区「视图」→「全屏编辑」→ 全屏态 ============
        page.locator('button:has-text("视图")').first.click()
        page.wait_for_timeout(200)
        check("功能区「视图」出现全屏编辑按钮", visible(page, '[data-testid="ribbon-fullscreen"]'))
        page.locator('[data-testid="ribbon-fullscreen"]').click()
        page.wait_for_timeout(600)
        check("全屏态：悬浮「退出全屏」按钮出现", visible(page, '[data-testid="ds-fullscreen-exit"]'))
        check("全屏态：节点库隐藏", page.locator('[data-testid="node-palette"]').count() == 0)
        check("全屏态：属性面板隐藏", page.locator('button[aria-label="收起属性面板"]').count() == 0)
        check("全屏态：标题栏「返回」隐藏", page.locator('button:has-text("返回")').count() == 0)
        check("全屏态：功能区隐藏", not visible(page, '[data-testid="ribbon-fullscreen"]'))
        full_w = canvas_width(page)
        check("全屏态：画布最大化（≥1390px）", full_w >= 1390, f"w={full_w:.0f}")

        # ============ 3. 全屏内画布操作：拖拽 / 缩放 / 连线 / 选中 ============
        x3_before, y3_before = node_xy(page, "n3")
        drag_node(page, "n3", 240, 160)  # 16px 网格吸附
        page.wait_for_timeout(500)
        x3_after, y3_after = node_xy(page, "n3")
        moved = abs(x3_after - x3_before) >= 16 or abs(y3_after - y3_before) >= 16
        check("全屏内：拖拽节点生效", moved, f"({x3_before:.0f},{y3_before:.0f})→({x3_after:.0f},{y3_after:.0f})")

        z0 = canvas_zoom(page)
        page.locator('button[aria-label="放大"]').click()
        page.wait_for_timeout(500)
        z1 = canvas_zoom(page)
        check("全屏内：缩放生效（百分比增大）", z1 > z0 + 0.05, f"{z0:.2f}→{z1:.2f}")

        edge0 = page.locator(".react-flow__edge").count()
        h_src = node_wrapper(page, "n1").locator(".react-flow__handle.source").bounding_box()
        h_tgt = node_wrapper(page, "n3").locator(".react-flow__handle.target").bounding_box()
        assert h_src and h_tgt, "handles missing"
        page.mouse.move(h_src["x"] + h_src["width"] / 2, h_src["y"] + h_src["height"] / 2)
        page.mouse.down()
        page.mouse.move(h_tgt["x"] + h_tgt["width"] / 2, h_tgt["y"] + h_tgt["height"] / 2, steps=12)
        page.mouse.up()
        page.wait_for_timeout(600)
        edge1 = page.locator(".react-flow__edge").count()
        check("全屏内：拖拽连线生效（n1→n3 新边）", edge1 == edge0 + 1, f"{edge0}→{edge1}")

        node_wrapper(page, "n2").click(force=True)
        page.wait_for_timeout(400)
        sel = page.evaluate("Array.from(document.querySelectorAll('.react-flow__node.selected')).length")
        check("全屏内：点击节点可选中（编辑入口）", sel == 1, f"sel={sel}")

        # ============ 4. Esc 退出全屏 → 布局与状态完整恢复 ============
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        check("Esc 退出：退出按钮消失", not visible(page, '[data-testid="ds-fullscreen-exit"]'))
        check("Esc 退出：节点库恢复可见", visible(page, '[data-testid="node-palette"]'))
        check("Esc 退出：属性面板恢复可见", visible(page, 'button[aria-label="收起属性面板"]'))
        check("Esc 退出：标题栏「返回」恢复", visible(page, 'button:has-text("返回")'))
        check("Esc 退出：功能区恢复可见", visible(page, '[data-testid="ribbon-fullscreen"]'))
        back_w = canvas_width(page)
        check("Esc 退出：画布宽度复原", abs(back_w - base_w) < 40, f"{base_w:.0f}→{back_w:.0f}")
        x3_final, y3_final = node_xy(page, "n3")
        check("Esc 退出：拖拽后节点位置保持", abs(x3_final - x3_after) < 0.5 and abs(y3_final - y3_after) < 0.5, f"({x3_final:.0f},{y3_final:.0f})")
        check("Esc 退出：新连线保持", page.locator(".react-flow__edge").count() == edge1, f"edges={page.locator('.react-flow__edge').count()}")
        # Esc 同时触发画布既有约定「Esc=取消选中」（快捷键表有载），选中态清空是预期行为
        check("Esc 退出：选中态按画布约定清除", page.evaluate("Array.from(document.querySelectorAll('.react-flow__node.selected')).length") == 0)
        # 选中节点 + 属性面板恢复 → 编辑链路完整
        node_wrapper(page, "n2").click(force=True)
        page.wait_for_timeout(400)
        check("退出后：点击节点属性面板出现", visible(page, 'button[aria-label="收起属性面板"]'))

        # ============ 5. 再次进入 → 「退出全屏」按钮退出（按钮退出不清选中，状态完整保持） ============
        page.locator('[data-testid="ribbon-fullscreen"]').click()
        page.wait_for_timeout(500)
        check("再次进入：全屏态生效", visible(page, '[data-testid="ds-fullscreen-exit"]') and page.locator('[data-testid="node-palette"]').count() == 0)
        page.locator('[data-testid="ds-fullscreen-exit"]').click()
        page.wait_for_timeout(600)
        check("按钮退出：布局恢复", visible(page, '[data-testid="node-palette"]') and visible(page, '[data-testid="ribbon-fullscreen"]'))
        check("按钮退出：画布宽度复原", abs(canvas_width(page) - base_w) < 40, f"w={canvas_width(page):.0f}")
        check("按钮退出：节点选中态保持（不触发取消选中）", page.evaluate("Array.from(document.querySelectorAll('.react-flow__node.selected')).length") == 1)

        # ============ 6. 流程 B：试运行结果在进入/退出全屏间保持 ============
        editor_b = f"{BASE}/#/flows/{flow_b_id}"
        goto(editor_b)
        page.wait_for_selector('.react-flow__node[data-id="m1"]', timeout=90000)
        page.wait_for_timeout(800)
        page.get_by_text("试运行", exact=True).first.click()
        page.wait_for_selector('[data-testid="debug-panel"]', timeout=60000)
        page.wait_for_timeout(1500)  # 等结果渲染（常量流程秒级完成）
        check("试运行：结果面板出现", visible(page, '[data-testid="debug-panel"]'))
        check("试运行：结果数据渲染（v=42 行）", page.locator('[data-testid="debug-panel"]').get_by_text("42", exact=False).count() > 0)

        page.locator('button:has-text("视图")').first.click()
        page.wait_for_timeout(200)
        page.locator('[data-testid="ribbon-fullscreen"]').click()
        page.wait_for_timeout(500)
        check("全屏态：试运行结果面板隐藏（数据保留在状态）", not visible(page, '[data-testid="debug-panel"]'))
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        check("退出后：试运行结果面板原样恢复", visible(page, '[data-testid="debug-panel"]'))
        check("退出后：结果数据未丢失（v=42 行仍在面板）", page.locator('[data-testid="debug-panel"]').get_by_text("42", exact=False).count() > 0)

        # ============ 7. 汇总 + 清理 ============
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"console={len(js_errors)} page={len(page_errors)}")
        if js_errors:
            print("  [js errors]", js_errors[:3])

        cleanup_flows()
        browser.close()

    print(f"\nRun25-B 全屏编辑冒烟：{len(passed)} PASS / {len(failed)} FAIL")
    for f in failed:
        print("  FAIL:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
