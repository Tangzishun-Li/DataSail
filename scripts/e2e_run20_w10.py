#!/usr/bin/env python3
"""Run 20 E2E 冒烟：W10 错误边界——组件崩溃不白屏

两种模式（配合 FlowsPage/FlowEditorPage 内的 w10crash 冒烟注入，验证后还原）：

crash 模式（注入已就位）：
  1) /#/flows?w10crash → 兜底 UI：页面出现异常 + 开发模式错误摘要 + 刷新重试 + 返回流程列表；
  2) 顶栏导航仍可用（数据源/退出登录可见）→ 点击「数据源」正常渲染（resetKey 边界复位）；
  3) 画布编辑器 /#/flows/{id}?w10crash → 兜底 UI + 顶栏仍在（编辑器崩溃不影响导航栏）；
  4) 点击「返回流程列表」→ /#/flows 正常渲染；
  5) 点击「刷新重试」→ reload 后兜底 UI 再次出现；
  6) console 留有 [ErrorBoundary] 记录（componentDidCatch 留痕）。

normal 模式（注入已还原）：各页正常渲染 + 0 console error / 0 pageerror（回归）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_w10.py crash|normal [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

MODE = sys.argv[1] if len(sys.argv) > 1 else "crash"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5186"
API = sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8026"

TITLE = "页面出现异常"
DEV_MSG = "W10 冒烟注入"
BTN_RELOAD = "刷新重试"
BTN_BACK = "返回流程列表"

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


def dsl_with(n: int) -> dict:
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 200}}
    ]
    for i in range(2, n + 1):
        nodes.append(
            {"id": f"n{i}", "type": "output", "label": f"输出{i}", "config": {"fields": []}, "position": {"x": 320 * (i - 1), "y": 200}}
        )
    return {"nodes": nodes, "edges": []}


def login(page) -> str:
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.locator("input:not([type=password])").fill("admin")
    page.locator("input[type=password]").fill("admin123")
    page.click("button[type=submit], button:has-text('登录')")
    page.wait_for_url("**/#/flows", timeout=10000)
    page.wait_for_selector("text=新建流程", timeout=10000)
    check("admin 登录成功", "/#/flows" in page.url)
    return page.evaluate("localStorage.getItem('datasail_token') || ''")


def assert_fallback(page, tag: str, nav_ok: bool):
    page.wait_for_selector(f"text={TITLE}", timeout=10000)
    check(f"{tag}: 兜底标题「{TITLE}」出现", page.get_by_text(TITLE).count() >= 1)
    check(f"{tag}: 开发模式错误摘要可见", page.get_by_text(DEV_MSG).count() >= 1)
    check(f"{tag}: 「刷新重试」按钮", page.get_by_role("button", name=BTN_RELOAD).count() >= 1)
    check(f"{tag}: 「返回流程列表」按钮", page.get_by_role("button", name=BTN_BACK).count() >= 1)
    if nav_ok:
        check(f"{tag}: 顶栏导航仍可用", page.get_by_role("link", name="数据源").count() >= 1 and page.get_by_role("button", name="退出登录").count() >= 1)
    else:
        check(f"{tag}: 顶栏仍在（编辑器模式）", page.get_by_text("DataSail").count() >= 1 and page.get_by_role("button", name="退出登录").count() >= 1)


def main():
    stamp = str(int(time.time()))
    name = f"W10冒烟-{stamp}"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        token = login(page)
        fid = None
        try:
            if MODE == "crash":
                # ============ 1. 页面级崩溃：流程列表页 ============
                page.goto(BASE + "/#/flows?w10crash")
                assert_fallback(page, "流程页崩溃", nav_ok=True)
                check("崩溃后不在白屏（页面有内容）", page.get_by_text(TITLE).is_visible())

                # ============ 5. 刷新重试 ============
                page.get_by_role("button", name=BTN_RELOAD).click()
                page.wait_for_load_state("load")
                page.wait_for_selector(f"text={TITLE}", timeout=10000)
                check("点击「刷新重试」后 reload，兜底 UI 再次出现", page.get_by_text(TITLE).count() >= 1)

                # ============ 2. 顶栏导航 → 数据源正常渲染（边界复位） ============
                page.get_by_role("link", name="数据源").click()
                page.wait_for_url("**/#/datasources", timeout=10000)
                # 等待边界复位后的真实页面内容（h1 数据源），而非兜底态里就存在的导航链接
                page.wait_for_selector("h1:has-text('数据源')", timeout=10000)
                check("切到「数据源」正常渲染（resetKey 复位）", page.locator("h1:has-text('数据源')").count() >= 1)
                check("兜底 UI 已消失", page.get_by_text(TITLE).count() == 0)

                # ============ 3. 画布编辑器崩溃：导航栏不受影响 ============
                f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl_with(1)}, token)
                fid = f.get("id")
                check("创建临时流程", bool(fid), f"id={fid}")
                page.goto(BASE + f"/#/flows/{fid}?w10crash")
                assert_fallback(page, "编辑器崩溃", nav_ok=False)

                # ============ 4. 返回流程列表 → 正常渲染 ============
                page.get_by_role("button", name=BTN_BACK).click()
                page.wait_for_url("**/#/flows", timeout=10000)
                page.wait_for_selector("text=新建流程", timeout=10000)
                check("「返回流程列表」→ /flows 正常渲染", page.get_by_text("新建流程").count() >= 1)

                # ============ 6. console 留痕 ============
                time.sleep(0.5)
                boundary_logs = [e for e in js_errors if "[ErrorBoundary]" in e]
                check("console 留有 [ErrorBoundary] 留痕", len(boundary_logs) >= 1, f"{len(boundary_logs)} 条")
            else:
                # ============ normal 模式回归 ============
                page.goto(BASE + "/#/flows")
                page.wait_for_selector("text=新建流程", timeout=10000)
                check("流程列表页正常渲染", page.get_by_text("新建流程").count() >= 1)
                check("无兜底 UI", page.get_by_text(TITLE).count() == 0)

                f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl_with(1)}, token)
                fid = f.get("id")
                check("创建临时流程", bool(fid), f"id={fid}")
                page.goto(BASE + f"/#/flows/{fid}")
                page.wait_for_selector(".react-flow__node", timeout=10000)
                check("画布编辑器正常渲染", page.locator(".react-flow__node").count() >= 1)
                check("编辑器无兜底 UI", page.get_by_text(TITLE).count() == 0)

                page.goto(BASE + "/#/datasources")
                page.wait_for_selector("h1:has-text('数据源')", timeout=10000)
                check("数据源页正常渲染", page.locator("h1:has-text('数据源')").count() >= 1)

                time.sleep(0.5)
                check("全程 0 JS console error", len(js_errors) == 0, f"{len(js_errors)} 条: {js_errors[:3]}")
                check("全程 0 pageerror", len(page_errors) == 0, f"{len(page_errors)} 条: {page_errors[:3]}")
        finally:
            if fid:
                try:
                    api(f"/api/flows/{fid}", "DELETE", token=token)
                    print("  INFO 已删除临时流程")
                except Exception as e:
                    print(f"  WARN 清理失败: {e}")
            browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    for n in failed:
        print(f"  FAILED: {n}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
