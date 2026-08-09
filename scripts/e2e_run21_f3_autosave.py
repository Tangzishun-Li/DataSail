#!/usr/bin/env python3
"""F3 编辑防抖自动保存冒烟：编辑→等待→状态栏「已保存 HH:MM」→刷新改动仍在

覆盖（验收标准逐条）：
1) 自动保存：编辑名称 → 状态栏「未保存」→ 9s 防抖后静默落库 → 状态栏「已保存 HH:MM」；
   刷新页面 → 改动仍在（证明真的写库，而非仅内存）；
2) 防抖重置：持续输入（每 2s 敲一次，共 8s）期间不保存，停止输入后才落库；
3) 保存失败：拦截 PUT → toast「保存失败」+「未保存」chip 保持（不吞错误）；
   解除拦截 → 10s 重试自动成功 → 状态栏恢复「已保存」；
4) 手动 Ctrl/Cmd+S：立即保存 + 原「已保存」flash（不等 9s）；
5) 撤销栈共存：加节点 → 自动保存 → Ctrl+Z 撤销 → 重新 dirty → 新一轮自动保存；
   Ctrl+Shift+Z 重做同理；
6) 中文输入法 composition 事件（native setter + composition* 事件模拟）→ dirty 追踪正常、不误触发；
7) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_f3_autosave.py [base_url] [api_url]
前置: 后端(8000) + 前端(5173) 已启动。
"""
import json
import re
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
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


BADGE = 'span[title="当前修改已全部保存"]'
UNSAVED = 'span[title="有未保存的修改"]'
BADGE_RE = re.compile(r"已保存\s+\d{2}:\d{2}")


