#!/usr/bin/env python3
"""Run 19 E2E 冒烟：UI-B6 定时任务「最近运行」弹窗 → 一键跳转该流程运行趋势

覆盖：
1) 定时任务行「最近运行」弹窗出现「查看运行趋势 →」按钮（带 flow_id）；
2) 点击后 URL 变为 /#/monitor?flow_id=N，监控页出现聚焦横幅 + Top 流程高亮该行；
3) 点「清除聚焦」→ URL 回到 /#/monitor，横幅消失、高亮消失；
4) 直接访问 /#/monitor?flow_id=999999（不存在）→ 显示「不在当前窗口 Top 10」提示；
5) 全程 0 JS 错误；结束清理（删除临时流程，级联删定时任务与运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run19_b6.py [base_url] [api_url]
前置: 后端 + 前端已启动（vite dev --host 127.0.0.1）。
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
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def main():
    stamp = str(int(time.time()))
    flow_name = f"B6冒烟-{stamp}"
    sched_name = f"B6任务-{stamp}"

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

        # ============ 1. 造数：流程 + 发布 + 定时任务 + 若干次运行 ============
        f = api("/api/flows", "POST", {
            "name": flow_name, "description": "",
            "dsl": {"nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ], "edges": [{"id": "e1", "source": "n1", "target": "n2"}]},
        }, token)
        fid = f[1].get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        flow_id = fid
        try:
            _, pub = api(f"/api/flows/{flow_id}/publish", "POST", {}, token)
            version = pub.get("version") or "v1"
            check("发布流程 v1", bool(pub.get("version")), f"version={version}")

            _, sched = api("/api/schedules", "POST", {
                "name": sched_name, "flow_id": flow_id, "version": version,
                "cron": "*/5 * * * *", "params": {}, "enabled": True,
            }, token)
            sid = sched.get("id")
            check("创建定时任务", bool(sid), f"id={sid}")

            # 立即运行几次，确保该流程进入 stats top_flows（最多 12 次）
            got = False
            for _ in range(12):
                _, rr = api(f"/api/schedules/{sid}/run", "POST", {}, token)
                if rr.get("status") == "ok":
                    _, ov = api("/api/stats/overview?days=7", token=token)
                    if any(t["flow_id"] == flow_id for t in ov.get("top_flows", [])):
                        got = True
                        break
            check("流程进入 stats top_flows", got)

            # ============ 2. 定时任务页：最近运行弹窗含「查看运行趋势」按钮 ============
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector(f"text={sched_name}", timeout=10000)
            row = page.locator("tr", has_text=sched_name)
            row.get_by_text("最近运行", exact=True).click()
            page.wait_for_selector("text=查看运行趋势", timeout=10000)
            modal = page.locator(".ds-modal-in", has_text="最近运行")
            btn = modal.get_by_text("查看运行趋势", exact=False)
            check("弹窗出现「查看运行趋势」按钮", btn.count() == 1)

            # ============ 3. 点击按钮 → /monitor?flow_id=N，横幅 + 高亮 ============
            btn.click()
            page.wait_for_url(f"**/#/monitor?flow_id={flow_id}", timeout=10000)
            page.wait_for_selector(f"text=正在查看流程 #{flow_id}", timeout=10000)
            check("URL 变为 /#/monitor?flow_id=N", f"/#/monitor?flow_id={flow_id}" in page.url)
            banner = page.get_by_text(f"正在查看流程 #{flow_id}", exact=False)
            check("监控页出现聚焦横幅", banner.count() >= 1)
            page.wait_for_selector('[class*="ring-[#3b82f6]/60"]', timeout=10000)
            hl = page.locator('[class*="ring-[#3b82f6]/60"]', has_text=flow_name)
            check("Top 流程中该流程行高亮", hl.count() == 1, f"found={hl.count()}")

            # ============ 4. 清除聚焦 → 回 /#/monitor，横幅与高亮消失 ============
            page.get_by_text("清除聚焦", exact=True).click()
            page.wait_for_url("**/#/monitor", timeout=10000)
            check("清除后 URL 回到 /#/monitor", page.url.rstrip("/").endswith("/#/monitor"), page.url)
            page.wait_for_timeout(300)
            check("清除后横幅消失", page.get_by_text("正在查看流程").count() == 0)
            check("清除后高亮消失", page.locator('[class*="ring-[#3b82f6]/60"]').count() == 0)

            # ============ 5. 不存在的 flow_id → 提示不在 Top 10 ============
            page.goto(BASE + "/#/monitor?flow_id=999999")
            page.wait_for_selector("text=不在当前窗口 Top 10", timeout=10000)
            check("无效 flow_id 显示「不在 Top 10」提示", page.get_by_text("不在当前窗口 Top 10").count() >= 1)

        finally:
            api(f"/api/flows/{flow_id}", "DELETE", {}, token)  # 级联删除定时任务 + 运行记录

        check("全程 0 console error", len(js_errors) == 0, f"n={len(js_errors)}")
        if js_errors:
            print("  console errors:", js_errors[:5])
        check("全程 0 pageerror", len(page_errors) == 0, f"n={len(page_errors)}")
        if page_errors:
            print("  page errors:", page_errors[:5])
        browser.close()

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
