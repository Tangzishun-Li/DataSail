#!/usr/bin/env python3
"""M4 E2E 冒烟：全量运行节点级输出落库 + 运行详情抽屉「节点结果」区

覆盖：
1) 发布流程 + 公开 Webhook 触发运行 → API 断言 FlowRun.node_outputs 为摘要
   （n1 行数/字段/前 N 行预览/status，非 debug 路径也落库）；
2) 大结果 Webhook 运行 → node_outputs 受 64KB 上限保护（__records_dropped__，不撑库）；
3) 失败流程 Webhook 运行 → 失败节点 status=error + 错误信息进快照（定位「挂在哪」）；
4) 监控页打开运行详情抽屉 → 「节点结果」区渲染各节点（id/名称 + 行数 + 预览）、
   失败运行红色「失败」标记 + 节点错误文案；老数据（node_outputs=NULL）显示
   「该运行未保存节点结果」而非报错；
5) 全程 0 JS error；结束清理（删临时流程，运行记录随流程级联删除）。

用法:
  python3 scripts/e2e_runM4_node_outputs.py [base_url] [api_url] [meta_db]
前置: 本分支后端（独立库）+ 前端 dev server（--host 127.0.0.1）已启动。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_m4_node_outputs.db"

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
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def seed():
    """登录 + 清理旧残留 + 建三个流程（成功 12 行 / 大结果 / 失败）。返回 (token, flow_ids)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    ids: dict[str, int] = {}
    for prefix in ("M4冒烟", "M4冒烟大", "M4冒烟败"):
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if f["name"].startswith(prefix):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)

    def mk(name: str, dsl: dict) -> int:
        _, f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
        assert f.get("id"), f
        api(f"/api/flows/{f['id']}/publish", "POST", {}, token)
        return f["id"]

    rows = [{"id": i, "name": f"用户{i}", "city": "杭州" if i % 2 else "上海"} for i in range(1, 13)]
    ids["ok"] = mk(
        f"M4冒烟-{stamp}",
        {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["id", "name", "city"], "rows": rows}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        },
    )
    big_rows = [{"v": f"payload-{i}-" + "x" * 30000} for i in range(20)]  # ~600KB，超 64KB 上限
    ids["big"] = mk(
        f"M4冒烟大-{stamp}",
        {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "大常量", "config": {"fields": ["v"], "rows": big_rows}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        },
    )
    ids["fail"] = mk(
        f"M4冒烟败-{stamp}",
        {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "sql_source", "label": "炸", "config": {"datasource_id": 99999, "sql": "SELECT 1 AS x", "params": {}}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        },
    )
    return token, ids, stamp


def webhook_url(flow_id: int, token: str) -> str:
    _, w = api(f"/api/flows/{flow_id}/webhook", "POST", {}, token)
    return w["url"]


