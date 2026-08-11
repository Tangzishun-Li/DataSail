#!/usr/bin/env python3
# UI-T6 样式冒烟：用 computed style 断言画布/卡片关键样式（无 vision 依赖）
import json
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5193"
API = "http://127.0.0.1:8023"


def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


checks = []


def check(name, cond, detail=""):
    checks.append((name, bool(cond), detail))


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1500)

    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    _, flows = api("/api/flows", token=token)
    fid = next(f["id"] for f in flows if f["name"] == "t6-canvas 节点全览")
    page.goto(BASE + f"/#/flows/{fid}")
    page.wait_for_selector(".react-flow__node", timeout=10000)
    page.wait_for_timeout(2500)
    page.mouse.dblclick(800, 500)
    page.wait_for_timeout(1000)

    # 注入样式存在
    check("画布样式注入 <style id=ds-flow-canvas-styles>", page.locator("style#ds-flow-canvas-styles").count() == 1)
    check("卡片样式注入 <style id=ds-node-card-styles>", page.locator("style#ds-node-card-styles").count() == 1)

    # 节点卡片：圆角 12px、细边框、内发光、类型强调色
    cards = page.locator(".ds-node-card")
    n = cards.count()
    check("节点卡片渲染", n >= 8, f"count={n}")
    if n:
        first = cards.first
        radius = first.evaluate("el => getComputedStyle(el).borderRadius")
        check("卡片圆角 12px", radius in ("12px", "0.75rem"), radius)
        border = first.evaluate("el => getComputedStyle(el).borderTopWidth")
        check("卡片细边框 1px", border == "1px", border)

    # 各类型强调色（按 data-node-type）——边框为强调色 40 透明度（细边框 + 微弱内发光）
    accents = {}
    for node_type in ("sql_source", "transform", "branch", "output", "start", "note"):
        el = page.locator(f".ds-node-card[data-node-type='{node_type}']").first
        if el.count():
            accents[node_type] = el.evaluate(
                "el => getComputedStyle(el).borderTopColor"
            )
    print("类型边框色:", accents)
    check("sql_source 蓝系边框", accents.get("sql_source", "").startswith("rgba(59, 130, 246"), accents.get("sql_source"))
    check("transform 紫系边框", accents.get("transform", "").startswith("rgba(139, 92, 246"), accents.get("transform"))
    check("branch 橙系边框", accents.get("branch", "").startswith("rgba(245, 158, 11"), accents.get("branch"))
    check("output 绿系边框", accents.get("output", "").startswith("rgba(34, 197, 94"), accents.get("output"))
    check("start 青系边框", accents.get("start", "").startswith("rgba(6, 182, 212"), accents.get("start"))

    # 图标圆角底（NodeIcon span，8px）
    icon = page.locator(".ds-node-card [aria-hidden='true']").first
    if icon.count():
        check("节点图标圆角底 8px", icon.evaluate("el => getComputedStyle(el).borderRadius") == "8px")

    # 背景：两层（lines + dots，svg.react-flow__background）
    bg_svg = page.locator("svg.react-flow__background")
    check("双层背景 SVG ≥2", bg_svg.count() >= 2, f"count={bg_svg.count()}")

    # 小地图：圆角 14px、深色背景
    mm = page.locator(".react-flow__minimap")
    if mm.count():
        mmr = mm.evaluate("el => getComputedStyle(el).borderRadius")
        check("小地图圆角 14px", mmr == "14px", mmr)

    # 缩放控件：按钮圆角 8px（自定义控件在左下角）
    zbtn = page.locator(".ds-zoom-controls button").first
    if zbtn.count():
        zr = zbtn.evaluate("el => getComputedStyle(el).borderRadius")
        check("缩放控件按钮圆角 8px", zr == "8px", zr)
        t = zbtn.get_attribute("title")
        check("缩放按钮保留 title(放大前缀)", t and "放大" in t, t)

    # 画布纯色（用户偏好：不要渐变色；原 vignette 已移除，画布无 radial-gradient 层）
    check("画布无渐变层", page.locator("div[style*='radial-gradient']").count() == 0)

    # 右键菜单 T2 风格（毛玻璃 + 圆角）
    page.click(".react-flow__pane", button="right", position={"x": 700, "y": 400})
    page.wait_for_timeout(400)
    menu = page.locator("div.ds-pop").first
    if menu.count():
        # T2 Menu 风格：rounded-xl = 项目 --radius-xl 20px（与 ui.tsx Menu 一致）
        mr = menu.evaluate("el => getComputedStyle(el).borderRadius")
        check("右键菜单圆角 rounded-xl(20px)", mr in ("20px", "1.25rem"), mr)
        check("右键菜单 backdrop-blur", "blur(" in menu.evaluate("el => getComputedStyle(el).backdropFilter"))
    page.keyboard.press("Escape")

    # 试运行着色 + 连线流动（流程 2）
    _, flows2 = api("/api/flows", token=token)
    fid2 = next(f["id"] for f in flows2 if f["name"] == "t6-canvas 试运行着色")
    page.goto(BASE + f"/#/flows/{fid2}")
    page.wait_for_selector(".react-flow__node", timeout=10000)
    page.wait_for_timeout(2200)
    page.click("button:has-text('试运行')")
    page.wait_for_timeout(4000)
    ok_dot = page.locator(".ds-pulse-dot").first
    check("试运行状态点(绿/红脉冲)出现", ok_dot.count() >= 1, f"count={ok_dot.count()}")
    # 成功节点绿边 + 动画边（animated class → ds-flow-dash）
    anim = page.locator(".react-flow__edge.animated").count()
    check("试运行成功连线 animated ≥1", anim >= 1, f"count={anim}")
    dash = page.evaluate(
        "() => { const p = document.querySelector('.react-flow__edge.animated .react-flow__edge-path');"
        " if (!p) return null; const cs = getComputedStyle(p); return cs.strokeDasharray + '|' + cs.animationName; }"
    )
    check("动画边 ds-flow-dash 流动", dash and "ds-flow-dash" in dash, str(dash))

    # 失败节点红点/红框
    err = page.locator(".ds-node-card[data-node-type='sql_source'] .ds-pulse-dot")
    check("失败节点状态点存在", err.count() >= 1, f"count={err.count()}")

    print("\n===== UI-T6 样式冒烟 =====")
    failed = 0
    for name, ok, detail in checks:
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
        failed += 0 if ok else 1
    print("JS 错误:", js_errors if js_errors else "无")
    print(f"结果: {len(checks)-failed}/{len(checks)} 通过")
    browser.close()
    raise SystemExit(1 if failed or js_errors else 0)
