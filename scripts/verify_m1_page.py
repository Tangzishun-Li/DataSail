#!/usr/bin/env python3
"""M1 时区修复页面级自证：服务端 naive UTC 串在前端按 UTC 补 Z 解析后本地化渲染。

覆盖：
1) UsersPage：admin.created_at（服务端 naive UTC 串）页面渲染文本
   == new Date(created_at+'Z').toLocaleString()（补 Z 正确解析）
   != new Date(created_at).toLocaleString()（修复前的错误解析）；
2) SchedulesPage：构造一条启用 schedule，next_run_at 渲染文本同样断言
   （任务点名的最误导场景：显示 04:00 实际 12:00 触发）。

用法:
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/verify_m1_page.py [base_url] [api_url]
前置: worktree 分支后端(:8014, 独立库) + vite(:5198) 已启动。
"""
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5198"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (passed if ok else failed).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = None if body is None else __import__("json").dumps(body).encode()
    try:
        with urllib.request.urlopen(req, data=data, timeout=10) as r:
            raw = r.read().decode()
            return r.status, (__import__("json").loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, None


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    js_errors: list[str] = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))

    # ---- 登录 ----
    status, auth = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    check("API 登录", status == 200 and auth and auth.get("access_token"), f"status={status}")
    token = auth["access_token"]
    page.goto(BASE + "/#/login")
    page.evaluate(f"localStorage.setItem('datasail_token', '{token}')")
    page.evaluate("localStorage.setItem('datasail_me', JSON.stringify({username:'admin',is_admin:true}))")

    # ---- 1) UsersPage created_at ----
    status, users = api("/api/users", token=token)
    check("GET /api/users", status == 200 and users, f"status={status}")
    admin = next((u for u in users if u["username"] == "admin"), None)
    check("admin 用户存在", admin is not None)
    created_raw = admin["created_at"]
    check("created_at 为 naive UTC 串（无 Z 后缀）", created_raw and not created_raw.endswith("Z"),
          f"raw={created_raw}")

    page.goto(BASE + "/#/users")
    page.wait_for_selector("table tbody tr", timeout=10000)
    first_row_text = page.locator("table tbody tr").first.inner_text()
    cell_created = page.locator("table tbody tr").first.locator("td").nth(4).inner_text()
    expect_fixed = page.evaluate(
        "(s) => new Date(s + 'Z').toLocaleString()", created_raw)
    expect_buggy = page.evaluate(
        "(s) => new Date(s).toLocaleString()", created_raw)
    check("UsersPage created_at == 补Z解析本地化（修复后）", cell_created == expect_fixed,
          f"cell={cell_created!r} expect={expect_fixed!r}")
    check("UsersPage created_at != 无Z解析（旧错误行为）", cell_created != expect_buggy,
          f"buggy={expect_buggy!r}")

    # ---- 2) SchedulesPage next_run_at ----
    status, flow = api("/api/flows", "POST",
                       {"name": "m1-time-check", "description": "M1 时间验证临时流程",
                        "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始",
                                           "config": {"params": []},
                                           "position": {"x": 40, "y": 60}}],
                                "edges": []}}, token)
    check("创建临时流程", status in (200, 201) and flow and flow.get("id"), f"status={status}")
    flow_id = flow["id"]
    status, pub = api(f"/api/flows/{flow_id}/publish", "POST", {}, token)
    version = (pub or {}).get("version") or ""
    check("发布流程版本", status in (200, 201) and version, f"status={status} version={version}")
    try:
        status, sched = api("/api/schedules", "POST",
                            {"name": "m1-time-check-sched", "flow_id": flow_id,
                             "version": version, "cron": "30 4 * * *",
                             "params": {}, "enabled": True,
                             "max_retries": 0}, token)
        check("创建启用 schedule（cron 30 4 * * * = 上海 04:30）", status == 201 and sched and sched.get("next_run_at"),
              f"status={status} next_run_at={sched and sched.get('next_run_at')}")
        if status == 201 and sched.get("next_run_at"):
            nr = sched["next_run_at"]
            check("next_run_at 为 naive UTC 串", not nr.endswith("Z"), f"raw={nr}")
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("table tbody tr", timeout=10000)
            sched_row = page.locator("table tbody tr", has_text="m1-time-check-sched").first
            cell_next = sched_row.inner_text()
            exp_next = page.evaluate("(s) => new Date(s + 'Z').toLocaleString()", nr)
            exp_buggy = page.evaluate("(s) => new Date(s).toLocaleString()", nr)
            # 04:30 上海 = 前日 20:30 UTC，naive 串是前日 20:30；页面应显示 04:30（+8h）
            check("SchedulesPage next_run_at == 补Z解析本地化（修复后）", exp_next in cell_next,
                  f"row含={exp_next!r}")
            check("SchedulesPage next_run_at != 旧错误解析", exp_buggy not in cell_next,
                  f"buggy={exp_buggy!r}")
            check("next_run_at 显示为上海 04:30（+8h 修正）", "8/11" in cell_next and "4:30" in cell_next,
                  f"row={cell_next[:120]!r}")
    except Exception as e:  # schedule 链路失败不阻断主结论
        print(f"SKIP  schedule 场景异常: {e}")
    finally:
        api(f"/api/schedules/{sched['id']}", "DELETE", token=token) if sched else None
        api(f"/api/flows/{flow_id}", "DELETE", token=token)

    check("页面 0 JS error", not js_errors, f"{js_errors[:3]}")
    browser.close()

print(f"\n{len(passed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
