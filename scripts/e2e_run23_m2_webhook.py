#!/usr/bin/env python3
"""M2 Webhook 测试触发 + 调用记录直达冒烟。

覆盖（验收标准）：
1) 打开 WebhookDialog（未生成）：无「测试触发」/「查看调用记录」按钮；
2) 生成 Webhook：完整触发地址 = {origin}/api/webhook/{token}（修复 fullUrl 缺路径 bug），
   curl 示例展示，测试触发按钮出现且可用；
3) 点「测试触发」：成功提示「已触发，运行 #N 成功…」出现，且后端落一条 source=webhook 运行；
4) busy 防连点：路由拦截延迟 1.2s 时快速连点两次 → 仅 1 次触发请求；
5) 点「查看调用记录」：跳 /#/monitor?flow_id=N&source=webhook，banner「正在查看流程 #N 的运行趋势」
   出现，来源筛选=Webhook、流程筛选=目标流程，运行表含该流程的 Webhook 记录；
6) 清除聚焦：banner 消失、URL 参数清空；
7) 全程 0 JS error；结束清理（删除冒烟流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_m2_webhook.py [base_url] [api_url]
前置: 本分支后端 + 前端已启动（独立库 / 端口避让）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def main():
    stamp = str(int(time.time()))
    flow_name = f"M2冒烟-webhook-{stamp}"

    # constant → output（count=2），与后端 webhook 测试同款 DSL
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        # 服务端 4xx/5xx（预期内的 Webhook 信息探测 404 除外：未生成时 info 接口返回 404 属正常探测流程）
        http_bad: list[str] = []
        page.on(
            "response",
            lambda r: http_bad.append(f"{r.status} {r.url}")
            if r.status >= 400 and not (r.status == 404 and "/api/flows/" in r.url and r.url.endswith("/webhook"))
            else None,
        )

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        # ============ 1. API 建流程 + 发布 + 打开编辑器 ============
        status, flow = api("/api/flows", "POST", {"name": flow_name, "dsl": dsl}, token)
        check("API 创建冒烟流程", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]
        status, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("API 发布流程", status == 200, f"status={status}")

        page.goto(BASE + f"/#/flows/{flow_id}")
        # 编辑器标题为 input[value=流程名]（text= 匹配不到 input 值），等标题回填 + 画布骨架消失
        page.wait_for_selector(f"input[value=\"{flow_name}\"]", timeout=10000)
        page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=10000)

        # ============ 2. 打开 WebhookDialog：未生成 → 无新按钮 ============
        page.click("button:has-text('Webhook')")
        page.wait_for_selector("text=Webhook 触发运行", timeout=8000)
        check(
            "未生成状态：无「测试触发」按钮",
            page.locator("button:has-text('测试触发')").count() == 0,
        )
        check(
            "未生成状态：无「查看调用记录」按钮",
            page.locator("button:has-text('查看调用记录')").count() == 0,
        )

        # ============ 3. 生成 Webhook → 完整地址 + 按钮出现 ============
        page.click("button:has-text('生成 Webhook')")
        page.wait_for_selector("text=完整触发地址", timeout=8000)
        full_url = page.locator("code").first.inner_text().strip()
        expect_prefix = BASE + "/api/webhook/"
        check("完整触发地址 = origin + /api/webhook/{token}", full_url.startswith(expect_prefix), full_url[:60])
        check("地址含完整 token（长度 > 前缀）", len(full_url) > len(expect_prefix) + 20)
        check("curl 示例展示", "curl -X POST" in page.locator("text=调用示例").inner_text())

        btn_test = page.locator("button:has-text('测试触发')")
        check("生成后「测试触发」按钮出现且可用", btn_test.count() == 1 and btn_test.is_enabled())
        check("生成后「查看调用记录」按钮出现", page.locator("button:has-text('查看调用记录')").count() >= 1)
        # 固定元素句柄：触发中文案变化后，按文本重查的 locator 会失配（等待按钮恢复导致防连点断言失真）
        btn_handle = btn_test.element_handle()

        # ============ 4. 测试触发：成功提示 ============
        # 结果框文案「已触发，运行 #N 成功…」与 toast「Webhook 已触发，运行 #N」区分：正则要求 成功 紧随编号
        btn_handle.click()
        page.wait_for_selector("text=/已触发，运行 #\\d+ 成功/", timeout=20000)
        ok_box = page.locator("text=/已触发，运行 #\\d+ 成功/").first.inner_text()
        check("成功提示「已触发，运行 #N 成功…」", "已触发，运行 #" in ok_box and "成功" in ok_box, ok_box[:60])

        # 后端落一条 source=webhook 运行
        status, runs = api("/api/runs?source=webhook", token=token)
        mine = [r for r in runs.get("items", []) if r["flow_id"] == flow_id]
        check("后端落库 1 条 source=webhook 运行", status == 200 and len(mine) == 1, f"n={len(mine)}")
        run_id = mine[0]["id"]
        check("提示中的运行 # 与后端一致", f"#{run_id}" in ok_box, f"run={run_id}")

        # ============ 5. busy 防连点：路由延迟 1.2s，快速连点两次 → 仅 1 次请求 ============
        fired: list[str] = []

        def delay_webhook(route):
            fired.append(route.request.url)
            time.sleep(1.2)
            route.continue_()

        page.route("**/api/webhook/*", delay_webhook)
        btn_handle.click()
        # 触发中：按钮应禁用且文案变「触发中…」；force 连点（disabled 时浏览器吞掉点击）
        page.wait_for_selector("button:has-text('触发中…')", timeout=5000)
        check("触发中按钮禁用（防连点）", btn_handle.is_disabled())
        btn_handle.click(force=True)
        time.sleep(0.4)
        check("busy 防连点：仅发出 1 次触发请求", len(fired) == 1, f"n={len(fired)}")
        page.unroute("**/api/webhook/*")
        page.wait_for_selector("text=/已触发，运行 #\\d+ 成功/", timeout=20000)
        status, runs = api("/api/runs?source=webhook", token=token)
        mine = [r for r in runs.get("items", []) if r["flow_id"] == flow_id]
        check("连点后仍只有 2 条运行（未重复触发）", len(mine) == 2, f"n={len(mine)}")

        # ============ 6. 查看调用记录 → 跳监控并带过滤参数 ============
        page.click("button:has-text('查看调用记录') >> nth=0")
        page.wait_for_url("**/#/monitor*", timeout=10000)
        url = page.url
        check("跳转 URL 带 flow_id", f"flow_id={flow_id}" in url, url)
        check("跳转 URL 带 source=webhook", "source=webhook" in url, url)
        page.wait_for_selector(f"text=正在查看流程 #{flow_id} 的运行趋势", timeout=10000)
        check("banner「正在查看流程 #N」出现", True)

        # 筛选 Select（自定义控件，按钮形态）：0=状态 1=来源 2=流程
        page.wait_for_selector("text=运行历史", timeout=10000)
        sels = page.locator('[data-testid="ds-select"]')
        check("来源筛选=Webhook", sels.nth(1).inner_text() == "Webhook", sels.nth(1).inner_text())
        check("流程筛选=目标流程", sels.nth(2).inner_text() == flow_name, sels.nth(2).inner_text())
        row = page.locator("tr", has_text=flow_name).first
        row.wait_for(timeout=10000)
        check("运行表含该流程记录（Webhook 徽标）", "Webhook" in row.inner_text(), row.inner_text()[:80])

        # ============ 7. 清除聚焦 → banner 消失、URL 参数清空 ============
        page.click("button:has-text('清除聚焦')")
        page.wait_for_timeout(800)
        check(
            "清除聚焦后 banner 消失",
            page.locator(f"text=正在查看流程 #{flow_id} 的运行趋势").count() == 0,
        )
        check("清除聚焦后 URL 无参数", "flow_id=" not in page.url and "source=" not in page.url, page.url)

        # ============ 8. 0 JS 错误（排除预期内的 Webhook 信息探测 404 控制台噪音，真实错误以 http_bad 兜底） ============
        benign_console = "Failed to load resource: the server responded with a status of 404"
        js_real = [m for m in js_errors if benign_console not in m]
        check(
            "全程 0 JS error",
            len(js_real) == 0 and len(page_errors) == 0 and len(http_bad) == 0,
            f"js={js_real[:2]} http={http_bad[:2]} page={page_errors[:2]}",
        )

        # ============ 9. 清理 ============
        api(f"/api/flows/{flow_id}", method="DELETE", token=token)
        status, _ = api(f"/api/flows/{flow_id}", token=token)
        check("冒烟流程已删除", status == 404, f"status={status}")

        browser.close()

    print(f"\nM2 Webhook 冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
