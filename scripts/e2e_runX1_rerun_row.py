#!/usr/bin/env python3
"""X1 E2E 冒烟：监控页运行行「重跑」按钮（失败运行一键重跑）

覆盖：
1) 预置必败流程（sql_source 数据源未配置）→ 发布 v1 → 试运行落 status=error；
2) 监控页找到失败运行行 → 行内「重跑」按钮存在且失败行红色强调；
3) 点重跑（不打开详情抽屉）→ 弹「重跑 #id」参数编辑弹窗（Run28-C 起）→
   参数 JSON 预填（无入参=空对象）→ 点「重跑（原参数）」→ 按钮 loading →
   toast「重跑完成/成功：新运行 #N」→ 列表刷新、弹窗关闭；
4) API 校验：新运行 source=rerun / status=error（错误原文落新行）/ version=v1
   （原运行 version=draft 无快照版本 → 回退当前已发布版本 v1）；
5) 旧记录不被触碰（status/error 原样）；
6) 全程 0 JS error；结束清理（删临时流程，运行记录随流程级联删除）。

用法:
  python3 scripts/e2e_runX1_rerun_row.py [base_url] [api_url] [meta_db]
前置: 后端 + 前端 dev server（--host 127.0.0.1）已启动；
      前端代理需指向该后端：VITE_PROXY_TARGET=http://127.0.0.1:<port> 启动 vite。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8002"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_x1_rerun.db"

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
        with urllib.request.urlopen(req, data=data, timeout=90) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def seed():
    """预置必败流程（sql_source 数据源未配置）+ 发布 v1 + 试运行落 error。

    返回 (token, flow_id, flow_name, failed_run_id, old_error)。
    """
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"X1重跑冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("X1重跑冒烟"):
            # INTEG-H6 适配：DELETE 软删除 → permanent 彻底删除，级联清运行
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {
                "id": "n2",
                "type": "sql_source",
                "label": "数据查询",
                "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    st, pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    assert st == 200, pub
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    assert st == 200, dbg
    assert "数据源未配置" in (dbg.get("error") or ""), dbg
    _, runs_resp = api(f"/api/runs?flow_id={flow_id}&limit=5", token=token)
    run_id = runs_resp["items"][0]["id"]
    old_error = runs_resp["items"][0]["error"]
    return token, flow_id, flow_name, run_id, old_error


def count_runs(flow_id: int) -> int:
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        return conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
    finally:
        conn.close()


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, flow_id, flow_name, run_id, old_error = seed()
    check("预置必败流程发布 v1 + 试运行落 error", isinstance(run_id, int) and run_id > 0, f"run_id={run_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login", timeout=120000)
        page.wait_for_selector("input[type=password]", timeout=60000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_function("location.hash === '#/dashboard'", timeout=240000)
        page.wait_for_timeout(1000)

        # 监控页 → 找到失败运行行
        page.goto(BASE + "/#/monitor", timeout=120000)
        page.wait_for_selector("h1:has-text('运行监控')", timeout=90000)
        row = page.locator("tr", has_text=flow_name).first
        row.wait_for(timeout=30000)
        btn = page.locator(f"[data-testid=run28c-rerun-btn-{run_id}]")
        btn.wait_for(timeout=30000)
        check("失败运行行出现「重跑」按钮", btn.is_visible())
        check("失败行重跑按钮红色强调", "text-[var(--danger)]" in (btn.get_attribute("class") or ""))

        # 点重跑：Run28-C 起弹参数编辑弹窗（不打开详情抽屉）→ 预填空对象 → 点「重跑（原参数）」
        btn.click()
        page.wait_for_selector("[data-testid=run28c-params-input]", timeout=15000)
        check("弹窗打开且未误开详情抽屉", page.locator("[data-testid=run-detail-drawer]").count() == 0)
        check("无入参快照时 JSON 预填空对象", page.locator("[data-testid=run28c-params-input]").input_value().strip() == "{}")
        # 拦截 rerun 请求延迟 0.8s，确定性断言弹窗按钮「重跑中…」loading 态
        page.route(
            "**/api/runs/*/rerun",
            lambda route: (time.sleep(0.8), route.continue_())[1],
        )
        page.locator("[data-testid=run28c-confirm]").click()
        page.wait_for_function(
            "() => { const b = document.querySelector('[data-testid=run28c-confirm]'); return b && b.innerText.includes('重跑中'); }",
            timeout=5000,
        )
        check("确认后按钮进入 loading（重跑中…）", True)
        page.unroute("**/api/runs/*/rerun")
        page.wait_for_function(
            "() => document.body.innerText.includes('重跑成功') || document.body.innerText.includes('重跑完成')",
            timeout=20000,
        )
        check("toast「重跑完成/成功：新运行 #N」", True)
        check("重跑后弹窗自动关闭", page.locator("[data-testid=run28c-params-input]").count() == 0)
        page.wait_for_timeout(1500)

        # API 校验：新运行 source=rerun / error / version=v1（draft 快照回退当前已发布版本）
        _, runs_resp = api(f"/api/runs?flow_id={flow_id}&limit=10", token=token)
        items = runs_resp["items"]
        check("该流程现有 2 条运行（原失败 + 重跑）", len(items) == 2, f"count={len(items)}")
        new_run = next((x for x in items if x["source"] == "rerun"), None)
        check("新运行 source=rerun", new_run is not None)
        if new_run:
            check("新运行 status=error（错误原文落新行）", new_run["status"] == "error" and "数据源未配置" in new_run["error"], new_run["error"][:60])
            check("新运行版本为当前已发布版本 v1", new_run["version"] == "v1", new_run["version"])
        # 旧记录不被触碰
        _, old_detail = api(f"/api/runs/{run_id}", token=token)
        check("旧记录原样不变（status=error / error 原文未变）",
              old_detail["status"] == "error" and old_detail["error"] == old_error,
              old_detail["error"][:60])

        # 列表刷新：新运行行出现（触发方式徽标「重新运行」）
        page.wait_for_selector(f"tr:has-text('{flow_name}')", timeout=30000)
        rows = page.locator("tr", has_text=flow_name)
        check("列表刷新出现 2 行（原 + 重跑）", rows.count() >= 2, f"rows={rows.count()}")
        new_row = rows.first
        check("新运行行触发方式徽标「重新运行」", "重新运行" in new_row.inner_text())
        check("新运行行状态徽标「失败」", "失败" in new_row.inner_text())

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])
        browser.close()

    # 清理（INTEG-H6 适配：DELETE 软删除 → permanent 彻底删除，级联清运行）
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
    left = count_runs(flow_id)
    check("清理：流程删除后无残留运行记录", left == 0, f"left={left}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
