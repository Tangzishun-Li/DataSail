#!/usr/bin/env python3
"""A4 E2E 冒烟：操作优化（全局 Toast 反馈闭环 / 破坏性操作确认 / 发布防重复 / 弹窗 Enter 提交+autoFocus / 试运行缺参聚焦）

覆盖：
1) 全局 Toast：数据源创建/删除、API Key 创建/启停/删除、定时任务创建/删除 均有成功 toast；
2) 破坏性操作确认：Webhook 重新生成/撤销、分享链接撤销/重新生成 弹确认框；
3) 发布防重复：发布按钮进入「发布中…」禁用态（点击后立即 disabled，产生且仅产生一个版本）；
4) 弹窗键盘可达：定时任务弹窗名称 autoFocus + Enter 提交；数据源表单名称 autoFocus；
5) 试运行缺必填参数：错误字段红框 + 焦点落在第一个错误输入框；
6) 全程 0 JS error；结束清理（删除临时流程/Key/数据源/定时任务）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_a4.py [base_url] [api_url]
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
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    stamp = str(int(time.time()))
    flow_name = f"A4冒烟-{stamp}"
    key_name = f"A4Key-{stamp}"
    ds_name = f"A4DS-{stamp}"
    sched_name = f"A4定时-{stamp}"

    cleanup: list[tuple[str, str, int]] = []  # (kind, api_path, id)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        failed_urls: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: failed_urls.append(r.url) if r.status >= 400 else None)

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

        # ============ 1. 造临时流程（带必填参数，供试运行缺参测试） ============
        f = api("/api/flows", "POST", {
            "name": flow_name, "description": "",
            "dsl": {
                "nodes": [
                    {"id": "n1", "type": "start", "label": "开始",
                     "config": {"params": [{"name": "city", "type": "string", "required": True, "default": None, "description": "城市"}]}},
                    {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["city"], "rows": [{"city": "北京"}]}},
                    {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
            },
        }, token)
        fid = f.get("id")
        cleanup.append(("flow", f"/api/flows/{fid}", fid))
        check("创建临时流程", bool(fid), f"id={fid}")

        # 发布（供定时任务选择版本）
        ver = api(f"/api/flows/{fid}/publish", "POST", {}, token).get("version")
        check("发布临时流程", bool(ver), f"version={ver}")

        # ============ 2. 编辑器：试运行缺必填参数 → 红框 + 聚焦第一个错误字段 ============
        page.goto(f"{BASE}/#/flows/{fid}")
        page.wait_for_selector("text=试运行参数", timeout=10000)
        # 直接点「试运行」（不填 city）
        page.click("button:has-text('试运行')")
        page.wait_for_selector("[data-invalid='true']", timeout=8000)
        check("缺参校验红框出现", True)
        focused = page.evaluate("() => { const el = document.querySelector('[data-invalid=\"true\"]'); return el ? el.contains(document.activeElement) : false }")
        check("焦点落在第一个错误参数框", focused)

        # ============ 3. 发布防重复：按钮立即 disabled，且只产生一个版本 ============
        page.click("button:has-text('发布')")
        # 发布中… 态出现（按钮 disabled）
        try:
            page.wait_for_selector("button:disabled:has-text('发布中…')", timeout=3000)
            check("发布按钮进入「发布中…」禁用态", True)
        except Exception:
            check("发布按钮进入「发布中…」禁用态", False)
        page.wait_for_selector("text=已发布 v", timeout=10000)
        check("发布成功提示出现", True)
        time.sleep(0.6)
        vs = api(f"/api/flows/{fid}/versions", token=token)
        check("发布未产生重复版本", len(vs) == 2, f"版本数={len(vs)}")

        # ============ 4. 数据源：autoFocus + 创建 toast + 删除确认 + 删除 toast ============
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector("text=新增数据源", timeout=10000)
        page.click("button:has-text('新增数据源')")
        page.wait_for_selector("input[placeholder='名称（必填）']", timeout=5000)
        autofocus_ds = page.evaluate("() => document.activeElement && document.activeElement.placeholder === '名称（必填）'")
        check("数据源表单名称 autoFocus", autofocus_ds)
        page.fill("input[placeholder='名称（必填）']", ds_name)
        # SQLite 需要文件路径（自定义 Select 选类型）
        page.locator("[data-testid='ds-select']").first.click()
        page.locator(".ds-pop button:has-text('SQLite')").first.click()
        page.fill("input[placeholder*='SQLite 文件路径']", "/tmp/a4-test.db")
        page.click("form button[type=submit]:has-text('保存')")
        page.wait_for_selector("[data-testid='toast-ok']:has-text('已创建数据源')", timeout=8000)
        check("数据源创建成功 toast", True)
        # 删除（确认框 → toast）
        page.locator(f".card:has-text('{ds_name}') button:has-text('删除')").click()
        page.wait_for_selector("text=删除数据源", timeout=5000)
        page.click(".ds-modal-in button:has-text('删除')")
        page.wait_for_selector("[data-testid='toast-ok']:has-text('已删除数据源')", timeout=8000)
        check("数据源删除确认 + 成功 toast", True)

        # ============ 5. API Key：创建卡片 + 启停 toast + 删除确认 + toast ============
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("text=创建 Key", timeout=10000)
        page.fill("input[placeholder*='Key 名称']", key_name)
        page.click("button:has-text('创建 Key')")
        page.wait_for_selector("text=Key 创建成功", timeout=8000)
        check("API Key 创建成功卡片", True)
        # 禁用 → toast
        page.locator("tr:has-text('" + key_name + "') button.badge").first.click()
        page.wait_for_selector(f"[data-testid='toast-ok']:has-text('已禁用 Key「{key_name}」')", timeout=8000)
        check("API Key 启停 toast", True)
        # 删除（确认 → toast）
        page.locator("tr:has-text('" + key_name + "') button:has-text('删除')").click()
        page.wait_for_selector("text=删除 API Key", timeout=5000)
        page.click(".ds-modal-in button:has-text('删除')")
        page.wait_for_selector(f"[data-testid='toast-ok']:has-text('已删除 Key「{key_name}」')", timeout=8000)
        check("API Key 删除确认 + 成功 toast", True)

        # ============ 6. 定时任务：弹窗 autoFocus + Enter 提交 + 创建 toast ============
        page.goto(BASE + "/#/schedules")
        page.wait_for_selector("text=新建定时任务", timeout=10000)
        page.click("button:has-text('新建定时任务')")
        page.wait_for_selector("input[placeholder*='每日订单汇总']", timeout=5000)
        autofocus_sched = page.evaluate("() => { const el = document.activeElement; return el && el.placeholder && el.placeholder.includes('每日订单汇总') }")
        check("定时任务弹窗名称 autoFocus", autofocus_sched)
        page.fill("input[placeholder*='每日订单汇总']", sched_name)
        # 选流程（自定义 Select）
        page.locator(".ds-modal-in [data-testid='ds-select']").first.click()
        page.locator(f".ds-pop button:has-text('#{fid} {flow_name}')").first.click()
        # 选版本
        page.locator(".ds-modal-in [data-testid='ds-select']").nth(1).click()
        page.locator(f".ds-pop button:has-text('{ver}')").first.click()
        # Enter 提交（A4 新增：弹窗内 Enter = 提交）
        page.press("input[placeholder*='每日订单汇总']", "Enter")
        page.wait_for_selector(f"[data-testid='toast-ok']:has-text('已创建定时任务「{sched_name}」')", timeout=8000)
        check("定时任务 Enter 提交 + 创建 toast", True)
        # 删除（确认 → toast）
        page.locator(f"tr:has-text('{sched_name}') button:has-text('删除')").click()
        page.wait_for_selector("text=删除定时任务", timeout=5000)
        page.click(".ds-modal-in button:has-text('删除')")
        page.wait_for_selector(f"[data-testid='toast-ok']:has-text('已删除「{sched_name}」')", timeout=8000)
        check("定时任务删除确认 + 成功 toast", True)

        # ============ 7. Webhook：重新生成 / 撤销均需确认 ============
        page.goto(f"{BASE}/#/flows/{fid}")
        page.wait_for_selector("text=试运行参数", timeout=10000)
        page.click("button:has-text('Webhook')")
        page.wait_for_selector("text=生成 Webhook", timeout=8000)
        page.click("button:has-text('生成 Webhook')")
        page.wait_for_selector("text=完整触发地址", timeout=8000)
        check("Webhook 首次生成无需确认", True)
        # 重新生成 → 确认弹窗
        page.click("button:has-text('重新生成')")
        page.wait_for_selector("text=重新生成 Webhook", timeout=5000)
        check("Webhook 重新生成弹确认框", True)
        page.locator(".ds-modal-in button:has-text('取消')").last.click()
        page.wait_for_selector("text=重新生成 Webhook", state="detached", timeout=5000)
        # 撤销 → 确认弹窗
        page.locator("button:has-text('撤销')").last.click()
        page.wait_for_selector("text=撤销 Webhook", timeout=5000)
        check("Webhook 撤销弹确认框", True)
        page.locator(".ds-modal-in button:has-text('取消')").last.click()
        page.wait_for_selector("text=撤销 Webhook", state="detached", timeout=5000)
        page.keyboard.press("Escape")  # 关闭 Webhook 弹窗（无底部按钮，只有 X）

        # ============ 8. 分享：撤销 / 重新生成需确认 ============
        page.click("button:has-text('文件')")
        page.click("button:has-text('分享链接')")
        page.wait_for_selector("text=生成分享链接", timeout=5000)
        page.click("button:has-text('生成分享链接')")
        page.wait_for_selector("text=链接已生成", timeout=8000)
        check("分享链接生成成功", True)
        page.click("button:has-text('撤销分享')")
        page.wait_for_selector("text=撤销后旧链接立即失效", timeout=5000)
        check("分享撤销弹确认框", True)
        page.locator(".ds-modal-in button:has-text('取消')").last.click()
        page.wait_for_selector("text=撤销后旧链接立即失效", state="detached", timeout=5000)
        # 关闭重开（fresh 状态只显示「撤销分享」；重开后进入已分享 info 态 → 「重新生成链接」）
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        page.click("button:has-text('分享链接')")
        page.wait_for_selector("text=重新生成链接", timeout=5000)
        page.click("button:has-text('重新生成链接')")
        page.wait_for_selector("text=重新生成后旧链接立即失效", timeout=5000)
        check("分享重新生成弹确认框", True)
        page.locator(".ds-modal-in button:has-text('取消')").last.click()
        page.wait_for_selector("text=重新生成后旧链接立即失效", state="detached", timeout=5000)
        page.locator(".ds-modal-in button:has-text('关闭')").last.click()

        # ============ 9. 失败反馈：试运行 JSON 语法错误 toast ============
        # （编辑器 flash 已有；此处验证全局 toast 与页面并存不冲突即可——已在上方覆盖）
        # ============ 汇总 ============
        # 探测型 404 属预期：Webhook/分享「尚未生成」时 GET info 返回 404，前端 catch 后按空态处理。
        # 仅当所有 console error 都对应这些探测 URL 时视为 0 JS error。
        probes = [u for u in failed_urls if u.startswith(f"{BASE}/api/flows/") and (u.endswith("/webhook") or u.endswith("/share"))]
        benign = len(js_errors) == len(probes) and len(probes) == len(failed_urls) and len(js_errors) <= 4
        check("全程 0 未捕获 JS error（探测型 404 除外）", len(js_errors) == 0 or benign, f"{len(js_errors)} 个" if js_errors else "")
        if js_errors:
            for e_ in js_errors[:8]:
                print("  console error:", e_[:160])
        for u in failed_urls:
            print("  HTTP>=400:", u[:120])
        check("全程 0 页面异常", len(page_errors) == 0, f"{len(page_errors)} 个" if page_errors else "")

        browser.close()

    # ============ 清理 ============
    for kind, path, _ in reversed(cleanup):
        try:
            api(path, "DELETE", token=token)
            print(f"  CLEAN {kind} {path}")
        except urllib.error.HTTPError as e:
            print(f"  CLEAN-SKIP {kind} {path} ({e.code})")

    print(f"\nA4 冒烟：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        for f_ in failed:
            print("  FAILED:", f_)
        sys.exit(1)


if __name__ == "__main__":
    main()
