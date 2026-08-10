#!/usr/bin/env python3
"""H4 画布体验小件批冒烟（首次提示 / 空格平移 / 缩放收起 / 背景三档）。

验收覆盖：
1) 首次进入（localStorage 无 ds_canvas_hint_seen）→ 缩放控件上方提示气泡（滚轮缩放·中/右键拖动平移·
   Ctrl+滚轮缩放·双击节点聚焦 + 不再提示勾选），7s 自动消失；未勾选时刷新再现；勾选后刷新不再出现；
2) 按住 Space + 左键拖拽空白 → 画布平移（viewport transform 变化）；无 Space 左键拖拽 → 框选（selection
   box 出现）且 viewport 不动（与 selectionOnDrag 不冲突）；
3) 缩放控件自动收起（默认开）：鼠标离开 2s 收成百分比圆钮、悬停展开；prefs 关闭后不再收起；
4) 画布背景三档：点阵（默认，1 层圆点 Background）/ 网格（2 层：细线 + 圆点）/ 无（0 层），
   prefs 持久化刷新生效；
5) 设置页 S1：缩放控件自动收起 Toggle + 画布背景 Segmented 可切换并写入 localStorage；
6) 全程 0 JS error；结束清理冒烟流程。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH4_canvas.py [base_url] [api_url]
前置: 后端(8011) + 前端(vite 5177, VITE_PROXY_TARGET=http://127.0.0.1:8011) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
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


def count_bg(page) -> tuple[int, int]:
    """返回 (点阵层数, 网格线层数)。
    React Flow v12 的 Background 忽略 id prop（pattern id 自动生成 pattern-<rfId>），
    每个 Background 渲染一个 svg.react-flow__background；pattern 内 circle=点阵 / path=网格线。"""
    dots = lines = 0
    for bg in page.locator("svg.react-flow__background").all():
        if bg.locator("pattern circle").count():
            dots += 1
        elif bg.locator("pattern path").count():
            lines += 1
    return dots, lines


def wait_bg(page, d: int, l: int):
    """等待背景层数稳定为 (d 点阵, l 网格线)（页面重载后 React Flow 渲染背景是异步的）"""
    page.wait_for_function(
        """([d, l]) => {
            let dots = 0, lines = 0;
            document.querySelectorAll('svg.react-flow__background').forEach(bg => {
                if (bg.querySelector('pattern circle')) dots++;
                else if (bg.querySelector('pattern path')) lines++;
            });
            return dots === d && lines === l;
        }""",
        arg=[d, l],
        timeout=15000,
    )


def blank_point(page):
    """返回画布内、不在任何节点矩形内的屏幕坐标（框选/平移拖拽起点不能落在节点上）"""
    rects = [n.bounding_box() for n in page.locator(".react-flow__node").all() if n.bounding_box()]
    for y in (300, 260, 340, 220, 380, 420, 600):
        for x in (500, 420, 580, 360, 640, 460, 700, 800):
            if not any(r and r["x"] <= x <= r["x"] + r["width"] and r["y"] <= y <= r["y"] + r["height"] for r in rects):
                return (x, y)
    return (450, 300)


def main():
    stamp = str(int(time.time()))
    flow_name = f"H4画布冒烟-{stamp}"
    base_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n3"}],
    }

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        # 机器高负载（多 worker 并行 tsc/vite）时交互极慢：全局放宽等待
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
            # 高负载下 vite 冷编译极慢：domcontentloaded 即可（SPA 就绪由后续 selector 等待保证），
            # 首次失败（optimizer 未就绪）重试一次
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
            # 清理本脚本此前失败运行遗留的 H4 冒烟流程
            try:
                status, lst = api("/api/flows", token=token)
                if status == 200:
                    for f in lst:
                        if f.get("name", "").startswith("H4画布冒烟"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()  # 建新流程前清掉失败运行的遗留

        status, flow = api("/api/flows", "POST",
                           {"name": flow_name, "description": "H4 冒烟", "dsl": base_dsl}, token)
        check("API 创建冒烟流程成功", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]
        editor_url = f"{BASE}/#/flows/{flow_id}"

        # ============ 1. 首次进入操作提示 ============
        # 全新 localStorage（登录 token 保留，其余清空）
        page.evaluate("(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t) }", token)
        goto(editor_url)
        hint = page.locator("text=不再提示")
        hint.wait_for(timeout=90000)
        # 提示气泡根节点用 data-testid 定位（.ds-pop 同时挂在缩放控件容器上，DOM 顺序在其前）
        hint_box = page.locator('[data-testid="ds-first-run-hint"]')
        bubble_text = hint_box.inner_text()
        check("首次进入出现提示气泡", "滚轮缩放" in bubble_text and "中/右键拖动平移" in bubble_text
              and "Ctrl+滚轮缩放" in bubble_text and "双击节点聚焦" in bubble_text, bubble_text[:60].replace("\n", " "))
        check("气泡含「不再提示」勾选", page.locator('input[type=checkbox][aria-label="不再提示"]').count() == 1)
        hint_cls = hint_box.get_attribute("class") or ""
        check("气泡位于缩放控件上方（bottom-56 不遮挡）", "bottom-56" in hint_cls)

        # 7s 自动消失（不持久化）
        hint.wait_for(state="detached", timeout=12000)
        check("7 秒后气泡自动消失", True)
        seen = page.evaluate("localStorage.getItem('ds_canvas_hint_seen')")
        check("自动消失未写 ds_canvas_hint_seen", seen is None, str(seen))

        # 未勾选 → 刷新再次出现
        page.reload()
        hint.wait_for(timeout=15000)
        check("未勾选时刷新后再次出现", True)

        # 勾选「不再提示」→ 消失且持久化
        page.locator("text=不再提示").click()
        hint.wait_for(state="detached", timeout=5000)
        seen = page.evaluate("localStorage.getItem('ds_canvas_hint_seen')")
        check("勾选后写入 ds_canvas_hint_seen", seen == "1", str(seen))
        page.reload()
        page.wait_for_selector(".react-flow__pane", timeout=15000)
        page.wait_for_timeout(1200)
        check("勾选后刷新不再出现", page.locator("text=不再提示").count() == 0)

        # ============ 2. 画布背景三档 ============
        # 默认（未设置）= 点阵：1 层 dots
        d, l = count_bg(page)
        check("默认背景 = 点阵（1 层 dots）", d == 1 and l == 0, f"dots={d} lines={l}")
        # 网格 = 原双层
        page.evaluate("localStorage.setItem('datasail:pref:canvas_bg', 'grid')")
        page.reload()
        wait_bg(page, 1, 1)
        d, l = count_bg(page)
        check("网格档 = 双层（lines + dots）", d == 1 and l == 1, f"dots={d} lines={l}")
        # 无 = 0 层
        page.evaluate("localStorage.setItem('datasail:pref:canvas_bg', 'none')")
        page.reload()
        wait_bg(page, 0, 0)
        d, l = count_bg(page)
        check("无档 = 0 层背景", d == 0 and l == 0, f"dots={d} lines={l}")
        # 恢复点阵
        page.evaluate("localStorage.setItem('datasail:pref:canvas_bg', 'dots')")
        page.reload()
        wait_bg(page, 1, 0)
        d, l = count_bg(page)
        check("恢复点阵档生效", d == 1 and l == 0, f"dots={d} lines={l}")

        # ============ 3. 缩放控件自动收起 ============
        # 默认开（pref 未设置）——完整控件在，鼠标离开 2s 收成圆钮
        page.wait_for_selector('[aria-label="放大"]', timeout=15000)
        check("初始缩放控件完整展开", True)
        # 先悬停到控件上触发 mouseenter，再离开才会触发 mouseleave（指针此前从未进入控件，直接移开不会收起）。
        # 用放大按钮实测中心（hint 已勾选消失，无遮挡；画布容器起点在 x=240 而非视口原点）
        bb = page.locator('[aria-label="放大"]').first.bounding_box()
        page.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
        page.wait_for_timeout(300)
        page.mouse.move(700, 500)  # 离开缩放控件
        page.wait_for_selector('[aria-label="展开缩放控件"]', timeout=5000)
        collapsed = page.locator('[aria-label="展开缩放控件"]')
        check("鼠标离开 2s 后收起为百分比圆钮",
              "rounded-full" in collapsed.get_attribute("class") and "%" in collapsed.inner_text(),
              collapsed.inner_text())
        # 悬停展开
        box = collapsed.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_selector('[aria-label="放大"]', timeout=5000)
        check("悬停圆钮展开完整控件", True)
        # 再次离开收起（验证可重复）
        page.mouse.move(700, 500)
        page.wait_for_selector('[aria-label="展开缩放控件"]', timeout=5000)
        check("再次离开 2s 再次收起", True)
        # 关闭开关（prefs=0）→ 不再收起
        page.evaluate("localStorage.setItem('datasail:pref:controls_auto_collapse', '0')")
        page.reload()
        page.wait_for_selector('[aria-label="放大"]', timeout=15000)
        page.mouse.move(700, 500)
        page.wait_for_timeout(3500)
        check("自动收起关闭后控件常驻", page.locator('[aria-label="放大"]').count() == 1
              and page.locator('[aria-label="展开缩放控件"]').count() == 0)
        # 恢复默认开
        page.evaluate("localStorage.removeItem('datasail:pref:controls_auto_collapse')")
        page.reload()
        page.wait_for_selector('[aria-label="放大"]', timeout=15000)

        # ============ 4. 空格键平移 ============
        vp = page.locator(".react-flow__viewport")
        transform_before = vp.get_attribute("style")
        sx, sy = blank_point(page)
        # 4a. 无 Space：左键拖拽空白 = 框选，viewport 不动
        page.mouse.move(sx, sy)
        page.mouse.down()
        page.mouse.move(sx + 100, sy + 70, steps=6)
        sel_box = page.locator(".react-flow__selection")
        check("无 Space 左键拖拽出现框选", sel_box.count() > 0)
        page.mouse.up()
        transform_after_sel = vp.get_attribute("style")
        check("无 Space 拖拽未平移 viewport", transform_before == transform_after_sel)
        page.keyboard.press("Escape")
        # 4b. 按住 Space：左键拖拽 = 平移，viewport 移动
        sx2, sy2 = blank_point(page)
        page.keyboard.down("Space")
        page.mouse.move(sx2, sy2)
        page.mouse.down()
        page.mouse.move(sx2 + 160, sy2 + 80, steps=8)
        page.mouse.up()
        page.keyboard.up("Space")
        page.wait_for_timeout(300)
        transform_after_pan = vp.get_attribute("style")
        check("Space+左键拖拽平移画布（transform 变化）",
              transform_before != transform_after_pan,
              f"{transform_before} -> {transform_after_pan}")

        # ============ 5. 设置页 S1 ============
        # INTEG-H5 适配：设置页左分组导航（H5 落地），原「偏好」tab 更名「默认配置」
        page.goto(BASE + "/#/settings")
        page.wait_for_selector("text=默认配置", timeout=15000)
        # 用 button 定位（text= 会命中外层容器，点击中心可能落到相邻 tab）
        page.locator("button", has_text="默认配置").first.click()
        page.wait_for_selector("text=缩放控件自动收起", timeout=10000)
        check("S1 含「缩放控件自动收起」开关", True)
        toggle = page.locator('[role="switch"]')
        # 当前应为开（前面已恢复默认）
        page.evaluate("localStorage.removeItem('datasail:pref:controls_auto_collapse')")
        page.reload()
        page.wait_for_selector("text=默认配置", timeout=15000)
        page.locator("button", has_text="默认配置").first.click()
        page.wait_for_selector('[role="switch"]', timeout=10000)
        check("自动收起开关默认开", toggle.get_attribute("aria-checked") == "true")
        toggle.click()
        page.wait_for_timeout(300)
        check("关闭开关写入 prefs=0",
              page.evaluate("localStorage.getItem('datasail:pref:controls_auto_collapse')") == "0")
        toggle.click()  # 恢复开
        page.wait_for_timeout(300)
        check("重新打开开关写入 prefs=1",
              page.evaluate("localStorage.getItem('datasail:pref:controls_auto_collapse')") == "1")

        check("S1 含「画布背景」下拉", page.locator("text=画布背景").count() >= 1)
        # 点「网格」→ prefs=grid
        page.locator("button:has-text('网格')").click()
        page.wait_for_timeout(300)
        check("画布背景切「网格」写入 prefs", page.evaluate("localStorage.getItem('datasail:pref:canvas_bg')") == "grid")
        # 点「无」→ prefs=none
        page.locator("button:has-text('无')").click()
        page.wait_for_timeout(300)
        check("画布背景切「无」写入 prefs", page.evaluate("localStorage.getItem('datasail:pref:canvas_bg')") == "none")
        # 恢复「点阵」
        page.locator("button:has-text('点阵')").click()
        page.wait_for_timeout(300)
        check("画布背景恢复「点阵」", page.evaluate("localStorage.getItem('datasail:pref:canvas_bg')") == "dots")

        # ============ 6. 收尾 ============
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("结束清理冒烟流程", True)
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} page={page_errors[:2]}")
        browser.close()

    print(f"\n===== H4 冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
