#!/usr/bin/env python3
"""Run19-E 工作台「定时任务」区块冒烟：调度可见性（启用数/今日触发/最近失败 + 最近 5 条 + 状态徽标 + 空态 + 跳转）

覆盖（验收标准逐条）：
1) 预置 1 个启用调度（立即运行一次 → last_status=ok）+ 1 个禁用调度 → 工作台区块显示
   「启用 N 个 / 今日触发 M 次 / 最近失败 X 次」且与后端接口对齐（启用数=api 统计、
   今日触发=stats overview source=schedule 桶、最近失败=last_status=error 计数）；
2) 最近 5 条与前端排序一致（启用在前 → 下次运行时间近→远 → 更新时间新→旧，最多 5 条），
   启用调度行含绿色「成功」徽标 + 蓝色下次运行时间，禁用调度行含「暂停」徽标；
3) 区块头部「查看全部」→ 跳 /schedules；
4) 无调度时空态「还没有定时任务」+「新建定时任务」快捷按钮 → /schedules?new=1 直达新建弹窗
   （弹窗打开后 URL 参数已清理，Esc 可关闭）；
5) 全程 0 JS 错误；结束清理（删除冒烟创建的调度与流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runE1_dashboard_sched.py [base_url] [api_url]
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


def stat_num(el_text: str) -> int:
    """统计项文本（如「启用\\n1\\n个定时任务」）→ 数字。"""
    m = re.search(r"\d+", el_text)
    return int(m.group()) if m else -1


def main():
    stamp = str(int(time.time()))
    ok_name = f"E1冒烟启用-{stamp}"
    off_name = f"E1冒烟禁用-{stamp}"
    flow_name = f"E1冒烟流程-{stamp}"
    created_flow_id = None
    created_sids: list[int] = []

    # ============ 0. 登录 + 摸底：环境里现有调度数（决定是否可测空态） ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("预置：admin 登录拿 token", bool(token))
    _, scheds_before = api("/api/schedules", token=token)
    pre_count = len(scheds_before)
    print(f"  环境现有调度 {pre_count} 个（>0 时跳过空态段）")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        def login_ui():
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.wait_for_selector('[data-testid="dashboard-page"]', timeout=10000)

        # ============ 1.（环境干净时）空态文案 + 快捷按钮 → /schedules?new=1 ============
        if pre_count == 0:
            login_ui()
            page.wait_for_selector('[data-testid="sched-block"]', timeout=10000)
            block = page.locator('[data-testid="sched-block"]')
            # 等数据加载完（loading 态只有骨架行）：空态按钮出现 = 加载完成
            block.locator("button:has-text('新建定时任务')").wait_for(timeout=10000)
            check("空态：区块渲染", block.count() == 1)
            check("空态：显示「还没有定时任务」", "还没有定时任务" in block.inner_text())
            check("空态：无统计行（sched-stats 不渲染）", page.locator('[data-testid="sched-stats"]').count() == 0)
            block.locator("button:has-text('新建定时任务')").click()
            page.wait_for_url("**/#/schedules?new=1", timeout=10000)
            page.wait_for_selector("text=创建定时任务", timeout=5000)
            check("空态快捷按钮 → /schedules?new=1 直达新建弹窗", True)
            check("弹窗打开后 URL 已清理参数", "?new=1" not in page.url, page.url)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("Esc 关闭新建弹窗", page.locator("text=创建定时任务").count() == 0)
        else:
            print("  跳过空态段（环境已有调度，非空态）")

        # ============ 2. API 预置：发布流程 + 1 启用调度（跑一次→绿徽标）+ 1 禁用调度 ============
        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        s1, flow = api("/api/flows", "POST", {"name": flow_name, "dsl": dsl}, token)
        check("预置：创建冒烟流程", s1 in (200, 201), f"http {s1}")
        created_flow_id = flow.get("id")
        s2, _ = api(f"/api/flows/{created_flow_id}/publish", "POST", token=token)
        check("预置：发布流程 v1", s2 == 200, f"http {s2}")
        s3, sa = api(
            "/api/schedules", "POST",
            {"name": ok_name, "flow_id": created_flow_id, "version": "v1", "cron": "*/5 * * * *", "params": {}, "enabled": True},
            token,
        )
        s4, sb = api(
            "/api/schedules", "POST",
            {"name": off_name, "flow_id": created_flow_id, "version": "v1", "cron": "0 9 * * *", "params": {}, "enabled": False},
            token,
        )
        check("预置：创建启用/禁用两个调度", s3 in (200, 201) and s4 in (200, 201), f"{s3}/{s4}")
        created_sids = [sa.get("id"), sb.get("id")]
        s5, run = api(f"/api/schedules/{sa.get('id')}/run", "POST", token=token)
        check("预置：启用调度立即运行成功（绿徽标素材）", s5 == 200 and run.get("ok") is True, f"http {s5} ok={run.get('ok')}")

        # API 侧核对调度状态
        _, scheds = api("/api/schedules", token=token)
        by_name = {s["name"]: s for s in scheds}
        check("API：启用调度 enabled=true", by_name.get(ok_name, {}).get("enabled") is True)
        check("API：禁用调度 enabled=false", by_name.get(off_name, {}).get("enabled") is False)
        check("API：启用调度 last_status=ok", by_name.get(ok_name, {}).get("last_status") == "ok",
              f"last_status={by_name.get(ok_name, {}).get('last_status')}")
        check("API：启用调度 next_run_at 非空", bool(by_name.get(ok_name, {}).get("next_run_at")))
        _, ov = api("/api/stats/overview?days=1", token=token)
        sched_runs = next((x["runs"] for x in ov.get("sources", []) if x["source"] == "schedule"), 0)
        check("API：今日触发（stats source=schedule 桶）≥ 1", sched_runs >= 1, f"sources={ov.get('sources')}")

        # ============ 3. 工作台定时任务区块：统计行 + 最近 5 条 + 状态徽标 ============
        page.goto(BASE + "/#/dashboard")
        page.wait_for_selector('[data-testid="sched-block"]', timeout=10000)
        page.wait_for_selector('[data-testid="sched-stat-enabled"]', timeout=10000)
        block = page.locator('[data-testid="sched-block"]')

        enabled_api = len([s for s in scheds if s["enabled"]])
        failed_api = len([s for s in scheds if s["last_status"] == "error"])
        n_enabled = stat_num(page.locator('[data-testid="sched-stat-enabled"]').inner_text())
        n_today = stat_num(page.locator('[data-testid="sched-stat-today"]').inner_text())
        n_failed = stat_num(page.locator('[data-testid="sched-stat-failed"]').inner_text())
        check(f"统计行：启用 {n_enabled} 个 = API {enabled_api}", n_enabled == enabled_api, f"ui={n_enabled} api={enabled_api}")
        check(f"统计行：今日触发 {n_today} 次 = API {sched_runs}", n_today == sched_runs, f"ui={n_today} api={sched_runs}")
        check(f"统计行：最近失败 {n_failed} 个 = API {failed_api}", n_failed == failed_api, f"ui={n_failed} api={failed_api}")

        # 最近 5 条：与前端排序一致（启用在前 → 下次运行近→远 → 更新时间新→旧）
        def sort_key(s):
            nxt = s.get("next_run_at") or "9999-12-31T23:59:59"
            upd = s.get("updated_at") or ""
            return (0 if s["enabled"] else 1, nxt, "~" + upd)

        expected = sorted(scheds, key=sort_key)[:5]
        rows = page.locator('[data-testid="sched-row"]')
        check(f"最近 5 条渲染（实际 {rows.count()} 行 = min(5,{len(scheds)})）", rows.count() == min(5, len(scheds)),
              f"rows={rows.count()}")
        row_texts = rows.all_inner_texts()
        for exp in expected:
            check(f"行含调度「{exp['name']}」", any(exp["name"] in t for t in row_texts))
        check(f"启用调度「{ok_name}」在列表内（启用+最近下次运行必进前 5）", any(ok_name in t for t in row_texts))

        # 状态徽标：启用调度行 = 绿色「成功」+ 蓝色下次运行；禁用调度行 = 「暂停」
        ok_row = block.locator(f'button[data-testid="sched-row"]:has-text("{ok_name}")')
        check("启用调度行：绿色「成功」徽标", ok_row.locator(".badge-green:has-text('成功')").count() == 1)
        check("启用调度行：下次运行时间（badge-blue）", ok_row.locator(".badge-blue").count() == 1)
        off_row = block.locator(f'button[data-testid="sched-row"]:has-text("{off_name}")')
        if off_row.count() == 1:
            check("禁用调度行：显示「暂停」徽标", "暂停" in off_row.inner_text())
            check("禁用调度行：无「成功」徽标", off_row.locator(".badge-green").count() == 0)
        else:
            print("  跳过禁用行徽标断言（环境调度多，不在最近 5 条内）")

        # ============ 4. 区块头部「查看全部」→ /schedules ============
        block.locator("button:has-text('查看全部')").click()
        page.wait_for_url("**/#/schedules", timeout=10000)
        check("「查看全部」→ 跳 /schedules", "#/schedules" in page.url)
        page.wait_for_selector("text=新建定时任务", timeout=10000)
        check("/schedules 页面正常渲染", True)

        page.wait_for_timeout(400)
        check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 5. 清理：删除调度 + 流程（软删 → 永久删），运行记录随流程清除 ============
    for sid in created_sids:
        api(f"/api/schedules/{sid}", "DELETE", token=token)
    if created_flow_id:
        api(f"/api/flows/{created_flow_id}", "DELETE", token=token)
        api(f"/api/flows/{created_flow_id}/permanent", "DELETE", token=token)
    _, scheds_after = api("/api/schedules", token=token)
    leftover_s = [s for s in scheds_after if s["name"] in (ok_name, off_name)]
    check("清理：冒烟调度已删除", not leftover_s, f"残留 {len(leftover_s)}")
    _, runs_after = api("/api/runs?days=1&limit=500", token=token)
    leftover_r = [r for r in runs_after.get("items", []) if flow_name in (r.get("flow_name") or "")]
    check("清理：冒烟运行记录已删除", not leftover_r, f"残留 {len(leftover_r)}")

    # 清理后再验一次空态（环境干净时）：无调度 → 工作台恢复空态文案
    if pre_count == 0:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            login_ui()
            page.wait_for_selector('[data-testid="sched-block"]', timeout=10000)
            block = page.locator('[data-testid="sched-block"]')
            # 等数据加载完（loading 态只有骨架行）：空态按钮出现 = 加载完成
            block.locator("button:has-text('新建定时任务')").wait_for(timeout=10000)
            check("清理后：工作台恢复空态文案", "还没有定时任务" in block.inner_text())
            check("清理后：无统计行", page.locator('[data-testid="sched-stats"]').count() == 0)
            browser.close()

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：", "；".join(failed))
        sys.exit(1)
    print("E1 工作台定时任务区块冒烟全部通过 ✓")


if __name__ == "__main__":
    main()
