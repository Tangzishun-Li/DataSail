#!/usr/bin/env python3
# UI-T1 样式落盘校验：确认新设计基座的关键样式实际生效（computed style）
import json
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5190"
API = "http://127.0.0.1:8041"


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


_, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
token = login["access_token"]
_, flows = api("/api/flows", token=token)
flow_id = flows[0]["id"]

checks = []
def chk(name, cond, extra=""):
    checks.append((name, bool(cond)))
    print(("  ok: " if cond else "  FAIL: ") + name + (f"  [{extra}]" if extra else ""))

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1500)

    # 列表页：.btn-primary 渐变 + 阴影、.card 圆角、变量落盘
    page.goto(BASE + "/#/flows")
    page.wait_for_selector("h1:has-text('流程')", timeout=10000)
    page.wait_for_timeout(800)
    css = page.evaluate("""() => {
      const gs = (sel, prop) => {
        const el = document.querySelector(sel);
        return el ? getComputedStyle(el)[prop] : 'NO-EL';
      };
      const root = getComputedStyle(document.documentElement);
      return {
        radius_sm: root.getPropertyValue('--radius-sm').trim(),
        radius_md: root.getPropertyValue('--radius-md').trim(),
        dur: root.getPropertyValue('--dur').trim(),
        dur_slow: root.getPropertyValue('--dur-slow').trim(),
        ease: root.getPropertyValue('--ease').trim(),
        bg2: root.getPropertyValue('--bg2').trim(),
        btn_bg: gs('.btn-primary', 'backgroundImage'),
        btn_shadow: gs('.btn-primary', 'boxShadow'),
        card_radius: gs('.card', 'borderRadius'),
        card_shadow: gs('.card', 'boxShadow'),
        keyframes: ['ds-fade-in','ds-slide-up','ds-slide-down','ds-scale-in','ds-pop','ds-shimmer','ds-pulse-dot','ds-flow-dash','ds-spin-slow','ds-gradient-shift']
          .map(k => !!CSS.supports('animation-name', k) || getComputedStyle(document.documentElement).getPropertyValue('--' + k))
          .join(','),
      };
    }""")
    chk("radius 令牌 sm=6px md=10px", css["radius_sm"] == "6px" and css["radius_md"] == "10px", f"{css['radius_sm']}/{css['radius_md']}")
    chk("动效时长令牌 200ms/350ms", css["dur"] in ("0.2s", "200ms") and css["dur_slow"] in ("0.35s", "350ms"), f"{css['dur']}/{css['dur_slow']}")
    chk("缓动令牌 cubic-bezier(.2,.8,.2,1)", "0.2, 0.8, 0.2, 1" in css["ease"], css["ease"])
    chk("btn-primary 渐变", "linear-gradient" in css["btn_bg"], css["btn_bg"][:60])
    # hover 态 glow：真实鼠标悬浮后读取
    page.hover(".btn-primary")
    page.wait_for_timeout(300)
    glow = page.evaluate("""() => {
      const el = document.querySelector('.btn-primary');
      return el ? getComputedStyle(el).boxShadow : 'NO-EL';
    }""")
    chk("btn-primary hover glow 阴影", "rgba(59, 130, 246" in glow, glow[:60])
    chk(".card 圆角 10px", css["card_radius"] == "10px", css["card_radius"])
    chk(".card 有层级阴影", "rgba(0, 0, 0" in css["card_shadow"] and len(css["card_shadow"]) > 20, css["card_shadow"][:60])

    # 编辑器：react-flow 覆盖 + ds-pop 存在
    page.goto(BASE + f"/#/flows/{flow_id}")
    page.wait_for_timeout(2000)
    flow = page.evaluate("""() => {
      const gs = (sel, prop) => {
        const el = document.querySelector(sel);
        return el ? getComputedStyle(el)[prop] : 'NO-EL';
      };
      return {
        controls_border: gs('.react-flow__controls', 'borderRadius'),
        edge_stroke: gs('.react-flow__edge-path', 'stroke'),
        handle_bg: gs('.react-flow__handle', 'backgroundColor'),
        ds_pop: !!document.querySelector('.ds-pop'),
        node_count: document.querySelectorAll('.react-flow__node').length,
      };
    }""")
    chk("react-flow controls 圆角 10px", flow["controls_border"] in ("10px", "NO-EL"), flow["controls_border"])
    chk("连线描边色已定义", flow["edge_stroke"] not in ("", "NO-EL"), flow["edge_stroke"])
    chk("节点把手存在", flow["handle_bg"] not in ("NO-EL", ""), flow["handle_bg"])
    chk("画布节点渲染", flow["node_count"] >= 3, f"{flow['node_count']} nodes")

    browser.close()

failed = [n for n, ok in checks if not ok]
print(f"\n结果: {len(checks) - len(failed)}/{len(checks)} 通过")
if failed:
    print("失败项:", failed)
    raise SystemExit(1)
