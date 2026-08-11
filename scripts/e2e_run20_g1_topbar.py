#!/usr/bin/env python3
"""Run20-G1 E2E 冒烟：顶栏窄窗口自适应（用户反馈：屏幕不够宽时顶栏选项文字被挤成竖排）

覆盖：
1) 960×700（桌面窗口最小宽 960）下登录，顶栏全部导航项文字单行显示（Range 实测文本行高，杜绝竖排）；
2) 导航区可横向滚动（scrollWidth > clientWidth），滚轮纵向滚动转为横向滚动（鼠标用户）；
3) 滚到末尾「审计日志」完整可见；
4) logo 与右侧操作区（设置/退出登录/用户徽标等）固定不动，不随导航滚动、不出视口；
5) 宽窗口 1440 下导航不溢出、不产生滚动；
6) 滚动后点击「审计日志」正常跳转；
7) 全程 0 JS 错误（含 0 console error）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_g1_topbar.py [base_url] [api_url]
前置: 本分支后端 + vite dev（--host 127.0.0.1）已启动，前端代理指向该后端。
"""
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5299"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8035"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    data = __import__("json").dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            raw = r.read()
            return r.status, (__import__("json").loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, __import__("json").loads(e.read() or b"null")


# 每个导航链接：文本节点渲染高度（Range 实测，>26px 即视为折行成竖排）
TEXT_H_JS = """() => {
  const links = [...document.querySelectorAll('header .ds-topnav a[href^="#/"]')]
  return links.map(a => {
    const tn = [...a.childNodes].find(n => n.nodeType === 3 && n.textContent.trim())
    if (!tn) return null
    const r = document.createRange()
    r.selectNodeContents(tn)
    return { label: tn.textContent.trim(), h: Math.round(r.getBoundingClientRect().height * 10) / 10, linkH: a.clientHeight }
  }).filter(Boolean)
}"""

NAV_METRICS_JS = """() => {
  const nav = document.querySelector('header .ds-topnav')
  if (!nav) return null
  return { scrollW: nav.scrollWidth, clientW: nav.clientWidth, scrollL: nav.scrollLeft }
}"""


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 960, "height": 700})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        try:
            # ============ 0. 登录（隔离库默认种子 admin/admin123） ============
            st, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("后端健康且种子账号可登录（API 预检）", st == 200, f"status={st}")
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=15000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            page.wait_for_selector("header .ds-topnav", timeout=15000)
            check("admin 登录成功进入工作台", "/#/dashboard" in page.url)

            # ============ 1. 960 窄窗口：全部导航项单行显示（不竖排） ============
            texts = page.evaluate(TEXT_H_JS)
            labels = [t["label"] for t in texts]
            check("顶栏导航 9 项齐全（7 常规 + 用户管理 + 审计日志）",
                  labels == ["工作台", "流程", "数据源", "API Key", "定时任务", "监控", "文档", "用户管理", "审计日志"],
                  f"labels={labels}")
            bad = [t for t in texts if t["h"] > 26]
            check("960px 下全部导航文字单行（无竖排）", not bad,
                  f"bad={bad}" if bad else f"maxH={max(t['h'] for t in texts)}")
            page.screenshot(path="/tmp/g1_960_initial.png")

            # ============ 2. 窄窗口导航区可横向滚动 + 滚轮转横向 ============
            m0 = page.evaluate(NAV_METRICS_JS)
            check("960px 下导航区出现横向溢出（可滚动）",
                  m0["scrollW"] > m0["clientW"], f"scrollW={m0['scrollW']} clientW={m0['clientW']}")

            nav_box = page.locator("header .ds-topnav").bounding_box()
            assert nav_box
            page.mouse.move(nav_box["x"] + nav_box["width"] / 2, nav_box["y"] + nav_box["height"] / 2)
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(150)
            m1 = page.evaluate(NAV_METRICS_JS)
            check("滚轮向下 → 导航横向右滚", m1["scrollL"] > m0["scrollL"],
                  f"scrollLeft {m0['scrollL']}→{m1['scrollL']}")
            page.mouse.wheel(0, -200)
            page.wait_for_timeout(150)
            m2 = page.evaluate(NAV_METRICS_JS)
            check("滚轮向上 → 导航横向左滚", m2["scrollL"] < m1["scrollL"],
                  f"scrollLeft {m1['scrollL']}→{m2['scrollL']}")

            # ============ 3. 滚到末尾：最后一项「审计日志」完整可见 ============
            page.evaluate("document.querySelector('header .ds-topnav').scrollLeft = 99999")
            page.wait_for_timeout(100)
            last = page.locator("header .ds-topnav a:has-text('审计日志')")
            lr = last.bounding_box()
            nr = nav_box
            check("滚到末尾「审计日志」完整可见（右缘不超导航区）",
                  lr is not None and lr["x"] >= nr["x"] - 1 and lr["x"] + lr["width"] <= nr["x"] + nr["width"] + 2,
                  f"last={lr and (round(lr['x']), round(lr['x'] + lr['width']))} nav={nr and (round(nr['x']), round(nr['x'] + nr['width']))}")
            texts2 = page.evaluate(TEXT_H_JS)
            bad2 = [t for t in texts2 if t["h"] > 26]
            check("滚动后导航文字仍全部单行", not bad2, f"bad={bad2}" if bad2 else "ok")
            page.screenshot(path="/tmp/g1_960_scrolled.png")

            # ============ 4. logo 与右侧操作区固定不动 ============
            logo_before = page.locator("header").locator("div").first.bounding_box()
            logout_before = page.locator("header button:has-text('退出登录')").bounding_box()
            gear_before = page.locator("header a[title='设置']").bounding_box()
            check("滚动前 logo / 设置 / 退出登录均在视口内",
                  logo_before is not None and logout_before is not None and gear_before is not None
                  and logout_before["x"] + logout_before["width"] <= 960 + 1 and gear_before["x"] >= 0,
                  f"logo={logo_before and round(logo_before['x'])} logoutRight={logout_before and round(logout_before['x'] + logout_before['width'])}")

            page.evaluate("document.querySelector('header .ds-topnav').scrollLeft = 0")
            page.wait_for_timeout(100)
            logo_after = page.locator("header").locator("div").first.bounding_box()
            logout_after = page.locator("header button:has-text('退出登录')").bounding_box()
            gear_after = page.locator("header a[title='设置']").bounding_box()
            same_pos = (
                logo_after is not None and logo_before is not None and abs(logo_after["x"] - logo_before["x"]) < 1
                and logout_after is not None and logout_before is not None
                and abs(logout_after["x"] - logout_before["x"]) < 1
                and gear_after is not None and gear_before is not None and abs(gear_after["x"] - gear_before["x"]) < 1
            )
            check("导航滚动前后 logo / 设置 / 退出登录位置不变（固定不动）", same_pos)

            # ============ 5. 滚动后点击「审计日志」正常跳转 ============
            page.evaluate("document.querySelector('header .ds-topnav').scrollLeft = 99999")
            page.wait_for_timeout(100)
            page.locator("header .ds-topnav a:has-text('审计日志')").click()
            page.wait_for_url("**/#/audit-logs", timeout=15000)
            check("滚动后点击「审计日志」跳转成功", "/#/audit-logs" in page.url)

            # ============ 6. 宽窗口：1600 无溢出；1440 末项可滚动到达 ============
            page.set_viewport_size({"width": 1600, "height": 900})
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("header .ds-topnav", timeout=15000)
            mw = page.evaluate(NAV_METRICS_JS)
            check("1600px 下导航区无横向溢出", mw["scrollW"] <= mw["clientW"],
                  f"scrollW={mw['scrollW']} clientW={mw['clientW']}")
            texts3 = page.evaluate(TEXT_H_JS)
            bad3 = [t for t in texts3 if t["h"] > 26]
            check("1600px 下全部导航文字单行", not bad3, f"bad={bad3}" if bad3 else "ok")

            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("header .ds-topnav", timeout=15000)
            texts4 = page.evaluate(TEXT_H_JS)
            bad4 = [t for t in texts4 if t["h"] > 26]
            check("1440px 下全部导航文字单行", not bad4, f"bad={bad4}" if bad4 else "ok")
            page.evaluate("document.querySelector('header .ds-topnav').scrollLeft = 99999")
            page.wait_for_timeout(100)
            lr1440 = page.locator("header .ds-topnav a:has-text('审计日志')").bounding_box()
            nr1440 = page.locator("header .ds-topnav").bounding_box()
            check("1440px 下「审计日志」可滚动到达且完整可见",
                  lr1440 is not None and nr1440 is not None
                  and lr1440["x"] + lr1440["width"] <= nr1440["x"] + nr1440["width"] + 2,
                  f"last={lr1440 and round(lr1440['x'] + lr1440['width'])} navRight={nr1440 and round(nr1440['x'] + nr1440['width'])}")
            logout = page.locator("header button:has-text('退出登录')").bounding_box()
            check("1440px 下右侧操作区完整在视口内", logout is not None and logout["x"] + logout["width"] <= 1440 + 1)

            # ============ 7. 0 JS 错误 ============
            check("全程 0 JS 错误", not js_errors and not page_errors,
                  f"console={js_errors[:3]} page={page_errors[:3]}" if js_errors or page_errors else "ok")

        finally:
            browser.close()

    print(f"\nG1 顶栏窄窗口自适应：{len(passed)} passed / {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