def latest_run(flow_id: int, token: str) -> dict:
    _, resp = api(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
    return resp["items"][0]


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, ids, stamp = seed()
    check("预置 3 个流程（成功/大结果/失败）并发布", len(ids) == 3)

    # ---- 1) 成功 Webhook 运行：node_outputs 摘要落库 ----
    url = webhook_url(ids["ok"], token)
    st, body = api(url, "POST", {"page": 1})
    check("Webhook 触发成功", st == 200, f"status={st}")
    run = latest_run(ids["ok"], token)
    _, detail = api(f"/api/runs/{run['id']}", token=token)
    no = detail.get("node_outputs")
    check(
        "非 debug 运行 node_outputs 非空",
        no is not None and "n1" in no and "n2" in no,
        f"run_id={run['id']}",
    )
    n1 = (no or {}).get("n1", {})
    check("摘要含行数/字段/状态", n1.get("row_count") == 12 and len(n1.get("schema", [])) == 3 and n1.get("status") == "ok")
    check("records 为预览前 10 行", len(n1.get("records", [])) == 10)

    # ---- 2) 大结果：64KB 上限生效 ----
    url_big = webhook_url(ids["big"], token)
    st, _ = api(url_big, "POST", {})
    check("大结果 Webhook 触发成功", st == 200)
    run_big = latest_run(ids["big"], token)
    _, detail_big = api(f"/api/runs/{run_big['id']}", token=token)
    no_big = detail_big.get("node_outputs") or {}
    check(
        "大结果触发 __records_dropped__",
        no_big.get("__records_dropped__") is True and no_big.get("n1", {}).get("records") == [] and no_big.get("n1", {}).get("row_count") == 20,
    )
    size = 0
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        row = conn.execute("SELECT node_outputs FROM flow_runs WHERE id = ?", (run_big["id"],)).fetchone()
        size = len(row[0]) if row and row[0] else 0
    finally:
        conn.close()
    check("大结果落库体积受控（<64KB）", 0 < size < 64 * 1024, f"{size}B")

    # ---- 3) 失败 Webhook 运行：失败节点进快照 ----
    url_fail = webhook_url(ids["fail"], token)
    st, _ = api(url_fail, "POST", {})
    check("失败流程 Webhook 返回失败", st == 400, f"status={st}")
    run_fail = latest_run(ids["fail"], token)
    _, detail_fail = api(f"/api/runs/{run_fail['id']}", token=token)
    no_fail = detail_fail.get("node_outputs") or {}
    n2_fail = no_fail.get("n2", {})
    check(
        "失败节点 status=error + 错误信息进快照",
        n2_fail.get("status") == "error" and "不存在或无权访问" in (n2_fail.get("error") or ""),
        f"error={n2_fail.get('error', '')[:60]}",
    )
    check("失败运行已执行节点保留输出", no_fail.get("n1", {}).get("row_count") == 1)

    # ---- 4) UI：监控页抽屉节点结果区 ----
    ui_failures: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.on("pageerror", lambda e: ui_failures.append(str(e)))
        page.on("console", lambda m: ui_failures.append(m.text) if m.type == "error" else None)
        page.goto(BASE + "/login", wait_until="networkidle")
        page.fill('input[autocomplete="username"]', "admin")
        page.fill('input[autocomplete="current-password"]', "admin123")
        page.click('button[type="submit"]')
        # 轮询等待登录完成（localStorage 出现 token），再进监控页
        page.wait_for_function("() => Object.keys(localStorage).length > 0", timeout=10000)
        page.goto(BASE + "/#/monitor", wait_until="networkidle")
        page.wait_for_selector('[data-testid="recent-runs"] tbody tr', timeout=10000)
        # 最近运行表：按流程名点开成功 Webhook 运行（表无 id 列，流程名唯一）
        ok_row = page.locator(f'[data-testid="recent-runs"] tr:has-text("M4冒烟-{stamp}")').first
        ok_row.click(timeout=10000)
        page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=10000)
        page.wait_for_selector('[data-testid="run-node-results"]', timeout=10000)
        node_sec = page.locator('[data-testid="run-node-results"]')
        check("抽屉出现「节点结果」区", node_sec.is_visible())
        check(
            "节点结果区含 n1/n2 条目",
            page.locator('[data-testid="node-output-n1"]').count() == 1 and page.locator('[data-testid="node-output-n2"]').count() == 1,
        )
        # 打开 n1 折叠：行数 + 预览 + 节点名（DSL label 异步拉取，轮询等齐再断言）
        page.wait_for_selector('[data-testid="node-output-n1"]', timeout=10000)
        page.locator('[data-testid="node-output-n1"] summary').click()
        page.wait_for_function(
            "() => { const el = document.querySelector('[data-testid=node-output-n1]'); return el && el.textContent.includes('12 行') && el.textContent.includes('常量'); }",
            timeout=5000,
        )
        n1_text = page.locator('[data-testid="node-output-n1"]').inner_text()
        check("节点条目含行数/字段数", "12 行" in n1_text and "3 字段" in n1_text, n1_text.splitlines()[0][:60])
        check("节点名来自 DSL label", "常量" in n1_text, n1_text.splitlines()[0][:60])
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # 失败运行：红色失败标记 + 节点错误（先展开失败节点折叠区）
        page.locator(f'[data-testid="recent-runs"] tr:has-text("M4冒烟败-{stamp}")').first.click(timeout=10000)
        page.wait_for_selector('[data-testid="node-output-n2"]', timeout=10000)
        page.locator('[data-testid="node-output-n2"] summary').click()
        page.wait_for_selector('[data-testid="node-error-n2"]', timeout=10000)
        fail_text = page.locator('[data-testid="node-output-n2"]').inner_text()
        check("失败节点红色标记 + 错误文案", "失败" in fail_text and "节点错误" in fail_text, fail_text.splitlines()[0][:60])
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # 老数据优雅降级：直插 node_outputs=NULL 的运行（最新 → 表首行）→ 「该运行未保存节点结果」
        legacy_id = insert_legacy_run(ids["ok"], run["id"])
        page.reload(wait_until="networkidle")  # 刷新最近运行表，让直插的 legacy 运行出现在首行
        page.wait_for_selector('[data-testid="recent-runs"] tbody tr', timeout=10000)
        page.locator(f'[data-testid="recent-runs"] tr:has-text("M4冒烟-{stamp}")').first.click(timeout=10000)
        page.wait_for_selector('[data-testid="run-node-results-missing"]', timeout=10000)
        check(
            "老数据 node_outputs=null 优雅降级提示",
            "该运行未保存节点结果" in page.locator('[data-testid="run-node-results-missing"]').inner_text(),
        )
        browser.close()
    check("全程 0 JS error / console error", len(ui_failures) == 0, "; ".join(ui_failures[:3]))

    # ---- 清理 ----（INTEG-H6 适配：DELETE 软删除 → permanent 彻底删除，级联清运行）
    for fid in ids.values():
        api(f"/api/flows/{fid}", "DELETE", token=token)
        api(f"/api/flows/{fid}/permanent", "DELETE", token=token)
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        gone = conn.execute(
            "SELECT COUNT(*) FROM flow_runs WHERE flow_id IN (?,?,?)", tuple(ids.values())
        ).fetchone()[0]
    finally:
        conn.close()
    check("清理：流程删除级联清运行", gone == 0)

    print(f"\nM4 冒烟完成：{len(passed)} passed / {len(failed)} failed")
    if failed:
        print("失败项：", "；".join(failed))
        raise SystemExit(1)


def insert_legacy_run(flow_id: int, ref_run_id: int) -> int:
    """直插一条 node_outputs=NULL 的旧形状运行（模拟 S2 时代历史数据）。"""
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, cancel_requested, duration_ms, error, row_count, "
            "params_keys, node_outputs, request_params_masked, output_preview, created_at) "
            "VALUES (?, 'v1', NULL, 'open', 'ok', 0, 5, '', 0, '[]', NULL, '{}', '{\"records\": [], \"total\": 0}', datetime('now'))",
            (flow_id,),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


if __name__ == "__main__":
    main()
