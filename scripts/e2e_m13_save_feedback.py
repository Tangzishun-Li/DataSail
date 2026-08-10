#!/usr/bin/env python3
"""AFFiNE-M13 保存时机反馈冒烟：「保存中…」→「已保存 HH:MM」状态流转

覆盖（验收标准逐条）：
1) 编辑后 9s 防抖触发 → 请求发出瞬间可见「保存中…」（中性浅色徽章）；
   成功回调后切「已保存 HH:MM」；期间无 toast（静默）；
2) 慢网络（PUT 延迟 1.5s）下「保存中…」全程可见 → 成功切「已保存 HH:MM」；
3) 刷新页面 → 改动仍在（真实落库）+ 时间戳正确（HH:MM 格式）；
4) 保存失败（拦截 PUT）→ 现有「保存失败」toast + 「未保存」chip 保持（F3 逻辑不动）；
5) 手动 Ctrl/Cmd+S 同样流转「保存中…」→「已保存」；
6) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_m13_save_feedback.py [base_url] [api_url]
前置: 后端(8000) + 前端(worktree vite) 已启动。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5176"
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
SAVING = 'span[title="正在保存修改…"]'
BADGE_RE = re.compile(r"已保存\s+(\d{2}:\d{2})")


def main():
    stamp = str(int(time.time()))
    flow_name = f"M13保存反馈-{stamp}"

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

        # ============ 1. 慢网络下自动保存：未保存 → 保存中… → 已保存 HH:MM ============
        # 慢网络用 CDP Network.emulateNetworkConditions 实现（浏览器侧延迟，不影响驱动协议循环；
        # sync API 的 route handler 里 time.sleep 会阻塞协议循环，导致观测窗口失真，不可用）
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")

        def set_latency(ms: int):
            cdp.send(
                "Network.emulateNetworkConditions",
                {
                    "offline": False,
                    "latency": ms,
                    "downloadThroughput": -1,
                    "uploadThroughput": -1,
                },
            )

        set_latency(1500)

        edited_name = flow_name + "-改"
        name_input.click()
        page.keyboard.press("Meta+a")
        page.keyboard.type(edited_name, delay=30)
        page.wait_for_selector(UNSAVED, timeout=3000)
        check("编辑后出现「未保存」chip", True)

        t0 = time.time()
        page.wait_for_selector(SAVING, timeout=12000)
        saving_seen_at = time.time() - t0
        check("9s 防抖触发瞬间可见「保存中…」徽章", True, f"防抖后 {saving_seen_at:.1f}s 出现")
        saving_text = page.locator(SAVING).inner_text()
        check("徽章文案「保存中…」", "保存中" in saving_text, saving_text)

        # 在途期间不应出现「未保存」或「已保存」（互斥显示）
        page.wait_for_timeout(800)
        check("在途期间「保存中…」保持可见", page.locator(SAVING).count() == 1)
        check("在途期间「未保存」不显示", page.locator(UNSAVED).count() == 0)
        check("在途期间「已保存」不显示", page.locator(BADGE).count() == 0)

        page.wait_for_selector(BADGE, timeout=10000)
        badge_text = page.locator(BADGE).inner_text()
        m = BADGE_RE.search(badge_text)
        check("成功回调后切「已保存 HH:MM」", m is not None, badge_text)
        saved_time = m.group(1) if m else ""
        elapsed = time.time() - t0
        check("自动保存总耗时 ≈9s 防抖 + 1.5s 延迟", 9 <= elapsed <= 14, f"{elapsed:.1f}s")
        check("自动保存为静默（无「已保存」toast）", page.locator('[role=status]:has-text("已保存")').count() == 0)
        set_latency(0)  # 恢复网络，避免拖慢后续刷新

        # ============ 2. 刷新页面：改动仍在 + 时间戳正确 ============
        page.reload()
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        page.wait_for_selector(BADGE, timeout=10000)
        check("刷新后名称改动仍在（真实落库）", name_input.input_value() == edited_name, name_input.input_value())
        m2 = BADGE_RE.search(page.locator(BADGE).inner_text())
        check("刷新后「已保存 HH:MM」时间戳格式正确", m2 is not None, m2.group(1) if m2 else "")

        # ============ 3. 保存失败：现有 toast + 未保存 chip 保持（F3 逻辑不动） ============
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
        check("保存失败有 toast 报错（原逻辑）", True)
        check("失败后「未保存」chip 保持（不吞错误）", page.locator(UNSAVED).count() == 1)
        page.unroute("**/api/flows/*")
        page.wait_for_selector(BADGE, timeout=20000)
        check("解除故障后自动重试成功，恢复「已保存」", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)

        # ============ 4. 手动 Ctrl/Cmd+S：同样「保存中…」→「已保存」流转 ============
        set_latency(1200)
        name_input.click()
        page.keyboard.press("Meta+a")
        page.keyboard.type("手动保存", delay=30)
        page.wait_for_selector(UNSAVED, timeout=3000)
        t0 = time.time()
        page.keyboard.press("Meta+s")
        page.wait_for_selector(SAVING, timeout=3000)
        check("Ctrl+S 请求发出瞬间「保存中…」", True)
        page.wait_for_selector('[role=status]:has-text("已保存")', timeout=5000)
        elapsed = time.time() - t0
        check("Ctrl+S 立即保存（原「已保存」flash，不等防抖）", elapsed < 5, f"{elapsed:.1f}s")
        page.wait_for_selector(BADGE, timeout=5000)
        check("Ctrl+S 后状态栏「已保存 HH:MM」", BADGE_RE.search(page.locator(BADGE).inner_text()) is not None)
        set_latency(0)  # 恢复网络

        # ============ 5. 0 JS 错误 + 清理 ============
        real_js_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
        check("全程 0 JS console error（除注入断网外）", len(real_js_errors) == 0, "; ".join(real_js_errors[:3]))
        check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    st, _ = api(f"/api/flows/{flow_id}", method="DELETE", token=token)
    check("清理临时流程", st in (200, 204), f"status={st}")

    print(f"\nM13 保存时机反馈冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
