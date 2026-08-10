#!/usr/bin/env python3
"""H1 全局 ⌘K 命令面板冒烟（AFFiNE 借鉴落地验证）。

覆盖（验收标准）：
1) ⌘K 从任意页面唤起面板，焦点自动落入输入框，右侧 kbd 提示可见；
2) 输入即过滤（导航「监控」→ Enter 直达 /#/monitor；「设置」→ /#/settings）；
3) 命令执行可达：「新建流程」→ /flows?new=1 打开新建弹窗；
4) 编辑器内：节点搜索段出现（含流程名标题），输入节点名 → Enter 定位（节点 selected）；
5) 编辑器内命令：「适应画布」→ 执行不报错（fit-view 事件生效，视口变化）；
6) ⌘K 与 F2/Ctrl+F 互斥：Ctrl+F 节点搜索开启期间 ⌘K 不弹面板；面板开启期间 Ctrl+F 不弹搜索；
7) Escape 关闭面板；
8) 全程 0 JS error；结束清理（删除冒烟流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH1_palette.py [base_url] [api_url]
前置: 后端(8011) + 前端(5175) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5175"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def type_and_enter(page, text: str):
    """输入即过滤是响应式的：fill 后等一帧再 Enter，避免 Enter 打在旧列表上执行错项。"""
    page.fill('[data-testid="cmd-palette-input"]', text)
    page.wait_for_timeout(200)
    page.keyboard.press("Enter")


def open_palette(page):
    """⌘K 唤起并等焦点落入输入框（40ms 聚焦定时器，慢载下防竞态）。"""
    page.keyboard.press("Meta+k")
    page.wait_for_selector('[data-testid="cmd-palette-input"]', timeout=8000)
    page.wait_for_function(
        "document.activeElement === document.querySelector('[data-testid=cmd-palette-input]')",
        timeout=5000,
    )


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


def main():
    stamp = str(int(time.time()))
    flow_name = f"H1冒烟-命令面板-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        # 并发构建负载高：首屏模块转换慢，统一放宽超时
        page.set_default_timeout(60000)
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

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login", timeout=120000)
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=15000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))
        # 等 Layout 挂载（⌘K 全局监听在 Layout 内注册），避免登录后立刻按键被竞态吞掉
        page.wait_for_selector('[data-testid="dashboard-page"]', timeout=10000)
        page.wait_for_timeout(400)

        # ============ 1. 任意页面 ⌘K 唤起 + 焦点自动落入 + kbd 提示 ============
        open_palette(page)
        focused = page.evaluate(
            "document.activeElement === document.querySelector('[data-testid=cmd-palette-input]')"
        )
        check("⌘K 唤起面板且焦点自动落入输入框", focused)
        kbd_count = page.locator('[data-testid="cmd-palette-input"] ~ kbd').count()
        check("搜索行右侧有 ⌘K kbd 提示", kbd_count == 1)
        # 底部操作提示 kbd（↑↓/↵/Esc）
        foot_kbd = page.locator("kbd", has_text="Esc").count()
        check("底部快捷键提示（Esc 等 kbd）可见", foot_kbd >= 1)
        # 导航段含 NAV 项（工作台/流程/监控/设置…）
        labels = page.locator('[data-testid="cmd-palette-item"]').all_inner_texts()
        joined = " ".join(labels)
        check(
            "面板含导航段（工作台/流程/监控/设置）",
            all(x in joined for x in ["工作台", "流程", "监控", "设置"]),
            f"{len(labels)} 项",
        )

        # ============ 2. 输入即过滤 + Enter 导航可达目标页 ============
        page.fill('[data-testid="cmd-palette-input"]', "监控")
        page.wait_for_timeout(200)
        items = page.locator('[data-testid="cmd-palette-item"]').all_inner_texts()
        check("输入「监控」即过滤（仅剩目标项）", len(items) == 1 and "监控" in items[0], str(items))
        page.keyboard.press("Enter")
        page.wait_for_url("**/#/monitor", timeout=8000)
        check("Enter 执行导航 → 到达 /#/monitor", page.url.endswith("#/monitor"))
        check("执行后面板已关闭", page.locator('[data-testid="cmd-palette-input"]').count() == 0)

        # ============ 3. 设置导航 + 新建流程命令（路由映射） ============
        open_palette(page)
        type_and_enter(page, "设置")
        page.wait_for_url("**/#/settings", timeout=8000)
        check("⌘K 输入「设置」Enter → /#/settings", page.url.endswith("#/settings"))

        open_palette(page)
        type_and_enter(page, "新建流程")
        page.wait_for_url("**/#/flows", timeout=8000)
        new_modal = page.locator("#create-flow-name")
        new_modal.wait_for(timeout=8000)
        check(
            "「新建流程」命令 → /flows?new=1 自动弹新建弹窗",
            page.url.endswith("#/flows") and new_modal.is_visible(),
            page.url,
        )
        # 关掉新建弹窗（Escape），不污染后续断言
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

        # ============ 4. 编辑器内：节点搜索段 + 定位 + 命令 ============
        dsl = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "订单查询", "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}}},
                {"id": "n3", "type": "transform", "label": "月度聚合", "config": {}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
        }
        status, flow = api("/api/flows", "POST", {"name": flow_name, "description": "H1 冒烟", "dsl": dsl}, token)
        check("API 创建冒烟流程", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]

        page.goto(BASE + f"/#/flows/{flow_id}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(800)

        # ⌘K → 节点段（标题含流程名）+ 节点条目
        open_palette(page)
        header = page.locator("text=" + f"节点 · {flow_name}").count()
        check("编辑器内 ⌘K 面板出现「节点 · 流程名」分组", header == 1)
        node_items = page.locator('[data-testid="cmd-palette-item"]').all_inner_texts()
        check(
            "节点条目含流程内节点（开始/订单查询/月度聚合）",
            all(x in " ".join(node_items) for x in ["开始", "订单查询", "月度聚合"]),
        )
        # 输入节点名过滤 → Enter 定位（节点 selected）
        type_and_enter(page, "订单查询")
        page.wait_for_timeout(700)
        selected = page.locator(".react-flow__node.selected").count()
        check("Enter 定位节点（画布节点 selected）", selected >= 1, f"selected={selected}")
        check("定位后面板已关闭", page.locator('[data-testid="cmd-palette-input"]').count() == 0)

        # 适应画布命令：执行后视口 transform 应变化（fit-view 生效）
        vp_before = page.evaluate(
            "document.querySelector('.react-flow__viewport')?.style.transform || ''"
        )
        open_palette(page)
        type_and_enter(page, "适应画布")
        page.wait_for_timeout(800)
        vp_after = page.evaluate(
            "document.querySelector('.react-flow__viewport')?.style.transform || ''"
        )
        check("「适应画布」命令执行（视口 transform 变化）", vp_before != vp_after, f"{vp_before} → {vp_after}")
        check("适应画布后面板已关闭", page.locator('[data-testid="cmd-palette-input"]').count() == 0)

        # ============ 5. ⌘K 与 F2/Ctrl+F 互斥 ============
        # 5a. Ctrl+F 开启节点搜索 → ⌘K 不弹面板
        page.keyboard.press("Control+f")
        page.wait_for_selector("input[placeholder*='数据源']", timeout=6000)
        search_input = page.locator("input[placeholder*='数据源']").first
        check("Ctrl+F 开启画布节点搜索浮层", search_input.is_visible())
        page.keyboard.press("Meta+k")
        page.wait_for_timeout(500)
        check("节点搜索开启期间 ⌘K 不弹命令面板（互斥）", page.locator('[data-testid="cmd-palette-input"]').count() == 0)
        # Esc 关闭节点搜索
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        check("Escape 关闭节点搜索浮层", not search_input.is_visible())

        # 5b. 命令面板开启期间 Ctrl+F 不弹节点搜索（焦点在面板输入框，INPUT 守卫让位）
        open_palette(page)
        page.keyboard.press("Control+f")
        page.wait_for_timeout(500)
        check("命令面板开启期间 Ctrl+F 不弹节点搜索（互斥）", page.locator("input[placeholder*='数据源']").count() == 0)

        # ============ 6. Escape 关闭面板 + ↑↓ 选择 ============
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        check("Escape 关闭命令面板", page.locator('[data-testid="cmd-palette-input"]').count() == 0)

        open_palette(page)
        first_label = page.locator('[data-testid="cmd-palette-item"][data-active="true"]').first.inner_text()
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(150)
        second_label = page.locator('[data-testid="cmd-palette-item"][data-active="true"]').first.inner_text()
        check("↑↓ 键盘选择移动高亮", first_label != second_label, f"{first_label} → {second_label}")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

        # 发布命令在编辑器内可见（占位命令「切换明暗主题」全局可见）
        open_palette(page)
        # 只过滤不断言执行（Enter 会真的发布当前流程）
        page.fill('[data-testid="cmd-palette-input"]', "发布")
        page.wait_for_timeout(200)
        pub = page.locator('[data-testid="cmd-palette-item"]').all_inner_texts()
        check("编辑器内命令「发布当前流程」可见", any("发布" in x for x in pub), str(pub))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ============ 7. 清理 + JS error 断言 ============
        status, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("清理：删除冒烟流程", status == 204, f"status={status}")

        check("全程 0 页面 JS 异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))

        browser.close()

    print(f"\nH1 命令面板冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", "; ".join(failed))
        sys.exit(1)
    print("ALL GREEN")


if __name__ == "__main__":
    main()
