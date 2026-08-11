#!/usr/bin/env python3
"""M5 E2E 冒烟：便签图标 + 节点库条目图标（少用 emoji：默认文本符号 + SVG 线性图标）

覆盖：
1) 节点库每条渲染 14px SVG 线性图标（与画布节点卡片同源，随节点类型色）；
2) 便签默认无图标（不占位）；属性面板「图标」字段：6 预设 + 自定义输入 + 清除；
3) 点预设 ★ → 画布便签左上角渲染 ★（文本符号，跨平台一致）；
4) 自定义输入 🧪 → 画布实时更新（自定义仍支持 emoji，尊重用户选择）；
5) 保存 DSL → 重进流程图标保留（前端渲染 + 后端 DSL config.icon 双重校验）；
6) 清除图标 → 画布不再渲染（无图标不占位）；
7) 全程 0 JS error / 0 pageerror；结束清理（删临时流程）。

用法:
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runM5_emoji.py [base_url] [api_url]
前置: 本分支后端（含前端代理）+ 前端 dev server 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5199"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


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
        return e.code, json.loads(e.read() or b"null")


def main():
    stamp = str(int(time.time()))
    flow_name = f"M5图标冒烟-{stamp}"
    js_errors: list[str] = []
    page_errors: list[str] = []
    fid: int | None = None

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=15000)
        # 当前版本登录后进入工作台（dashboard），显式进入流程列表
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=新建流程", timeout=15000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 节点库条目 SVG 线性图标 ============
        page.click("button:has-text('新建流程')")
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        page.locator("input[placeholder*='流程名称']").fill(flow_name)
        page.click("button:has-text('创建并打开')")
        for _ in range(20):
            if "/#/flows/" in page.url and not page.url.endswith("/#/flows"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)

        # 每条目渲染 14px SVG 线性图标：节点库内 SVG 数量 = NODE_META 条目数（16 类）
        svg_count = page.locator('[data-testid="node-palette"] [aria-hidden="true"] svg').count()
        check("节点库条目渲染 14px SVG 线性图标", svg_count >= 16, f"svg={svg_count}")
        # 节点库条目不再渲染彩色 emoji（画布 app 少用 emoji）
        palette_text = page.locator('[data-testid="node-palette"]').inner_text()
        check(
            "节点库不再出现彩色 emoji（📝/🗄️ 等）",
            "📝" not in palette_text and "🗄️" not in palette_text and "🌐" not in palette_text,
        )
        note_item = page.locator('[data-node-type="note"]').first
        check(
            "便签条目带 SVG 图标（非 emoji）",
            note_item.locator('svg').count() >= 1,
            note_item.inner_text()[:30],
        )

        # ============ 2. 便签默认无图标 + 属性面板设预设 ★ ============
        page.click('[data-node-type="note"]')
        page.wait_for_selector(".react-flow__node", timeout=5000)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        check("便签默认无图标（不占位）", note_card.locator('[data-testid="note-card-icon"]').count() == 0)

        page.locator(".react-flow__node", has_text="便签").first.click(force=True)
        page.wait_for_selector("text=便签内容", timeout=5000)
        page.wait_for_selector('[data-testid="note-icon-input"]', timeout=5000)
        preset_count = page.locator('[data-note-icon]').count()
        check("属性面板图标字段 6 个文本符号预设", preset_count == 6, f"presets={preset_count}")

        page.click('[data-note-icon="★"]')
        page.wait_for_timeout(300)
        icon_el = note_card.locator('[data-testid="note-card-icon"]').first
        check("点预设 ★ → 画布左上角渲染符号", icon_el.count() == 1 and "★" in icon_el.inner_text())

        # ============ 3. 自定义输入 🧪（少用 emoji ≠ 禁用：自定义仍支持） ============
        page.fill('[data-testid="note-icon-input"]', "🧪")
        page.wait_for_timeout(300)
        icon_el2 = note_card.locator('[data-testid="note-card-icon"]').first
        check("自定义输入 🧪 → 画布实时更新", "🧪" in icon_el2.inner_text())
        # 面板输入框回显
        check("面板输入框回显 🧪", page.input_value('[data-testid="note-icon-input"]') == "🧪")

        # ============ 4. 保存并重进验证持久化 ============
        page.click("button:has-text('文件')")
        page.wait_for_timeout(200)
        page.click("button[title*='保存']")
        page.wait_for_timeout(1500)
        page.click("button[title='返回流程列表']")
        page.wait_for_selector("button:has-text('新建流程')", timeout=8000)
        page.click(f"text={flow_name}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(800)
        note_card2 = page.locator(".react-flow__node", has_text="便签").first
        icon_el3 = note_card2.locator('[data-testid="note-card-icon"]').first
        check("重进流程图标保留（画布渲染 🧪）", icon_el3.count() == 1 and "🧪" in icon_el3.inner_text())

        # 后端 DSL 校验：config.icon 随 DSL 持久化
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if f["name"] == flow_name:
                fid = f["id"]
                break
        check("API 拿到流程 id", bool(fid), f"id={fid}")
        code, dsl = api(f"/api/flows/{fid}/dsl", token=token)
        note_cfg = next((n.get("config", {}) for n in dsl.get("nodes", []) if n.get("type") == "note"), {})
        check("DSL config.icon 持久化为 🧪", code == 200 and note_cfg.get("icon") == "🧪", f"icon={note_cfg.get('icon')!r}")

        # ============ 5. 清除图标 → 无图标不占位 ============
        page.locator(".react-flow__node", has_text="便签").first.click(force=True)
        page.wait_for_selector('[data-testid="note-icon-input"]', timeout=5000)
        page.click("button:has-text('清除')")
        page.wait_for_timeout(300)
        check("清除图标 → 画布不再渲染（不占位）", note_card2.locator('[data-testid="note-card-icon"]').count() == 0)
        check("清除后卡片仍正常渲染", note_card2.count() >= 1 and "便签" in note_card2.inner_text())

        # ============ 6. 收尾 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        if fid:
            code, _ = api(f"/api/flows/{fid}", "DELETE", token=token)
            check("清理临时流程", code in (200, 204), f"code={code}")

        browser.close()

    print(f"\n===== M5 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
