#!/usr/bin/env python3
"""Run21-E E2E 冒烟：监控页运行历史批量重跑失败运行（checkbox 多选 + 批量工具条 + 逐条串行重跑）

前置：后端（隔离库 DATASAIL_DATABASE_URL）+ 前端已启动，用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_e_batch_rerun.py [base_url] [api_url]

覆盖（验收标准逐条）：
1) 造数：1 个流程先失败 DSL（constant→script(1/0)→output）跑 3 次 debug-run → 3 条失败运行；
   换成功 DSL（constant→output）保存并发布 → 再跑 1 次 → 1 条成功运行；
2) 失败行 checkbox 高亮可重跑；Run27-B 起全行可选（成功行也可勾选做批量删除）；
   点成功行 checkbox 选中且不弹详情；选中态下点行切换勾选（防误导航）；
3) 点失败行 checkbox → 批量工具条「已选 1 条 / 重跑 1 条」；取消选择 → 工具条消失；
4) 全选本页 → 「已选 4 条」+「重跑 3 条」（可重跑 3 条，其余自动跳过提示）；
5) 批量重跑（拦截 rerun 接口延迟 700ms）→ 按钮进度「重跑中 i/3」→ 请求数恰为 3（成功行被跳过）；
6) Toast 汇总「重跑 3 条成功」+ 跳过原因「跳过 1 条不可重跑：#id（成功）」→ 工具条消失（选中清空）；
7) 列表刷新出 3 条「重新运行」来源行（API 复核 source=rerun 且 status=ok）；新行 checkbox 同样可选；
8) 全程 0 JS 错误；结束清理（删流程级联删运行）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5301"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8036"

PREFIX = "批量重跑冒烟"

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


def _dsl(fail: bool) -> dict:
    """失败 DSL：constant(1 行) → script(1/0 必然抛错) → output；成功 DSL 去掉 script。"""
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
        nodes.append({"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}})
        edges.append({"id": "e2", "source": "n2", "target": "n4"})
    return {"nodes": nodes, "edges": edges}


def main():
    stamp = str(int(time.time()))[-6:]
    flow_name = f"{PREFIX}-{stamp}"
    flow_id = None
    token = ""

    try:
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        check("admin 登录", bool(token))

        # 清理历史残留（上次中断的运行）：普通列表 + 回收站都要清，软删后彻底删除
        # （permanent 级联清运行），保证只看到本次造的记录
        _, flows = api("/api/flows", token=token)
        _, trash = api("/api/flows?trash=1", token=token)
        for f in list(flows) + list(trash):
            if PREFIX in f["name"]:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
                api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # ============ 1. 造数：3 条失败运行 + 1 条成功运行 ============
        _, created = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": _dsl(fail=True)}, token)
        flow_id = created["id"]
        check("创建失败 DSL 流程", bool(flow_id), f"flow_id={flow_id}")

        failed_ids: list[int] = []
        for i in range(3):
            st, r = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
            assert st == 200, r
            assert r.get("error"), "试运行应失败"
            failed_ids.append(i)  # 占位，真实 id 下面从 runs 列表取
        check("3 次试运行均失败（error 返回）", True)

        # 换成成功 DSL 并发布（debug-run 落 version=draft → 重跑回退当前已发布版本 = 成功 DSL）
        st, _ = api(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "description": "", "dsl": _dsl(fail=False)}, token)
        assert st == 200
        st, pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st == 200, pub
        st, ok_run = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
        assert st == 200 and not ok_run.get("error"), ok_run
        check("发布成功 DSL 后 1 次试运行成功", True)

        # 从运行历史取 4 条的真实 id 与状态（列表按时间倒序：最新=成功运行）
        _, runs = api(f"/api/runs?flow_id={flow_id}", token=token)
        items = runs["items"]
        ok_id = next(r["id"] for r in items if r["status"] == "ok")
        failed_ids = [r["id"] for r in items if r["status"] == "error"]
        by_id = {r["id"]: r for r in items}
        check("运行历史共 4 条（3 失败 + 1 成功）", len(by_id) == 4 and len(failed_ids) == 3
              and by_id[ok_id]["status"] == "ok", f"ok={ok_id} failed={failed_ids}")

        # ============ 2. Playwright：监控页 UI 断言 ============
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
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)
            # 等运行历史表格渲染出本次造的运行
            page.wait_for_selector(f'[data-testid="run-check-{failed_ids[0]}"]', timeout=15000)
            check("监控页运行历史表格渲染（4 行 checkbox）", True)

            # Run27-B 起 checkbox 全行可选（成功行也可勾选做批量删除）；仅高亮提示可重跑。
            # 点击成功行 checkbox：选中且不弹详情（checkbox 点击不冒泡）
            page.locator(f'[data-testid="run-check-{ok_id}"]').click(timeout=5000)
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            check("成功行 checkbox 可勾选（工具条出现，未弹详情）",
                  "已选 1 条" in tb and page.locator('[role="dialog"]').count() == 0, tb)
            page.click("button:has-text('取消选择')")
            page.wait_for_timeout(300)
            check("取消选择后工具条消失", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # 选中态下点击行切换勾选（防批量操作途中误导航），不弹详情
            page.locator(f'[data-testid="run-check-{failed_ids[0]}"]').click()
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            page.click(f'tr:has([data-testid="run-check-{ok_id}"])')
            page.wait_for_timeout(300)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            check("选中态下点行切换勾选且不弹详情",
                  "已选 2 条" in tb and page.locator('[role="dialog"]').count() == 0, tb)
            page.click("button:has-text('取消选择')")
            page.wait_for_timeout(300)

            # 单行选择 → 工具条出现；取消选择 → 消失
            page.locator(f'[data-testid="run-check-{failed_ids[0]}"]').click()
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            check("单行选中：已选 1 条 / 重跑 1 条", "已选 1 条" in tb and "重跑 1 条" in tb, tb)
            page.click("button:has-text('取消选择')")
            page.wait_for_timeout(300)
            check("取消选择后工具条消失", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # 全选本页 → 已选 4 条（含禁用行），可重跑 3 条 + 自动跳过提示
            page.click('button[aria-label="全选本页"]')
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            btn_txt = page.locator('[data-testid="btn-batch-rerun"]').inner_text()
            check("全选本页：已选 4 条 + 重跑 3 条 + 跳过提示",
                  "已选 4 条" in tb and btn_txt == "重跑 3 条" and "可重跑 3 条" in tb and "自动跳过" in tb,
                  f"{tb} | {btn_txt}")

            # ============ 3. 批量重跑（拦截 rerun 延迟 700ms 以便断言进度） ============
            rerun_calls: list[str] = []

            def _delay_rerun(route):
                rerun_calls.append(route.request.url)
                time.sleep(0.7)
                route.continue_()

            page.route("**/api/runs/*/rerun", _delay_rerun)
            page.click('[data-testid="btn-batch-rerun"]')
            page.wait_for_selector('[data-testid="btn-batch-rerun"]:has-text("重跑中")', timeout=5000)
            prog = page.locator('[data-testid="btn-batch-rerun"]').inner_text()
            check("进度反馈「重跑中 i/3」", prog.startswith("重跑中") and "/3" in prog, prog)

            page.wait_for_selector('[role="status"]:has-text("重跑 3 条成功")', timeout=15000)
            check("Toast 汇总「重跑 3 条成功」", True)
            page.wait_for_selector('[role="status"]:has-text("跳过 1 条不可重跑")', timeout=5000)
            skip_txt = page.locator('[role="status"]:has-text("跳过 1 条不可重跑")').last.inner_text()
            check("Toast 跳过原因提示（成功行）", f"#{ok_id}（成功）" in skip_txt, skip_txt)

            check("rerun 接口仅调用 3 次（成功行被跳过）", len(rerun_calls) == 3, str(len(rerun_calls)))
            page.wait_for_timeout(300)
            check("批量重跑后工具条消失（选中清空）", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # 列表刷新出 3 条「重新运行」来源行（SSE/轮询双路径兜底，最多等 10s）
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length >= 7", timeout=10000
            )
            new_rows = page.locator('table.tbl tbody tr:has-text("重新运行")')
            check("列表出现 3 条「重新运行」行", new_rows.count() == 3, f"count={new_rows.count()}")
            check("新行状态为「成功」", all("成功" in (new_rows.nth(i).inner_text()) for i in range(new_rows.count())))

            # 后端复核：7 条 = 4 原始 + 3 重跑（source=rerun 且 status=ok）
            _, runs2 = api(f"/api/runs?flow_id={flow_id}", token=token)
            rerun_runs = [r for r in runs2["items"] if r["source"] == "rerun"]
            check("API 复核：3 条 rerun 来源且均成功",
                  len(rerun_runs) == 3 and all(r["status"] == "ok" for r in rerun_runs),
                  f"total={len(runs2['items'])}")
            # 新行 checkbox 同样可选（Run27-B 起全行可选），高亮仅失败行
            new_ok = all(
                page.locator(f'[data-testid="run-check-{r["id"]}"]').get_attribute("aria-disabled") is None
                for r in rerun_runs
            )
            check("重跑新行 checkbox 可选", new_ok)

            # 成功行 checkbox 同样可选（与重跑新行一致）
            check("成功运行行 checkbox 可选",
                  page.locator(f'[data-testid="run-check-{ok_id}"]').get_attribute("aria-disabled") is None)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        # 清理：软删 + 彻底删除（级联删运行，含 rerun 新行）
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)

    print(f"\nRun21-E 批量重跑冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
