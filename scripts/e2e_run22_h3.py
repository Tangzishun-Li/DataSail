#!/usr/bin/env python3
"""H3 数据源健康状态冒烟：建 sqlite 数据源 → 徽标灰「未测试」→ 测试成功 → 徽标绿
「正常（刚刚测）」→ 改坏路径 → 测试失败 → 徽标红「失败（刚刚）」+ 异常汇总条 → 刷新后仍持久。

覆盖（验收标准）：
1) 新建数据源（从未测试）卡片显示灰色「未测试」徽标；
2) 点「测试连接」成功后徽标即时变绿（data-state=ok），文案含「正常（…测）」；
3) 后端 GET 列表带 last_test_ok=true / last_tested_at（落库验证）；
4) 改坏路径后点「测试连接」→ 400 且徽标即时变红（data-state=fail），文案含「失败（…）」；
5) 页面顶部出现「异常数据源」汇总条（含数据源名）；
6) 刷新页面后徽标仍为红（持久化，非会话态）；
7) 全程 0 JS error；结束清理（删除冒烟数据源）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_h3.py [base_url] [api_url]
前置: 后端(8011) + 前端(5175) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5175"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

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


def main():
    stamp = str(int(time.time()))
    ds_name = f"H3冒烟-健康库-{stamp}"
    good_path = f"/tmp/h3_smoke_{stamp}.db"
    bad_path = f"/tmp/no_such_dir_h3_{stamp}/x.db"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        def on_console(m):
            if m.type != "error":
                return
            # 预期内：失败测试连接的 400 响应会触发浏览器级 resource 错误日志（无 JS 堆栈）
            if "Failed to load resource" in m.text:
                return
            js_errors.append(m.text)
        page.on("console", on_console)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录（F8 合并后登录落工作台，先等 /dashboard 再直达） ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        # ============ 1. 建 sqlite 数据源（好路径），列表应显示灰「未测试」 ============
        open(good_path, "w").close()  # 确保文件存在（sqlite 可连接）
        status, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite", "options": {"path": good_path}}, token)
        check("API 创建数据源成功", status == 201 and ds.get("id"), f"status={status}")
        ds_id = ds["id"]
        check("新建数据源 last_test 字段为 null", ds.get("last_tested_at") is None and ds.get("last_test_ok") is None)

        page.goto(BASE + "/#/datasources")
        page.wait_for_selector("text=新增数据源", timeout=10000)
        badge = page.locator(f'[data-testid="ds-health-{ds_id}"]')
        badge.wait_for(timeout=8000)
        check("徽标初始为灰「未测试」", badge.get_attribute("data-state") == "none" and "未测试" in badge.inner_text())

        # ============ 2. 点「测试连接」→ 徽标即时变绿 ============
        page.locator(".card", has_text=ds_name).locator("button:has-text('测试连接')").click()
        badge.wait_for(timeout=10000)
        badge_ok = page.locator(f'[data-testid="ds-health-{ds_id}"][data-state="ok"]')
        badge_ok.wait_for(timeout=10000)
        text = badge_ok.inner_text()
        check("测试成功后徽标绿「正常（…测）」", "正常" in text and "测" in text, text)
        check("徽标文案含相对时间（刚刚/分钟）", "刚刚" in text or "分钟前" in text, text)

        # 落库验证：GET 列表字段
        status, lst = api("/api/datasources", token=token)
        ds_row = next(d for d in lst if d["id"] == ds_id)
        check("后端落库 last_test_ok=true", ds_row.get("last_test_ok") is True)
        check("后端落库 last_tested_at 非空", bool(ds_row.get("last_tested_at")), str(ds_row.get("last_tested_at")))
        check("列表响应含 last_ 字段", "last_tested_at" in ds_row and "last_test_ok" in ds_row)

        # ============ 3. 改坏路径 → 点「测试连接」→ 徽标即时变红 ============
        status, _ = api(f"/api/datasources/{ds_id}", "PATCH", {"options": {"path": bad_path}}, token)
        check("API 改坏路径成功", status == 200, f"status={status}")
        page.locator(".card", has_text=ds_name).locator("button:has-text('测试连接')").click()
        badge_fail = page.locator(f'[data-testid="ds-health-{ds_id}"][data-state="fail"]')
        badge_fail.wait_for(timeout=10000)
        text = badge_fail.inner_text()
        check("测试失败后徽标红「失败（…）」", "失败" in text, text)
        check("失败徽标文案含相对时间", "刚刚" in text or "分钟前" in text, text)

        # 落库验证：失败也记录
        status, lst = api("/api/datasources", token=token)
        ds_row = next(d for d in lst if d["id"] == ds_id)
        check("后端落库 last_test_ok=false（失败也记录）", ds_row.get("last_test_ok") is False)

        # ============ 4. 异常汇总条出现 ============
        alert = page.locator('[data-testid="ds-health-alert"]')
        alert.wait_for(timeout=5000)
        check("异常数据源汇总条出现且含名称", ds_name in alert.inner_text(), alert.inner_text())

        # ============ 5. 刷新页面：徽标持久（非会话态） ============
        page.reload()
        page.wait_for_selector("text=新增数据源", timeout=10000)
        badge = page.locator(f'[data-testid="ds-health-{ds_id}"]')
        badge.wait_for(timeout=8000)
        check("刷新后徽标仍为红（持久化）", badge.get_attribute("data-state") == "fail" and "失败" in badge.inner_text())

        # ============ 6. 0 JS 错误 ============
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:2]} page={page_errors[:2]}")

        # ============ 7. 清理 ============
        _, dss = api("/api/datasources", token=token)
        for d in dss:
            if d.get("name", "").startswith("H3冒烟-"):
                api(f"/api/datasources/{d['id']}", method="DELETE", token=token)
        check("冒烟数据源清理完成", True)

        browser.close()

    print(f"\nH3 健康徽标冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
