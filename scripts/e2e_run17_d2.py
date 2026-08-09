#!/usr/bin/env python3
"""Run 17 E2E 冒烟：D2 全局 Skeleton 骨架屏 + 加载失败重试

覆盖：
1) 流程列表：慢网（响应延迟 1800ms）→ 卡片骨架可见 → 数据加载后骨架消失；
2) 流程列表：接口失败一次 → 统一「重试」失败态 → 点重试恢复列表；
3) 数据源列表 / API Key 列表 / 定时任务列表：慢网骨架可见；
4) 编辑器加载：慢网 → 画布骨架可见 → 节点渲染；
5) 调用记录弹窗：慢网 → 弹窗内表格骨架 → 空态文案；
6) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_d2.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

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
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    stamp = str(int(time.time()))
    name0 = f"D2冒烟-{stamp}"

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

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # 造一个临时流程（编辑器冒烟用）
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        skel = page.locator("[data-testid=skeleton]")
        err = page.locator("[data-testid=load-error]")
        retry = page.locator("[data-testid=retry-btn]")

        # 慢网：响应延迟 ms 毫秒
        def delay(ms: int):
            def handler(route):
                time.sleep(ms / 1000)
                route.continue_()
            return handler

        # ============ 1. 流程列表：慢网骨架 ============
        ctx.route("**/api/flows", delay(1800))
        page.reload()
        expect(skel.first).to_be_visible(timeout=5000)
        check("流程列表慢网时显示卡片骨架", True)
        page.screenshot(path="/tmp/d2-skeleton-flows.png")
        page.wait_for_selector("text=新建流程", timeout=10000)
        expect(skel.first).to_be_hidden(timeout=5000)
        check("数据到达后骨架消失", True)
        ctx.unroute("**/api/flows")
        page.wait_for_timeout(1200)  # 排干 StrictMode 双发 + 路由串行的迟到响应

        # ============ 2. 流程列表：失败一次 → 重试恢复 ============
        # StrictMode 双挂载会发两次列表请求：前两次都中断（失败态稳定），
        # 之后延迟放行（点重试后有骨架窗口，再恢复列表）
        calls = {"n": 0}

        def abort_first(route):
            calls["n"] += 1
            if calls["n"] <= 2:
                route.abort()
            else:
                time.sleep(1.5)
                route.continue_()

        ctx.route("**/api/flows", abort_first)
        page.reload()
        expect(err).to_be_visible(timeout=5000)
        check("列表加载失败显示统一失败态", True)
        expect(retry).to_be_visible(timeout=3000)
        check("失败态含「重试」按钮", True)
        retry.click()
        expect(skel.first).to_be_visible(timeout=5000)
        check("点击重试后重新出现骨架", True)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("重试后列表恢复", page.locator("text=新建流程").count() > 0)
        ctx.unroute("**/api/flows")
        page.wait_for_timeout(1200)

        # ============ 3. 数据源 / API Key / 定时任务：慢网骨架 ============
        ctx.route("**/api/datasources", delay(1500))
        page.goto(BASE + "/#/datasources")
        expect(skel.first).to_be_visible(timeout=5000)
        check("数据源列表慢网显示骨架", True)
        page.wait_for_selector("text=新增数据源", timeout=10000)
        expect(skel.first).to_be_hidden(timeout=5000)
        check("数据源数据到达后骨架消失", True)
        ctx.unroute("**/api/datasources")
        page.wait_for_timeout(1000)

        ctx.route("**/api/apikeys", delay(1500))
        page.goto(BASE + "/#/apikeys")
        expect(skel.first).to_be_visible(timeout=5000)
        check("API Key 列表慢网显示骨架", True)
        page.wait_for_selector("text=创建 Key", timeout=10000)
        expect(skel.first).to_be_hidden(timeout=5000)
        check("API Key 数据到达后骨架消失", True)
        ctx.unroute("**/api/apikeys")
        page.wait_for_timeout(1000)

        ctx.route("**/api/schedules", delay(1500))
        page.goto(BASE + "/#/schedules")
        expect(skel.first).to_be_visible(timeout=5000)
        check("定时任务列表慢网显示骨架", True)
        page.wait_for_selector("text=新建定时任务", timeout=10000)
        expect(skel.first).to_be_hidden(timeout=5000)
        check("定时任务数据到达后骨架消失", True)
        ctx.unroute("**/api/schedules")
        page.wait_for_timeout(1000)

        # ============ 4. 编辑器加载：画布骨架 ============
        ctx.route(lambda url: f"{API}/api/flows/{fid}/" in url, delay(1500))
        page.goto(BASE + f"/#/flows/{fid}")
        expect(skel.first).to_be_visible(timeout=5000)
        check("编辑器加载慢网显示画布骨架", True)
        page.screenshot(path="/tmp/d2-skeleton-editor.png")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        expect(skel.first).to_be_hidden(timeout=5000)
        check("编辑器数据到达后骨架消失", True)
        ctx.unroute(lambda url: f"{API}/api/flows/{fid}/" in url)
        page.wait_for_timeout(1000)

        # ============ 5. 调用记录弹窗：表格骨架 ============
        ctx.route("**/api/runs*", delay(1200))
        page.click("button:has-text('调用记录')")
        page.locator(".ds-modal-in").wait_for(timeout=5000)
        expect(skel.first).to_be_visible(timeout=5000)
        check("调用记录弹窗慢网显示表格骨架", True)
        page.wait_for_selector("text=暂无调用记录", timeout=10000)
        expect(skel.first).to_be_hidden(timeout=5000)
        check("调用记录加载后骨架消失", True)
        ctx.unroute("**/api/runs*")
        page.click(".ds-modal-in button[title='关闭']")

        # ============ 6. 清理 + JS 错误检查 ============
        api(f"/api/flows/{fid}", "DELETE", token=token)
        check("临时流程已清理", True)

        real_errors = [e for e in js_errors if "favicon" not in e.lower()]
        # 失败态测试故意 abort 了 2 次请求，浏览器会记 ERR_FAILED —— 预期行为，不算 JS 错误
        intentional = sum(1 for e in real_errors if "net::ERR_FAILED" in e)
        real_errors = [e for e in real_errors if "net::ERR_FAILED" not in e]
        check("全程无 JS 错误（预期 abort 除外）",
              len(real_errors) == 0 and len(page_errors) == 0 and intentional <= 2,
              f"预期abort={intentional}; " + "; ".join((real_errors + page_errors)[:3]))
        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
