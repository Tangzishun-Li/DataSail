#!/usr/bin/env python3
"""N2 E2E 冒烟：运行详情抽屉「打开流程」跳转

覆盖：
1) 预置流程 + 试运行 → 监控页打开运行详情抽屉 → 出现「打开流程」按钮；
2) 点击「打开流程」→ URL 进入 #/flows/{flow_id} 编辑器页，流程名称输入框值与流程名一致，抽屉已关闭；
3) 流程已删的旧运行记录（flow_id 指向已删流程 / 孤儿 flow_id=NULL）→ 抽屉不显示该按钮、无 JS error；
4) 全程 0 JS error；结束清理（删临时流程 + 直插运行记录）。

用法:
  python3 scripts/e2e_runN2_openflow.py [base_url] [api_url] [meta_db]
前置: 本分支后端 + 前端 dev server（--host 127.0.0.1）已启动。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5186"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8026"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_n2_openflow.db"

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


def seed():
    """预置流程（常量节点 2 行数据）+ 试运行。返回 (token, flow_id, flow_name, run_id)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"N2打开流程冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("N2打开流程冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "常量",
                "config": {"rows": [{"id": 1, "name": "张三", "city": "杭州"}, {"id": 2, "name": "李四", "city": "上海"}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    assert st == 200, dbg
    _, runs_resp = api("/api/runs?limit=5", token=token)
    run_id = next(r["id"] for r in runs_resp["items"] if r["flow_id"] == flow_id)
    return token, flow_id, flow_name, run_id


def count_runs(flow_id: int) -> int:
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        return conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
    finally:
        conn.close()


def insert_run(flow_id, row_count: int):
    """直插一条运行记录（flow_id 可指向已删流程；None 为孤儿记录）。返回 run id。"""
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, row_count, "
            "params_keys, result_snapshot, created_at) VALUES (?, 'draft', NULL, 'debug', 'error', 10, '模拟旧记录', ?, '[]', NULL, datetime('now'))",
            (flow_id, row_count),
        )
        conn.commit()
        return cur.lastrowid or 0
    finally:
        conn.close()


def delete_run_rows(run_ids: list[int | None]):
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        for rid in run_ids:
            conn.execute("DELETE FROM flow_runs WHERE id = ?", (rid,))
        conn.commit()
    finally:
        conn.close()


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, flow_id, flow_name, run_id = seed()
    check("预置流程 + 试运行落库", isinstance(run_id, int) and run_id > 0, f"run_id={run_id} flow_id={flow_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector("input[type=password]", timeout=60000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        # 机器过载时登录 POST 可能耗时数秒：等 URL 真正进入工作台，而不是固定 sleep
        page.wait_for_url("**/#/dashboard", timeout=90000)

        # 1. 监控页 → 最近运行 → 点击运行行 → 详情抽屉出现「打开流程」
        page.goto(BASE + "/#/monitor", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector("h1:has-text('运行监控')", timeout=60000)
        row = page.locator("tr", has_text=flow_name).first
        row.wait_for(timeout=60000)
        row.click()
        page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=30000)
        open_btn = page.locator("[data-testid=run-open-flow]")
        open_btn.wait_for(timeout=30000)
        check("详情抽屉出现「打开流程」按钮", open_btn.is_visible() and "打开流程" in open_btn.inner_text())

        # 2. 点击 → 跳转 #/flows/{flow_id} 编辑器页，流程名匹配，抽屉关闭
        open_btn.click()
        page.wait_for_timeout(800)
        ok_url = f"#/flows/{flow_id}" in page.url
        check("URL 进入 #/flows/{flow_id}", ok_url, page.url)
        drawer_gone = page.locator("[data-testid=run-detail-drawer]").count() == 0
        check("抽屉已关闭", drawer_gone)
        page.wait_for_function(
            """(v) => {
                const el = document.querySelector('input[placeholder="流程名称"]');
                return el && el.value === v;
            }""",
            arg=flow_name,
            timeout=30000,
        )
        check("编辑器流程名称匹配", True, flow_name)

        # 3. 回到监控页再开一次抽屉（往返后按钮仍在）
        page.goto(BASE + "/#/monitor", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector("h1:has-text('运行监控')", timeout=60000)
        row2 = page.locator("tr", has_text=flow_name).first
        row2.wait_for(timeout=60000)
        row2.click()
        page.wait_for_selector("[data-testid=run-open-flow]", timeout=30000)
        check("往返后「打开流程」按钮仍在", page.locator("[data-testid=run-open-flow]").is_visible())
        # 等详情快照拉取完成再 Esc：openRunDetail 先渲染列表行摘要、后置 setRunDetail(full)，
        # 若在 fetch 进行中按 Esc，关闭会被 fetch 回填重新打开（MonitorPage S2 既有竞态，非本卡引入）
        page.wait_for_selector("[data-testid=run-detail-skeleton]", state="detached", timeout=30000)
        page.keyboard.press("Escape")
        page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=10000)

        # 4. 流程已删的旧运行记录：删流程（级联删运行）→ 直插两条「旧记录」
        #    a) flow_id 指向已删流程（流程已删，flow_name 为空）   b) 孤儿记录 flow_id=NULL
        st, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("删除流程（级联清理运行）", st == 204, f"st={st}")
        left = count_runs(flow_id)
        check("流程删除后无残留运行记录", left == 0, f"left={left}")
        dangling_id = insert_run(flow_id, 777)
        orphan_id = insert_run(None, 888)
        check("直插旧记录（悬空 flow_id / 孤儿 NULL）", dangling_id > 0 and orphan_id > 0,
              f"dangling={dangling_id} orphan={orphan_id}")

        # 关键：此刻页面已在 /#/monitor（上一步往返后停留），goto 同 URL 只做 hash 内导航不会刷新，
        # 必须 reload() 强制重新拉取，才能看到直插的新记录
        page.reload(wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector("h1:has-text('运行监控')", timeout=60000)

        # a) 悬空 flow_id 的旧记录 → 无按钮
        drow = page.locator("tr", has_text="777").first
        drow.wait_for(timeout=60000)
        drow.click()
        page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=30000)
        # 等详情快照拉取完成（skeleton 消失）再断言按钮与 Esc，规避 openRunDetail 的 fetch 回填竞态
        page.wait_for_selector("[data-testid=run-detail-skeleton]", state="detached", timeout=30000)
        check("悬空 flow_id 旧记录不显示「打开流程」", page.locator("[data-testid=run-open-flow]").count() == 0)
        page.keyboard.press("Escape")
        page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=10000)

        # b) 孤儿（flow_id=NULL）旧记录 → 无按钮
        orow = page.locator("tr", has_text="888").first
        orow.wait_for(timeout=60000)
        orow.click()
        page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=30000)
        page.wait_for_selector("[data-testid=run-detail-skeleton]", state="detached", timeout=30000)
        check("孤儿记录不显示「打开流程」", page.locator("[data-testid=run-open-flow]").count() == 0)
        page.keyboard.press("Escape")
        page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=10000)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])
        browser.close()

    # 清理
    delete_run_rows([dangling_id, orphan_id])
    _, flows = api("/api/flows", token=token)
    left_flows = [f for f in flows if f["name"].startswith("N2打开流程冒烟")]
    check("清理：无残留测试流程", len(left_flows) == 0, f"left={len(left_flows)}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
