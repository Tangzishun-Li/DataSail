#!/usr/bin/env python3
"""Run 17 E2E 冒烟：D3 快捷键面板（Ctrl+/）+ 图标按钮 aria-label 补齐

覆盖：
1) 流程列表卡片「更多操作」按钮有 aria-label；
2) 编辑器 Ctrl+/ 打开快捷键面板，列出 自动整理/试运行/发布 等全部快捷键，Esc 关闭；
3) 节点库/属性面板收起展开按钮、缩放按钮组（放大/缩小/适应画布）均有 aria-label；
4) Ctrl+Shift+L 触发自动整理（toast）；
5) Ctrl+Enter 触发试运行（试运行结果面板出现）；
6) Ctrl+Shift+S 触发发布（版本徽标变为已发布）；
7) Ctrl+S 保存不冲突（保存 toast）；
8) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_d3.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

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
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    stamp = str(int(time.time()))
    name0 = f"D3冒烟-{stamp}"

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

        # ============ 1. 造一个临时流程 ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        try:
            # ============ 2. 流程卡片「更多操作」aria-label ============
            page.reload()
            page.wait_for_selector("text=新建流程", timeout=10000)
            page.locator(f"text={name0}").first.wait_for(timeout=10000)
            more_btns = page.locator('button[aria-label="更多操作"]')
            check("流程卡片「更多操作」有 aria-label", more_btns.count() > 0, f"count={more_btns.count()}")

            # ============ 3. 进入编辑器 ============
            page.locator(f"text={name0}").first.click()
            page.wait_for_url(f"**/#/flows/{fid}", timeout=10000)
            # 默认功能区在「运行」页：试运行/发布按钮可见，且新快捷键提示已渲染
            page.wait_for_selector("text=试运行", timeout=10000)
            check("功能区渲染 试运行/发布 快捷键提示",
                  page.locator("text=Ctrl/⌘+Enter").count() >= 1 and page.locator("text=Ctrl/⌘+Shift+S").count() >= 1)

            # ============ 4. 图标按钮 aria-label ============
            check("节点库收起/展开按钮有 aria-label",
                  page.locator('button[aria-label="收起节点库"], button[aria-label="展开节点库"]').count() >= 1)
            check("属性面板收起/展开按钮有 aria-label",
                  page.locator('button[aria-label="收起属性面板"], button[aria-label="展开属性面板"]').count() >= 1)
            check("缩放按钮组有 aria-label",
                  page.locator('button[aria-label="放大"]').count() >= 1
                  and page.locator('button[aria-label="缩小"]').count() >= 1
                  and page.locator('button[aria-label="适应画布"]').count() >= 1)

            # ============ 5. Ctrl+/ 快捷键面板 ============
            page.keyboard.press("Control+/")
            page.wait_for_selector("text=快捷键", timeout=5000)
            # 面板特有条目（与功能区文案不冲突的定位串）
            for entry in ["自动整理布局", "Ctrl/⌘ + Enter", "Ctrl/⌘ + Shift + S", "Ctrl + 滚轮", "双击空白", "节点操作"]:
                page.wait_for_selector(f"text={entry}", timeout=5000)
            check("面板列出 自动整理/试运行/发布/缩放 等全部快捷键", True)
            page.keyboard.press("Escape")
            page.wait_for_selector("text=自动整理布局", state="detached", timeout=5000)
            check("Esc 关闭快捷键面板", True)

            # ============ 6. Ctrl+Shift+L 自动整理 ============
            page.keyboard.press("Control+Shift+L")
            page.wait_for_selector("text=已按拓扑自动整理布局", timeout=8000)
            check("Ctrl+Shift+L 触发自动整理", True)

            # ============ 7. Ctrl+Enter 试运行 ============
            page.keyboard.press("Control+Enter")
            # B1 体检：单节点/无输出节点流程会先弹「体检结果」，点「忽略并继续」放行
            if page.locator("button:has-text('忽略并继续')").count() > 0:
                page.click("button:has-text('忽略并继续')")
            page.wait_for_selector("text=试运行结果", timeout=20000)
            check("Ctrl+Enter 触发试运行（结果面板出现）", True)

            # ============ 8. Ctrl+Shift+S 发布 ============
            page.keyboard.press("Control+Shift+S")
            # B1 体检：发布同样可能弹「体检结果」，点「忽略并继续发布」放行
            if page.locator("button:has-text('忽略并继续')").count() > 0:
                page.click("button:has-text('忽略并继续')")
            page.wait_for_selector("text=已发布", timeout=20000)
            check("Ctrl+Shift+S 触发发布（已发布徽标）", True)

            # ============ 9. Ctrl+S 保存（不被 Shift 分支误伤） ============
            page.keyboard.press("Control+S")
            page.wait_for_selector("text=已保存", timeout=10000)
            check("Ctrl+S 仍触发保存", True)
        finally:
            # ============ 清理 ============
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
                print(f"  INFO 已删除临时流程 id={fid}")
            except Exception as e:
                print(f"  WARN 清理失败: {e}")

        # ============ 10. JS 错误 ============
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
