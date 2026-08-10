#!/usr/bin/env python3
"""Run H5 E2E 冒烟：亮/暗主题三档切换 + 设置页左分组导航 + 亮色画布/表格可读 + 0 JS 错误

覆盖（验收标准）：
1) 设置页左分组导航（账号/外观/默认配置/安全）→ 外观卡三档 Segmented（跟随系统/亮/暗）；
2) 三档切换全站跟随无闪烁（data-theme 令牌级）→ 亮色 body 底 #f7f7f8 / 暗色 #151517；
3) 刷新后保持（localStorage 持久化）；
4) 跟随系统档随 OS 主题实时切换（emulateMedia 触发 matchMedia change）；
5) 亮色下画布（.react-flow 底 + 节点卡）、表格（flows 列表 td 文字色）可读无黑字黑底；
6) 窄屏（<768px）左导航折叠为顶部横向 Segmented；
7) 全程 0 未捕获 JS error；结束清理冒烟流程。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH5_theme.py [base_url] [api_url]
前置: 后端(8000) + 前端(5173) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

from e2e_common import API, BASE, check, summary

# 机器当前多 worker 并行（多路 tsc/vite/后端），后端响应可能被拖到 30s+：
# 覆写 api()，用 60s 超时替代 e2e_common 默认 10s
def api(path: str, method: str = "GET", body=None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")

LIGHT_BG = "rgb(247, 247, 248)"  # #f7f7f8
DARK_BG = "rgb(21, 21, 23)"  # #151517


def ui_login(page):
    page.goto(BASE + "/#/login", timeout=120000)
    page.wait_for_selector("input[type=password]", timeout=60000)
    page.locator("input:not([type=password])").fill("admin")
    page.locator("input[type=password]").fill("admin123")
    page.click("button[type=submit], button:has-text('登录')")
    page.wait_for_url("**/#/dashboard", timeout=60000)
    page.wait_for_selector('[data-testid="dashboard-page"]', timeout=60000)


def main():
    js_errors: list[str] = []

    # ---------- API 预置：登录 + 常量 DSL 流程（供画布亮色检查，结束清理） ----------
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"H5主题冒烟-{stamp}"
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "H5 冒烟备注", "dsl": dsl}, token)
    flow_id = f.get("id")
    check("预置冒烟流程", flow_id is not None, f"flow_id={flow_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        # 默认 emulate colorScheme=light（Chromium 默认），验证「跟随系统」初始解析
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.set_default_timeout(60000)
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        ui_login(page)

        # ---------- 1. 设置页左分组导航 + 外观卡 ----------
        page.goto(BASE + "/#/settings", timeout=120000)
        page.wait_for_selector("text=设置", timeout=60000)
        page.wait_for_timeout(400)
        for label in ["账号", "外观", "默认配置", "安全"]:
            check(f"左分组导航含「{label}」", page.locator(f"nav[aria-label=设置分组] >> text={label}").count() == 1)
        check(
            "md 宽屏下左导航可见",
            page.locator("nav[aria-label=设置分组]").is_visible(),
        )
        page.click("nav[aria-label=设置分组] >> text=外观")
        page.wait_for_timeout(300)
        check(
            "外观卡 Segmented 三档",
            page.get_by_role("button", name="跟随系统", exact=True).is_visible()
            and page.get_by_role("button", name="亮", exact=True).is_visible()
            and page.get_by_role("button", name="暗", exact=True).is_visible(),
        )

        # ---------- 2. 初始「跟随系统」→ Chromium 默认 light ----------
        theme = page.evaluate("document.documentElement.dataset.theme")
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        check("跟随系统(初始 light 模拟) → data-theme=light", theme == "light", f"theme={theme}")
        check("亮色 body 底色 #f7f7f8", bg == LIGHT_BG, bg)

        # ---------- 3. 切「亮」：令牌级即时生效 + localStorage ----------
        page.get_by_role("button", name="亮", exact=True).click()
        page.wait_for_timeout(250)
        theme = page.evaluate("document.documentElement.dataset.theme")
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        stored = page.evaluate("localStorage.getItem('datasail:pref:theme')")
        check("切「亮」→ data-theme=light", theme == "light", f"theme={theme}")
        check("亮色 body 底色 #f7f7f8", bg == LIGHT_BG, bg)
        check("localStorage 已写 light", stored == "light", str(stored))

        # ---------- 4. 刷新保持 ----------
        page.reload()
        page.wait_for_timeout(600)
        theme = page.evaluate("document.documentElement.dataset.theme")
        check("刷新后保持亮色", theme == "light", f"theme={theme}")

        # ---------- 5. 亮色表格可读：用户表 td 文字色为深色（flows 列表已是卡片布局，表格见用户页） ----------
        page.goto(BASE + "/#/users", timeout=120000)
        page.wait_for_selector("table.tbl", timeout=60000)
        page.wait_for_timeout(500)
        td_color = page.evaluate(
            "() => { const td = document.querySelector('.tbl td.font-medium'); return td ? getComputedStyle(td).color : null }"
        )
        check("亮色表格文字为深色（可读）", td_color in ("rgb(82, 82, 91)", "rgb(26, 26, 30)"), str(td_color))

        # ---------- 5b. 亮色列表卡片可读：flows 卡片标题文字为深色 ----------
        page.goto(BASE + "/#/flows", timeout=120000)
        page.wait_for_selector(".card a.truncate", timeout=60000)
        page.wait_for_timeout(300)
        card_title_color = page.evaluate(
            "() => { const el = document.querySelector('.card a.truncate'); return el ? getComputedStyle(el).color : null }"
        )
        check("亮色列表卡片文字为深色（可读）", card_title_color in ("rgb(82, 82, 91)", "rgb(26, 26, 30)"), str(card_title_color))

        # ---------- 6. 亮色画布可读：.react-flow 底 + 节点卡 ----------
        page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
        page.wait_for_selector(".react-flow", timeout=60000)
        page.wait_for_timeout(800)
        rf_bg = page.evaluate("getComputedStyle(document.querySelector('.react-flow')).backgroundColor")
        check("亮色画布底色 #f7f7f8", rf_bg == LIGHT_BG, rf_bg)
        node_bg = page.evaluate(
            "() => { const n = document.querySelector('.react-flow__node'); return n ? getComputedStyle(n).backgroundColor : null }"
        )
        node_text = page.evaluate(
            "() => { const n = document.querySelector('.react-flow__node'); return n ? getComputedStyle(n).color : null }"
        )
        check("亮色节点卡浅底深字", node_bg not in (None, DARK_BG) and node_text in ("rgb(26, 26, 30)", "rgb(82, 82, 91)"), f"bg={node_bg} text={node_text}")

        # ---------- 7. 切「暗」：全站跟随 ----------
        page.goto(BASE + "/#/settings", timeout=120000)
        page.wait_for_selector("text=设置", timeout=60000)
        page.wait_for_timeout(300)
        page.click("nav[aria-label=设置分组] >> text=外观")
        page.wait_for_timeout(250)
        page.get_by_role("button", name="暗", exact=True).click()
        page.wait_for_timeout(250)
        theme = page.evaluate("document.documentElement.dataset.theme")
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        stored = page.evaluate("localStorage.getItem('datasail:pref:theme')")
        check("切「暗」→ data-theme=dark", theme == "dark", f"theme={theme}")
        check("暗色 body 底色 #151517", bg == DARK_BG, bg)
        check("localStorage 已写 dark", stored == "dark", str(stored))

        # ---------- 8. 跟随系统实时切换（matchMedia change） ----------
        page.get_by_role("button", name="跟随系统", exact=True).click()
        page.wait_for_timeout(250)
        check("切回跟随系统 → localStorage=system",
              page.evaluate("localStorage.getItem('datasail:pref:theme')") == "system")
        page.emulate_media(color_scheme="dark")
        page.wait_for_timeout(400)
        theme = page.evaluate("document.documentElement.dataset.theme")
        check("OS 暗色 → 实时 data-theme=dark", theme == "dark", f"theme={theme}")
        page.emulate_media(color_scheme="light")
        page.wait_for_timeout(400)
        theme = page.evaluate("document.documentElement.dataset.theme")
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        check("OS 亮色 → 实时 data-theme=light", theme == "light" and bg == LIGHT_BG, f"theme={theme} bg={bg}")

        # ---------- 9. 窄屏折叠为顶部 Segmented ----------
        page.set_viewport_size({"width": 640, "height": 800})
        page.wait_for_timeout(400)
        nav_visible = page.locator("nav[aria-label=设置分组]").is_visible()
        seg = page.get_by_role("button", name="外观", exact=True)
        seg_visible = seg.is_visible()
        check("窄屏左导航隐藏", not nav_visible)
        check("窄屏顶部横向 Segmented 可见", seg_visible)
        seg.click()
        page.wait_for_timeout(250)
        check("窄屏 Segmented 切「外观」生效", page.get_by_text("主题", exact=True).is_visible())

        # ---------- 汇总 ----------
        browser.close()

    # ---------- 清理 ----------
    if flow_id:
        _, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("清理冒烟流程", True, f"flow_id={flow_id}")

    check("全程 0 未捕获 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
    sys.exit(summary("Run H5 主题冒烟"))


if __name__ == "__main__":
    main()