def main():
    stamp = str(int(time.time()))
    flow_name = f"F3自动保存-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 + 新建流程 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        page.click("button:has-text('新建流程')")
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        page.locator("input[placeholder*='流程名称']").fill(flow_name)
        page.click("button:has-text('创建并打开')")
        for _ in range(30):
            if "/#/flows/" in page.url and not page.url.endswith("/#/flows"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        flow_id = page.url.rstrip("/").split("/")[-1]
        check("进入编辑器 + 拿到 flow_id", flow_id.isdigit(), flow_id)

        name_input = page.locator('input[placeholder="流程名称"]')
        page.wait_for_selector(BADGE, timeout=10000)
        check("加载后状态栏即显示「已保存」徽章", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        # ============ 1. 自动保存：编辑 → 未保存 → 9s 防抖 → 已保存 HH:MM ============
        edited_name = flow_name + "-改"
        name_input.click()
        page.keyboard.press("Meta+a")
        page.keyboard.type(edited_name, delay=30)
        page.wait_for_selector(UNSAVED, timeout=3000)
        check("编辑后出现「未保存」chip", True)
        t0 = time.time()
        page.wait_for_selector(BADGE, timeout=15000)
        elapsed = time.time() - t0
        badge_text = page.locator(BADGE).inner_text()
        check("9s 防抖后自动保存，状态栏「已保存 HH:MM」", BADGE_RE.search(badge_text) is not None, badge_text)
        check("自动保存耗时 ≈9s（防抖窗口）", 7 <= elapsed <= 13, f"{elapsed:.1f}s")
        check("自动保存为静默（无「已保存」toast）", page.locator('[role=status]:has-text("已保存")').count() == 0)

        # ============ 2. 刷新页面：改动仍在（证明落库） ============
        page.reload()
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        page.wait_for_selector(BADGE, timeout=10000)
        check("刷新后名称改动仍在（真实落库）", name_input.input_value() == edited_name, name_input.input_value())
        check("刷新后状态栏「已保存」", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        # ============ 3. 防抖重置：持续输入不保存，停止后才落库 ============
        name_input.click()
        page.keyboard.press("Meta+a")
        for ch in "ABCD":
            page.keyboard.type(ch, delay=50)
            page.wait_for_timeout(1950)  # 每 2s 敲一次，共 8s
        check("连续输入 8s 期间仍未保存（防抖重置）", page.locator(UNSAVED).count() == 1)
        t0 = time.time()
        page.wait_for_selector(BADGE, timeout=15000)
        elapsed = time.time() - t0
        check("停止输入 9s 后落库", 7 <= elapsed <= 13, f"{elapsed:.1f}s")

        # ============ 4. 保存失败：toast + dirty 保持；解除后自动重试成功 ============
        def abort_put(route):
            if route.request.method == "PUT":
                route.abort("connectionrefused")
            else:
                route.continue_()

        page.route("**/api/flows/*", abort_put)
        name_input.click()
        page.keyboard.press("Meta+a")
        page.keyboard.type("失败重试-", delay=30)
        page.wait_for_selector(UNSAVED, timeout=3000)
        page.wait_for_selector('[role=status]:has-text("保存失败")', timeout=15000)
        check("保存失败有 toast 报错", True)
        check("失败后「未保存」chip 保持（不吞错误）", page.locator(UNSAVED).count() == 1)
        page.unroute("**/api/flows/*")
        page.wait_for_selector(BADGE, timeout=20000)  # 10s 重试 + 余量
        check("解除故障后自动重试成功，恢复「已保存」", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        # ============ 5. 手动 Ctrl/Cmd+S：立即保存 + 原 flash ============
        name_input.click()
        page.keyboard.press("Meta+a")
        page.keyboard.type("手动保存", delay=30)
        page.wait_for_selector(UNSAVED, timeout=3000)
        t0 = time.time()
        page.keyboard.press("Meta+s")
        page.wait_for_selector('[role=status]:has-text("已保存")', timeout=5000)
        elapsed = time.time() - t0
        check("Ctrl+S 立即保存（原「已保存」flash，不等防抖）", elapsed < 4, f"{elapsed:.1f}s")
        page.wait_for_selector(BADGE, timeout=5000)
        check("Ctrl+S 后状态栏「已保存」", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        # ============ 6. 撤销栈共存：加节点 → 自动保存 → 撤销 → 再自动保存 → 重做 ============
        page.wait_for_selector('[data-node-type="validate"]', timeout=5000)
        page.click('[data-node-type="validate"]')
        page.wait_for_selector(".react-flow__node", timeout=5000)
        n_after_add = page.locator(".react-flow__node").count()
        page.wait_for_selector(UNSAVED, timeout=3000)
        page.wait_for_selector(BADGE, timeout=15000)
        check("加节点后自动保存完成", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None, f"nodes={n_after_add}")

        # 点击画布空白处失焦（undo 快捷键不劫持输入框），再 Ctrl+Z 撤销
        page.locator(".react-flow__pane").click(position={"x": 30, "y": 30}, force=True)
        page.keyboard.press("Control+z")
        page.wait_for_timeout(500)
        n_after_undo = page.locator(".react-flow__node").count()
        check("Ctrl+Z 撤销成功（节点减少）", n_after_undo < n_after_add, f"{n_after_add}→{n_after_undo}")
        page.wait_for_selector(UNSAVED, timeout=3000)
        check("撤销后重新变 dirty（「未保存」出现）", True)
        page.wait_for_selector(BADGE, timeout=15000)
        check("撤销后触发新一轮自动保存", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        page.keyboard.press("Control+Shift+z")
        page.wait_for_timeout(500)
        n_after_redo = page.locator(".react-flow__node").count()
        check("Ctrl+Shift+Z 重做成功（节点恢复）", n_after_redo == n_after_add, f"{n_after_undo}→{n_after_redo}")
        page.wait_for_selector(UNSAVED, timeout=3000)
        page.wait_for_selector(BADGE, timeout=15000)
        check("重做后再次自动保存", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        # ============ 7. 中文输入法 composition 事件：dirty 追踪正常、不误触发 ============
        comp_result = page.evaluate(
            """() => {
              const input = document.querySelector('input[placeholder="流程名称"]')
              if (!input) return 'no-input'
              const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
              const fire = (t) => input.dispatchEvent(new Event(t, { bubbles: true }))
              setter.call(input, '')
              fire('input')
              setter.call(input, '数据')
              fire('compositionstart'); fire('compositionupdate'); fire('input')
              setter.call(input, '数据流')
              fire('compositionupdate'); fire('input')
              setter.call(input, '数据流·自动保存')
              fire('compositionupdate'); fire('input'); fire('compositionend')
              return input.value
            }"""
        )
        check("中文 composition 输入生效", comp_result == "数据流·自动保存", comp_result)
        page.wait_for_selector(UNSAVED, timeout=3000)
        check("中文输入后进入 dirty（未保存）", True)
        page.wait_for_selector(BADGE, timeout=15000)
        check("中文输入后自动保存成功", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)
        page.reload()
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        page.wait_for_selector(BADGE, timeout=10000)
        check("中文名刷新后仍在（composition 改动落库）", name_input.input_value() == "数据流·自动保存", name_input.input_value())

        # ============ 8. 0 JS 错误 + 清理 ============
        # 「保存失败」测试用 route.abort 注入断网，Chromium 会为被中止的请求打一条
        # "Failed to load resource: net::ERR_CONNECTION_REFUSED" console error —— 这是测试注入的预期现象，
        # 其余任何 console error 都算回归
        real_js_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
        check("全程 0 JS console error（除注入断网外）", len(real_js_errors) == 0, "; ".join(real_js_errors[:3]))
        check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    st, _ = api(f"/api/flows/{flow_id}", method="DELETE", token=token)
    check("清理临时流程", st in (200, 204), f"status={st}")

    print(f"\nF3 自动保存冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
