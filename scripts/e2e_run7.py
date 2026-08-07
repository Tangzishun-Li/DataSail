#!/usr/bin/env python3
# Run 7 E2E 验证：登录 → 打开 19 节点思维链（断言零重叠）→ 文档侧边目录 → 下拉/开关现代化
# 用法：/Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run7.py
import sys

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
SHOTS = "/Users/litz/codespace/DataSail/docs/screenshots"

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("  ok: " if cond else "  FAIL: ") + name + (f"  {extra}" if extra else ""))

def node_rects(page):
    return page.eval_on_selector_all(
        ".react-flow__node",
        """els => els.map(el => { const r = el.getBoundingClientRect(); return {id: el.dataset.id || '', x: r.x, y: r.y, w: r.width, h: r.height} })""",
    )

def overlaps(rs):
    bad = []
    for i in range(len(rs)):
        for j in range(i + 1, len(rs)):
            a, b = rs[i], rs[j]
            if a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]:
                bad.append((a["id"], b["id"]))
    return bad

def open_flow(page, keyword):
    page.goto(BASE + "/#/flows")
    page.wait_for_timeout(700)
    for c in page.query_selector_all("[class*='card']"):
        try:
            if keyword in c.inner_text():
                c.click()
                return True
        except Exception:
            pass
    return False

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))

    # 1. 登录
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1200)
    check("登录成功进入流程列表", "/flows" in page.url or "流程" in page.content())

    # 2. 全站无原生 select / checkbox
    n_native = page.evaluate("document.querySelectorAll('select, input[type=checkbox]').length")
    check("全站无原生 select/checkbox", n_native == 0, f"残留 {n_native} 个")

    # 3. 打开 19 节点思维链（已发布版）
    check("找到电商思维链流程卡片", open_flow(page, "电商经营分析"))
    page.wait_for_selector(".react-flow__node", timeout=10000)
    page.wait_for_timeout(900)
    n_nodes = page.evaluate("document.querySelectorAll('.react-flow__node').length")
    check("画布渲染节点数 = 19", n_nodes == 19, f"实际 {n_nodes}")
    rs = node_rects(page)
    bad = overlaps(rs)
    check("画布节点零重叠（真实 DOM 矩形）", len(bad) == 0, f"重叠 {bad[:5]}")
    page.screenshot(path=f"{SHOTS}/r7_1_canvas_nineteen.png")

    # 4. 属性面板 + 现代化下拉截图
    page.click(".react-flow__node:has-text('订单明细')")
    page.wait_for_timeout(500)
    page.screenshot(path=f"{SHOTS}/r7_2_property_panel.png")
    opened = False
    for btn in page.query_selector_all('[data-testid="ds-select"]'):
        try:
            if btn.is_visible():
                btn.click()
                opened = True
                break
        except Exception:
            pass
    page.wait_for_timeout(400)
    if opened:
        page.screenshot(path=f"{SHOTS}/r7_3_select_open.png")
    check("属性面板下拉可打开", opened)

    # 5. 文档页：侧边目录
    page.goto(BASE + "/#/docs")
    page.wait_for_selector("text=官方文档", timeout=10000)
    page.wait_for_timeout(400)
    aside = page.query_selector("aside")
    check("文档页有侧边目录", aside is not None and "本页目录" in aside.inner_text())
    if aside:
        items = aside.query_selector_all("button")
        check("侧边目录 7 个条目", len(items) == 7, f"实际 {len(items)}")
        items[3].click()  # 发布与开放 API
        page.wait_for_timeout(800)
        scrolled = page.evaluate(
            "() => { const el = document.getElementById('sec-api'); if (!el) return false; const r = el.getBoundingClientRect(); return Math.abs(r.top) < 220 }"
        )
        check("点击目录平滑滚动到章节", scrolled)
    page.screenshot(path=f"{SHOTS}/r7_4_docs_toc.png")

    # 6. 流程页（新分段控件 + 操作菜单）
    page.goto(BASE + "/#/flows")
    page.wait_for_timeout(800)
    page.screenshot(path=f"{SHOTS}/r7_5_flows.png")

    # 7. 编辑器 transform 节点属性面板（操作下拉现代化）
    check("再次打开电商流程", open_flow(page, "电商经营分析"))
    page.wait_for_selector(".react-flow__node", timeout=10000)
    page.wait_for_timeout(800)
    page.click(".react-flow__node:has-text('过滤已支付')")
    page.wait_for_timeout(500)
    opened2 = False
    for btn in page.query_selector_all('[data-testid="ds-select"]'):
        try:
            if btn.is_visible():
                btn.click()
                opened2 = True
                break
        except Exception:
            pass
    page.wait_for_timeout(400)
    if opened2:
        page.screenshot(path=f"{SHOTS}/r7_6_select_modern.png")
    check("transform 面板下拉可打开", opened2)

    check("0 JS error", len(js_errors) == 0, f"{js_errors[:3]}")
    browser.close()

failed = [n for n, ok in results if not ok]
print(f"\n{'全部通过' if not failed else str(len(failed)) + ' 项失败: ' + str(failed)} ({len(results)} 项)")
sys.exit(1 if failed else 0)
