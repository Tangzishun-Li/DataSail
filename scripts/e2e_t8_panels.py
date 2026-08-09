#!/usr/bin/env python3
"""UI-T8 E2E 冒烟：节点库 + 属性面板现代化（NodePalette + PropertyPanel）

覆盖：
1) 登录并进入编辑器；
2) 节点库渲染：分组标题 + 计数徽章 + 卡片条目（圆角 10px）；
3) 搜索框过滤；
4) 点击添加节点入画布；
5) HTML5 拖拽节点入画布（拖拽后画布节点数 +1，源卡片恢复不透明）；
6) 依次选中 sql_source / transform / branch / output 节点，断言属性面板分区
   （基本信息/节点配置/Section 折叠头/对应编辑器）渲染正常、无 JS 错误；
7) 空态（未选中）提示渲染；
8) 分区折叠交互 + 面板淡入动画类；
9) 截图 docs/screenshots/t8-panels/：节点库展开态 / 空态 / 属性面板 SQL 配置态。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_t8_panels.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
SHOTS = "/Users/litz/codespace/DataSail/docs/screenshots/t8-panels"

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
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        print(f"  WARN api {method} {path} -> {e.code}: {e.read().decode()[:200]}")
        raise


def main():
    stamp = str(int(time.time()))
    name0 = f"T8面板冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        # ============ 1. 造临时流程（含 4 种待验节点）并进入编辑器 ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        dsl = {
            "nodes": [
                {"id": "n_start", "type": "start", "label": "开始", "position": {"x": 80, "y": 200}, "config": {"params": []}},
                {"id": "n_sql", "type": "sql_source", "label": "数据查询", "position": {"x": 340, "y": 200}, "config": {"datasource_id": None, "sql": "SELECT * FROM orders", "params": {}, "cache_ttl": 0}},
                {"id": "n_tr", "type": "transform", "label": "数据转换", "position": {"x": 600, "y": 200}, "config": {"operation": "filter", "rules": [{"expr": "status == 'PAID'"}]}},
                {"id": "n_branch", "type": "branch", "label": "条件分支", "position": {"x": 80, "y": 440}, "config": {"condition": "total > 100"}},
                {"id": "n_out", "type": "output", "label": "输出", "position": {"x": 340, "y": 440}, "config": {"fields": []}},
            ],
            "edges": [],
        }
        f = api("/api/flows", "POST", {"name": name0, "description": "", "dsl": dsl}, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        try:
            page.goto(BASE + f"/#/flows/{fid}")
            page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
            palette = page.locator('[data-testid="node-palette"]')

            # ============ 2. 节点库：分组 + 计数徽章 + 卡片条目 ============
            cat_texts = page.evaluate(
                """() => Array.from(document.querySelectorAll('[data-testid="node-palette"] span'))
                    .filter(d => /^(输入|处理|输出)$/.test(d.textContent?.trim()||''))
                    .map(d => d.textContent.trim())"""
            )
            check("节点库含 输入/处理/输出 三组标题", {"输入", "处理", "输出"} <= set(cat_texts), str(cat_texts))
            # 计数徽章：组标题行内的小数字徽章（≥3 组各一个）
            badges = page.evaluate(
                """() => Array.from(document.querySelectorAll('[data-testid="node-palette"] span'))
                    .filter(s => /^\\d+$/.test(s.textContent?.trim()||''))
                    .map(s => Number(s.textContent.trim()))"""
            )
            n_items = page.locator('[data-testid="node-palette"] [data-node-type]').count()
            check("节点库条目数 = 16（全量声明）", n_items == 16, f"实际 {n_items}")
            check("计数徽章存在且非空", len(badges) >= 3, f"{badges}")
            # 卡片化：条目有圆角 10px（--radius-md）与 hover 上浮
            radius = page.evaluate(
                """() => { const el = document.querySelector('[data-testid="node-palette"] [data-node-type]'); return el ? getComputedStyle(el).borderRadius : '' }"""
            )
            check("节点条目圆角 = 10px（T1 令牌）", radius in ("10px", "0.625rem"), radius)

            # 搜索框聚焦光环：focus 后出现 accent 阴影
            page.fill('[data-testid="node-palette"] input[placeholder="搜索节点…"]', "数据查询")
            page.wait_for_timeout(250)
            filtered = page.locator('[data-testid="node-palette"] [data-node-type]').count()
            check("搜索过滤生效（数据查询 → 1 条）", filtered == 1, f"实际 {filtered}")
            page.fill('[data-testid="node-palette"] input[placeholder="搜索节点…"]', "")
            page.wait_for_timeout(200)

            # 展开态截图（含分组 + 徽章 + 底部提示）
            page.screenshot(path=f"{SHOTS}/t8_1_palette.png")

            # ============ 3. 点击添加 + 拖拽添加 ============
            n_before = page.locator(".react-flow__node").count()
            palette.locator('[data-node-type="start"]').click()
            page.wait_for_timeout(400)
            n_after_click = page.locator(".react-flow__node").count()
            check("点击节点 → 画布 +1", n_after_click == n_before + 1, f"{n_before} -> {n_after_click}")

            # 拖拽：源卡片半透明（dragging 状态）→ 落到画布
            # 注：Playwright drag_to 的命中测试与 React Flow 拖拽偶发互斥，改用原生鼠标序列
            src = palette.locator('[data-node-type="constant"]')
            sb = src.bounding_box()
            page.mouse.move(sb["x"] + sb["width"] / 2, sb["y"] + sb["height"] / 2)
            page.mouse.down()
            page.wait_for_timeout(150)
            page.mouse.move(700, 420, steps=10)
            page.wait_for_timeout(150)
            page.mouse.up()
            page.wait_for_timeout(500)
            n_after_drag = page.locator(".react-flow__node").count()
            check("拖拽节点入画布 → 再 +1", n_after_drag == n_after_click + 1, f"{n_after_click} -> {n_after_drag}")
            check("拖拽结束源卡片恢复不透明", palette.locator('[data-node-type="constant"]').evaluate("el => getComputedStyle(el).opacity") == "1")

            # ============ 4. 空态（未选中） ============
            page.keyboard.press("Escape")
            page.locator(".react-flow__pane").first.click(position={"x": 30, "y": 30})
            page.wait_for_timeout(300)
            empty = page.get_by_text("未选中节点或连线").count()
            check("空态提示渲染", empty == 1)
            page.screenshot(path=f"{SHOTS}/t8_2_empty.png")

            # ============ 5. 依次选中 4 类节点，检查面板分区 ============
            def select_node(label: str, nid: str):
                # 事件总线选中（P1-2 反向联动同款）：画布选中 + 居中，比模拟点击稳定
                page.evaluate(f"window.dispatchEvent(new CustomEvent('datasail:select-node', {{ detail: {{ id: '{nid}' }} }}))")
                page.wait_for_timeout(450)

            def panel_ok():
                # 分区小节头（左侧色条 + 标题 + aria-expanded）：基本信息 / 节点配置
                ok1 = page.get_by_text("基本信息", exact=False).count() >= 1
                ok2 = page.get_by_text("节点配置", exact=False).count() >= 1
                ok3 = page.locator('button[aria-expanded]').count() >= 2
                ok4 = page.locator('button[aria-expanded="true"]').count() >= 1
                return ok1 and ok2 and ok3 and ok4

            select_node("数据查询", "n_sql")
            check("sql_source 面板渲染（SQL 编辑器 + 分区）", page.locator('[data-testid="sql-editor"]').count() == 1 and panel_ok())
            page.screenshot(path=f"{SHOTS}/t8_3_panel_sql.png")

            select_node("数据转换", "n_tr")
            check("transform 面板渲染（操作下拉）", page.get_by_text("操作", exact=False).count() >= 1 and panel_ok())

            select_node("条件分支", "n_branch")
            check("branch 面板渲染（条件表达式）", page.get_by_text("条件表达式", exact=False).count() >= 1 and panel_ok())

            select_node("输出", "n_out")
            check("output 面板渲染（输出字段）", page.get_by_text("输出字段", exact=False).count() >= 1 and panel_ok())

            # 折叠动画：点击分区头 → aria-expanded 翻转
            header = page.locator('button[aria-expanded="true"]').first
            header.click(force=True)
            page.wait_for_timeout(250)
            check("分区可折叠（150ms 动画后收起）", page.locator('button[aria-expanded="false"]').count() >= 1)

            # 切节点淡入：key=node.id 重挂载（ds-fade-in 类存在）
            has_fade = page.evaluate(
                """() => !!document.querySelector('.ds-fade-in') || !!document.querySelector('[class*="fade-in"]')"""
            )
            check("面板内容含淡入动画类", has_fade)

        finally:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
                print(f"  INFO 已删除临时流程 id={fid}")
            except Exception as e:
                print(f"  WARN 清理失败: {e}")

        # ============ 6. JS 错误 ============
        time.sleep(1)
        check("全程 0 JS console error", len(js_errors) == 0, f"{len(js_errors)} 条: {js_errors[:3]}")
        check("全程 0 pageerror", len(page_errors) == 0, f"{len(page_errors)} 条: {page_errors[:3]}")

        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    for n in failed:
        print(f"  FAILED: {n}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
