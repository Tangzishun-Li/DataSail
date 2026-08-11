#!/usr/bin/env python3
"""Run22-A E2E 冒烟：调度列表批量「立即执行」（checkbox 多选 + 批量工具条 + 逐条串行 runNow）

前置：后端（隔离库 DATASAIL_DATABASE_URL）+ 前端已启动，用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_a_batch_runnow.py [base_url] [api_url]

覆盖（验收标准逐条）：
1) 造数：流程 A（成功 DSL）发布 → 调度 S1/S2（批量后成功）；流程 B（必失败 DSL：script 1/0）
   发布 → 调度 S3（runNow 返回 ok:false 且落 error 运行 → 汇总里 1 个失败）；
2) 空选择：无工具条（天然禁用）；点选 S1 → 工具条「已选 1 项 / 立即执行 1 个」；选齐 3 个 →「已选 3 项 / 立即执行 3 个」；
3) 批量执行（拦截 /run 延迟 700ms）→ 按钮进度「执行中 i/3」+ 执行中按钮禁用（防连点）；
   执行中再点按钮不产生额外请求（run 接口请求数恰为 3）；
4) Toast 汇总「成功 2 个，失败 1 个」+ 失败原因（#id + 引擎错误 ZeroDivisionError）；
5) 完成后工具条消失（选中清空）+ 列表刷新：S1/S2 上次运行显示「成功」、S3 显示「失败」；
6) API 复核：S1/S2 last_status=ok、S3=error；流程 A 下 2 条 schedule 成功运行、流程 B 下 1 条 error；
7) 全程 0 JS 错误；结束清理（软删 + 彻底删除流程，级联删调度与运行）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5302"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8052"

PREFIX = "批量执行冒烟"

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


def _dsl(fail: bool = False) -> dict:
    """成功 DSL：constant(1 行) → output；失败 DSL 中间插 script 1/0（引擎必抛 ZeroDivisionError）。"""
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
    ]
    edges = [{"id": "e1", "source": "n1", "target": "n2"}]
    if fail:
        nodes.append({"id": "n3", "type": "script", "label": "脚本", "config": {"expressions": [{"as": "boom", "expr": "1/0"}]}})
        nodes.append({"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}})
        edges += [{"id": "e2", "source": "n2", "target": "n3"}, {"id": "e3", "source": "n3", "target": "n4"}]
    else:
        nodes.append({"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}})
        edges.append({"id": "e2", "source": "n2", "target": "n3"})
    return {"nodes": nodes, "edges": edges}


def main():
    stamp = str(int(time.time()))[-6:]
    fa_name = f"{PREFIX}-A-{stamp}"
    fb_name = f"{PREFIX}-B-{stamp}"
    fa_id = fb_id = None
    s1 = s2 = s3 = None
    token = ""

    try:
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        check("admin 登录", bool(token))

        # 清理历史残留（上次中断的运行）：普通列表 + 回收站都要清，软删后彻底删除
        _, flows = api("/api/flows", token=token)
        _, trash = api("/api/flows?trash=1", token=token)
        for f in list(flows) + list(trash):
            if PREFIX in f["name"]:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
                api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # ============ 1. 造数：流程 A（成功）/ B（必失败）+ 3 个调度 ============
        _, fa = api("/api/flows", "POST", {"name": fa_name, "description": "", "dsl": _dsl()}, token)
        fa_id = fa["id"]
        st, pub = api(f"/api/flows/{fa_id}/publish", "POST", token=token)
        assert st == 200, pub
        version_a = pub["version"]
        check("创建流程 A 并发布", bool(version_a), f"flow={fa_id} v={version_a}")

        _, fb = api("/api/flows", "POST", {"name": fb_name, "description": "", "dsl": _dsl(fail=True)}, token)
        fb_id = fb["id"]
        st, pubb = api(f"/api/flows/{fb_id}/publish", "POST", token=token)
        assert st == 200, pubb
        version_b = pubb["version"]
        check("创建流程 B（必失败 DSL）并发布", True, f"flow={fb_id} v={version_b}")

        def _mk_sched(name: str, flow_id: int, version: str) -> int:
            st, s = api(
                "/api/schedules", "POST",
                {"name": name, "flow_id": flow_id, "version": version, "cron": "0 9 * * *",
                 "params": {}, "enabled": True, "max_retries": 0, "retry_delay_minutes": 5},
                token,
            )
            assert st == 201, s
            return s["id"]

        s1 = _mk_sched(f"{PREFIX}-S1-{stamp}", fa_id, version_a)
        s2 = _mk_sched(f"{PREFIX}-S2-{stamp}", fa_id, version_a)
        s3 = _mk_sched(f"{PREFIX}-S3-{stamp}", fb_id, version_b)
        check("创建调度 S1/S2（流程 A）/S3（流程 B）", bool(s1 and s2 and s3), f"{s1}/{s2}/{s3}")

        # ============ 2. Playwright：调度页 UI 断言 ============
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
            page.goto(BASE + "/#/schedules")
            page.wait_for_url("**/#/schedules", timeout=10000)
            # 等本次造的 3 行渲染
            page.wait_for_selector(f'[data-testid="schedule-check-{s1}"]', timeout=15000)
            page.wait_for_selector(f'[data-testid="schedule-check-{s3}"]', timeout=5000)
            check("调度页渲染 S1/S3 行 checkbox", True)

            # 空选择：无批量工具条（空选择禁用）
            check("空选择无批量工具条", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # 单行选择 → 工具条出现；再选 2 行 → 计数与按钮文案
            page.locator(f'[data-testid="schedule-check-{s1}"]').click()
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            btn = page.locator('[data-testid="btn-batch-run-now"]').inner_text()
            check("单行选中：已选 1 项 / 立即执行 1 个", "已选 1 项" in tb and btn == "立即执行 1 个", f"{tb} | {btn}")
            page.locator(f'[data-testid="schedule-check-{s2}"]').click()
            page.locator(f'[data-testid="schedule-check-{s3}"]').click()
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            btn = page.locator('[data-testid="btn-batch-run-now"]').inner_text()
            check("选齐 3 个：已选 3 项 / 立即执行 3 个", "已选 3 项" in tb and btn == "立即执行 3 个", f"{tb} | {btn}")

            # ============ 3. 批量执行（拦截 /run 延迟 700ms 以便断言进度 + 防连点） ============
            run_calls: list[str] = []

            def _delay_run(route):
                run_calls.append(route.request.url)
                time.sleep(0.7)
                route.continue_()

            page.route("**/api/schedules/*/run", _delay_run)
            page.click('[data-testid="btn-batch-run-now"]')
            page.wait_for_selector('[data-testid="btn-batch-run-now"]:has-text("执行中")', timeout=5000)
            prog = page.locator('[data-testid="btn-batch-run-now"]').inner_text()
            check("进度反馈「执行中 i/3」", prog.startswith("执行中") and "/3" in prog, prog)
            # 防连点：执行中按钮禁用
            check("执行中按钮禁用（防连点）",
                  page.locator('[data-testid="btn-batch-run-now"]').is_disabled())
            # 执行中强行再点（force 越过可操作性检查）→ 不产生额外请求
            page.locator('[data-testid="btn-batch-run-now"]').click(force=True, timeout=3000)
            page.wait_for_timeout(300)

            page.wait_for_selector('[role="status"]:has-text("成功 2 个")', timeout=20000)
            toast = page.locator('[role="status"]:has-text("成功 2 个")').last.inner_text()
            check("Toast 汇总「成功 2 个，失败 1 个」", "失败 1 个" in toast, toast)
            check("Toast 含失败原因（#id + 引擎错误）",
                  f"#{s3}" in toast and "ZeroDivisionError" in toast, toast)
            check("run 接口仅调用 3 次（防连点无重复请求）", len(run_calls) == 3, str(len(run_calls)))
            page.wait_for_timeout(300)
            check("批量执行后工具条消失（选中清空）", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # 列表刷新：S1/S2 上次运行「成功」、S3「失败」（load() 刷新 last_run 列）
            row1 = page.locator(f'tr:has([data-testid="schedule-check-{s1}"])')
            row3 = page.locator(f'tr:has([data-testid="schedule-check-{s3}"])')
            page.wait_for_function(
                f"() => document.querySelector('tr:has([data-testid=\"schedule-check-{s1}\"])')?.innerText.includes('成功')",
                timeout=10000,
            )
            check("列表刷新：S1 上次运行显示「成功」", "成功" in row1.inner_text())
            check("列表刷新：S2 上次运行显示「成功」",
                  "成功" in page.locator(f'tr:has([data-testid="schedule-check-{s2}"])').inner_text())
            check("列表刷新：S3 上次运行显示「失败」", "失败" in row3.inner_text())

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()

        # ============ 4. 后端复核 ============
        _, scheds = api("/api/schedules", token=token)
        by_name = {s["name"]: s for s in scheds}
        ok_s1 = by_name.get(f"{PREFIX}-S1-{stamp}", {}).get("last_status") == "ok"
        ok_s2 = by_name.get(f"{PREFIX}-S2-{stamp}", {}).get("last_status") == "ok"
        err_s3 = by_name.get(f"{PREFIX}-S3-{stamp}", {}).get("last_status") == "error"
        check("API 复核：S1/S2 last_status=ok、S3=error", ok_s1 and ok_s2 and err_s3,
              f"S1={by_name.get(f'{PREFIX}-S1-{stamp}', {}).get('last_status')} "
              f"S2={by_name.get(f'{PREFIX}-S2-{stamp}', {}).get('last_status')} "
              f"S3={by_name.get(f'{PREFIX}-S3-{stamp}', {}).get('last_status')}")
        _, runs = api(f"/api/runs?flow_id={fa_id}", token=token)
        sched_runs = [r for r in runs["items"] if r["source"] == "schedule"]
        check("API 复核：流程 A 下 2 条 schedule 来源运行且均成功",
              len(sched_runs) == 2 and all(r["status"] == "ok" for r in sched_runs),
              f"total={len(runs['items'])}")
        _, runs_b = api(f"/api/runs?flow_id={fb_id}", token=token)
        sched_runs_b = [r for r in runs_b["items"] if r["source"] == "schedule"]
        check("API 复核：流程 B 下 1 条 schedule error 运行",
              len(sched_runs_b) == 1 and sched_runs_b[0]["status"] == "error"
              and "ZeroDivisionError" in (sched_runs_b[0].get("error") or ""),
              f"total={len(runs_b['items'])} err={sched_runs_b[0].get('error') if sched_runs_b else None}")
    finally:
        # 清理：软删 + 彻底删除（级联删调度与运行）
        for fid in (fa_id, fb_id):
            if fid:
                api(f"/api/flows/{fid}", "DELETE", token=token)
                api(f"/api/flows/{fid}/permanent", "DELETE", token=token)

    print(f"\nRun22-A 批量立即执行冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
