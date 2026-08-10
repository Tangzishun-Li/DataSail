#!/usr/bin/env python3
"""L5 E2E 冒烟：运行历史一键重跑（详情抽屉「重新运行」按钮 → 确认弹窗 → 新运行落库）

覆盖：
1) 预置流程（开始节点声明 name/count 参数）→ 发布 v1 → 试运行带参数 {"name":"张三","count":3}；
2) 监控页打开运行详情抽屉 → 出现「重新运行」按钮 → 点击 → 确认弹窗（流程名 + 参数预览 JSON 含张三）；
3) 确认重跑 → toast「已创建新运行 #N」→ API 校验新运行 source=rerun / params 与原始一致 / version=v1；
4) 列表刷新后新运行行出现（触发方式徽标「重新运行」）；
5) 全程 0 JS error；结束清理（删临时流程，运行记录随流程级联删除）。

用法:
  python3 scripts/e2e_runL5_rerun.py [base_url] [api_url] [meta_db]
前置: 本分支后端 + 前端 dev server（--host 127.0.0.1）已启动；
      前端代理需指向该后端：VITE_PROXY_TARGET=http://127.0.0.1:<port> 启动 vite
      （默认代理 8000，后端跑其他端口时浏览器侧 API 会 502）。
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_l5_rerun.db"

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
    """预置流程（开始节点声明 name/count）+ 发布 + 带参数试运行。返回 (token, flow_id, flow_name, run_id, params)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"L5重跑冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("L5重跑冒烟"):
            # INTEG-H6 适配：DELETE 软删除 → permanent 彻底删除，级联清运行
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "start", "label": "开始",
                "config": {
                    "params": [
                        {"name": "name", "type": "string", "required": True},
                        {"name": "count", "type": "integer", "required": False, "default": 1},
                    ]
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    st, pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    assert st == 200, pub
    params = {"name": "张三", "count": 3}
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": params}, token=token)
    assert st == 200, dbg
    _, runs_resp = api("/api/runs?limit=5", token=token)
    run_id = next(r["id"] for r in runs_resp["items"] if r["flow_id"] == flow_id)
    return token, flow_id, flow_name, run_id, params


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
    token, flow_id, flow_name, run_id, params = seed()
    check("预置流程发布 v1 + 带参数试运行落库", isinstance(run_id, int) and run_id > 0, f"run_id={run_id}")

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

        # 监控页 → 找到本流程的运行行 → 点击打开详情抽屉
        page.goto(BASE + "/#/monitor", timeout=120000)
        page.wait_for_selector("h1:has-text('运行监控')", timeout=90000)
        row = page.locator("tr", has_text=flow_name).first
        row.wait_for(timeout=30000)
        row.click()
        page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=30000)
        page.wait_for_selector("[data-testid=run-rerun]", timeout=30000)
        check("详情抽屉出现「重新运行」按钮", page.locator("[data-testid=run-rerun]").is_visible())

        # 点击 → 确认弹窗：标题「重新运行」+ 参数预览 JSON 含张三/3
        page.click("[data-testid=run-rerun]")
        dialog = page.locator("[role=dialog][aria-label='重新运行']")
        dialog.wait_for(timeout=15000)
        dialog_text = dialog.inner_text()
        check("确认弹窗含流程名", flow_name in dialog_text, flow_name)
        check("确认弹窗参数预览含 张三 / count=3", '"name": "张三"' in dialog_text and '"count": 3' in dialog_text)

        # 确认重跑 → toast 新运行 id
        dialog.locator("button:has-text('重新运行')").click()
        page.wait_for_selector("text=已创建新运行", timeout=20000)
        check("toast「已创建新运行 #N」", True)
        page.wait_for_timeout(1500)

        # API 校验：新运行 source=rerun、params 与原始一致、版本 v1
        _, runs_resp = api("/api/runs?flow_id=%d&limit=10" % flow_id, token=token)
        items = runs_resp["items"]
        check("该流程现有 2 条运行（原 + 重跑）", len(items) == 2, f"count={len(items)}")
        new_run = items[0]
        check("新运行 source=rerun", new_run["source"] == "rerun", new_run["source"])
        check("新运行 id > 原运行 id", new_run["id"] > run_id, f"{new_run['id']} > {run_id}")
        check("新运行版本为最新已发布版本 v1", new_run["version"] == "v1", new_run["version"])
        check("新运行状态 ok", new_run["status"] == "ok", new_run["status"])
        _, detail = api(f"/api/runs/{new_run['id']}", token=token)
        check("新运行 params 与原运行一致", detail["params"] == params, json.dumps(detail["params"], ensure_ascii=False))
        check("新运行脱敏快照一致", detail["request_params_masked"] == params)

        # 列表刷新：新运行行出现（触发方式徽标「重新运行」）
        page.wait_for_selector(f"tr:has-text('{flow_name}')", timeout=30000)
        rows = page.locator("tr", has_text=flow_name)
        check("列表出现 2 行（原 + 重跑）", rows.count() >= 2, f"rows={rows.count()}")
        new_row = rows.first
        check("新运行行触发方式徽标「重新运行」", "重新运行" in new_row.inner_text())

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
