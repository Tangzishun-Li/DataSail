#!/usr/bin/env python3
"""F8 工作台冒烟：登录默认落地 /dashboard → 统计卡/最近运行/最近流程渲染 → 跳转可用 → 0 JS 错误

覆盖（验收标准逐条）：
1) 登录后默认落在 /dashboard（不再 /flows）；未登录访问 / 仍重定向到 /login；
2) 导航含「工作台」且当前页高亮；/flows 仍可直达；
3) 统计卡 4 张（流程/数据源/API Key/今日运行）数字与后端接口对齐（今日运行 = days=1 窗口 total）；
4) 最近运行：渲染预置的成功/失败运行（状态徽章 绿/红），点击跳 /monitor；
5) 最近流程：渲染预置流程（updated_at 倒序），点击进编辑器 /flows/{id}；
6) 健康提示条：今日有失败运行时出现弱提示条（非弹窗）；
7) 「新建流程」主按钮 → /flows?new=1 自动打开新建弹窗；
8) 全程 0 JS 错误；结束清理（删除冒烟创建的流程与运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_f8_dashboard.py [base_url] [api_url]
前置: 后端(8000) + 前端(5174) 已启动。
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
    ok_name = f"F8冒烟好-{stamp}"
    bad_name = f"F8冒烟坏-{stamp}"
    created_ids: list = []

    # ============ 0. API 预置数据：好流程（成功运行）+ 坏流程（失败运行） ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("预置：admin 登录拿 token", bool(token))

    ok_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
            {
                "id": "n2",
                "type": "transform",
                "label": "坏转换",
                "config": {"operation": "compute", "expressions": [{"as": "x", "expr": "1/0"}]},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    s1, ok_flow = api("/api/flows", "POST", {"name": ok_name, "dsl": ok_dsl}, token)
    s2, bad_flow = api("/api/flows", "POST", {"name": bad_name, "dsl": bad_dsl}, token)
    check("预置：创建好/坏两个冒烟流程", s1 == 201 and s2 == 201, f"{s1}/{s2}")
    ok_id, bad_id = ok_flow.get("id"), bad_flow.get("id")
    created_ids = [ok_id, bad_id]

    s3, _ = api(f"/api/flows/{ok_id}/debug-run", "POST", {"params": {}}, token)
    s4, bad_resp = api(f"/api/flows/{bad_id}/debug-run", "POST", {"params": {}}, token)
    check("预置：好流程试运行 200", s3 == 200, f"http {s3}")
    # 失败运行：引擎错误 → 200 响应体内 error（L2/U2 改版后契约：错误不抛 HTTP 状态，
    # 运行历史落 status=error 行），关键不变量是 error 运行已记录
    check("预置：坏流程试运行返回体含 error", s4 == 200 and bool(bad_resp.get("error")), f"http {s4}")

    # 校验今日运行里同时存在 ok 与 error
    _, runs_today = api("/api/runs?days=1&limit=50", token=token)
    today_status = [r.get("status") for r in runs_today.get("items", [])]
    check("预置：今日运行含 ok 与 error", "ok" in today_status and "error" in today_status,
          f"total={runs_today.get('total')} statuses={sorted(set(today_status))}")

    # ============ 1. 登录 → 默认落地 /dashboard ============
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.wait_for_selector('[data-testid="dashboard-page"]', timeout=10000)
        check("登录后默认落地 /dashboard", "#/dashboard" in page.url)
        check("工作台页面渲染", page.locator('[data-testid="dashboard-page"]').count() == 1)

        # ============ 2. 导航：工作台入口 + 高亮 ============
        nav_active = page.locator("header a[class*='bg-(--accent-soft)']")
        check("侧边导航含「工作台」且高亮", nav_active.count() >= 1 and "工作台" in (nav_active.first.inner_text() or ""))

        # ============ 3. 欢迎区：问候 + 时间 + 新建按钮 ============
        body_text = page.locator("body").inner_text()
        check("欢迎区含问候语", any(g in body_text for g in ("早上好", "中午好", "下午好", "晚上好", "夜深了")))
        check("欢迎区含当前日期", time.strftime("%Y年") in body_text or time.strftime("%Y/%m") in body_text)
        check("「新建流程」主按钮存在", page.locator('[data-testid="btn-new-flow"]').count() == 1)

        # ============ 4. 统计卡：数字与接口对齐 ============
        page.wait_for_selector('[data-testid="stat-card"]', timeout=10000)
        # useCountUp 数字滚动约 700ms，等动画落定再读数
        page.wait_for_timeout(1200)
        cards = page.locator('[data-testid="stat-card"]')
        check("统计卡 4 张渲染", cards.count() == 4, f"{cards.count()} 张")
        _, flows_list = api("/api/flows", token=token)
        _, ds_list = api("/api/datasources", token=token)
        _, keys_list = api("/api/apikeys", token=token)
        _, runs_today2 = api("/api/runs?days=1&limit=1", token=token)
        cards_text = cards.all_inner_texts()
        joined = "\n".join(cards_text)
        check(f"流程统计卡 = {len(flows_list)}", str(len(flows_list)) in joined)
        check(f"数据源统计卡 = {len(ds_list)}", str(len(ds_list)) in joined)
        check(f"API Key 统计卡 = {len(keys_list)}", str(len(keys_list)) in joined)
        check(f"今日运行统计卡 = {runs_today2.get('total')}", str(runs_today2.get("total")) in joined)

        # ============ 5. 最近运行：成功/失败徽章 + 点击跳监控 ============
        page.wait_for_selector('[data-testid="recent-runs"]', timeout=10000)
        runs_section = page.locator('[data-testid="recent-runs"]').inner_text()
        check("最近运行含成功徽章", "成功" in runs_section)
        check("最近运行含失败徽章", "失败" in runs_section)
        check("最近运行含预置好流程名", ok_name in runs_section)
        page.locator('[data-testid="recent-runs"] button:has-text("成功")').first.click()
        page.wait_for_url("**/#/monitor", timeout=10000)
        check("最近运行点击 → 跳 /monitor", "#/monitor" in page.url)

        # ============ 6. 返回工作台：最近流程 + 点击进编辑器 ============
        page.goto(BASE + "/#/dashboard")
        page.wait_for_selector('[data-testid="recent-flows"]', timeout=10000)
        flows_section = page.locator('[data-testid="recent-flows"]').inner_text()
        check("最近流程含预置流程", ok_name in flows_section and bad_name in flows_section)
        check("最近流程含「已发布/草稿」徽章", ("已发布" in flows_section) or ("草稿" in flows_section))
        page.locator(f'[data-testid="recent-flows"] button:has-text("{ok_name}")').first.click()
        page.wait_for_url(f"**/#/flows/{ok_id}", timeout=10000)
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        check("最近流程点击 → 进入编辑器", f"#/flows/{ok_id}" in page.url)
        check("编辑器正常渲染", page.locator('[data-testid="node-palette"]').count() == 1)

        # ============ 7. 健康提示条：今日有失败运行（弱提示条，非弹窗） ============
        page.goto(BASE + "/#/dashboard")
        page.wait_for_selector('[data-testid="banner-today-failed"]', timeout=10000)
        banner_text = page.locator('[data-testid="banner-today-failed"]').inner_text()
        check("失败运行弱提示条出现", "失败" in banner_text, banner_text.strip()[:40])
        check("提示条非弹窗（无遮罩层）", page.locator(".modal-overlay, [class*='overlay']").count() == 0)

        # ============ 8. 「新建流程」主按钮 → /flows?new=1 自动打开弹窗 ============
        page.click('[data-testid="btn-new-flow"]')
        page.wait_for_url("**/#/flows?new=1", timeout=10000)
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        check("主按钮 → /flows?new=1 打开新建弹窗", True)
        # 参数清理：弹窗打开后 URL 不带 ?new=1（避免刷新重复弹）
        check("弹窗打开后 URL 已清理参数", "?new=1" not in page.url, page.url)
        # 关闭弹窗，验证 /flows 直达不受影响
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        check("Esc 关闭新建弹窗", page.locator("input[placeholder*='流程名称']").count() == 0)
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("/flows 仍可直达", "#/flows" in page.url)

        # ============ 9. 未登录访问 / → /login；登录态访问 / → /dashboard ============
        ctx2 = browser.new_context(viewport={"width": 1440, "height": 900})
        page2 = ctx2.new_page()
        page2.goto(BASE + "/#/")
        page2.wait_for_url("**/#/login", timeout=10000)
        check("未登录访问 / → /login", "#/login" in page2.url)
        page2.goto(BASE + "/#/dashboard")
        page2.wait_for_url("**/#/login", timeout=10000)
        check("未登录访问 /dashboard → /login", "#/login" in page2.url)
        ctx2.close()

        # 登录态下 / → /dashboard
        page.goto(BASE + "/#/")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        check("登录态访问 / → /dashboard", "#/dashboard" in page.url)

        page.wait_for_timeout(500)
        # ============ 10. 0 JS 错误 ============
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        browser.close()

    # ============ 11. 清理：删除冒烟流程（运行记录随流程级联删除） ============
    # INTEG-H6 适配：DELETE 已走软删除（流程进回收站、运行记录保留），改用 permanent 彻底删除
    for fid in created_ids:
        api(f"/api/flows/{fid}", "DELETE", token=token)
        api(f"/api/flows/{fid}/permanent", "DELETE", token=token)
    _, runs_after = api("/api/runs?days=1&limit=500", token=token)
    leftover = [r for r in runs_after.get("items", []) if ok_name in (r.get("flow_name") or "") or bad_name in (r.get("flow_name") or "")]
    check("清理：冒烟流程与运行记录已删除", not leftover, f"残留 {len(leftover)}")

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：", "；".join(failed))
        sys.exit(1)
    print("F8 工作台冒烟全部通过 ✓")


if __name__ == "__main__":
    main()
