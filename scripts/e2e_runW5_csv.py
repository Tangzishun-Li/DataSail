#!/usr/bin/env python3
"""Run W5 E2E 冒烟：监控页「导出 CSV」一键带出运行记录

覆盖：
1) 预置流程 + 发布 + 真实开放调用 ×3 + 试运行 → 监控页出现记录；
2) 点「导出 CSV」→ 触发下载：文件名 runs_YYYYMMDD_HHMM.csv、内容 UTF-8 带 BOM、
   首行表头（时间/流程名/版本/状态/行数/耗时/触发方式）、含预置流程名与数据行数；
3) 清空运行记录后刷新 → 空态页仍可点导出 → Toast 提示「无数据可导出」；
4) 全程 0 JS 错误；
5) 结束清理：删临时流程 + API Key + 数据源 + 运行记录（直接 SQLite）。

用法:
  python3 scripts/e2e_runW5_csv.py [base_url] [api_url] [meta_db]
"""
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/w5_csv_smoke.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", key: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("X-API-Key", key)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def seed_flow():
    """数据源 + 流程（城市过滤查询）+ 发布 v1 + 正式 Key。返回 (token, flow_id, flow_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"W5导出冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"] == flow_name:
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "W5冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("W5冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 建演示数据源 + 流程
    db_path = os.path.join("/tmp", f"datasail_e2e_w5_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.executescript("CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL); DELETE FROM orders; INSERT INTO orders VALUES ('east', 100), ('east', 200), ('west', 50);")
    conn.commit(); conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "W5冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": [{"name": "city", "type": "string", "required": True}]}},
            {"id": "n2", "type": "sql_source", "label": "查订单", "config": {"datasource_id": ds_id, "sql": "SELECT city, amount FROM orders WHERE city = '{{city}}'", "params": {"city": "input.city"}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    _, k = api("/api/apikeys", "POST", {"name": "W5冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    return token, flow_id, flow_name, k["key"]


def count_runs(flow_id: int) -> int:
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        return conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
    finally:
        conn.close()


def delete_runs(flow_id: int):
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
        conn.commit()
    finally:
        conn.close()


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, flow_id, flow_name, api_key = seed_flow()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")

    # 3 次成功开放调用 + 1 次试运行 → 4 条运行记录（今天，7 天窗口内）
    for city in ("east", "west", "east"):
        st, body = api(f"/api/open/{flow_id}/v1", "POST", {"city": city}, key=api_key)
        check(f"开放调用 city={city}", st == 200, f"status={st}")
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"city": "east"}}, token=token)
    check("试运行 debug", st == 200, f"status={st}")
    n_runs = count_runs(flow_id)
    check("落库 4 条运行记录", n_runs == 4, f"n={n_runs}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # 登录
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(1200)
        check("登录成功", "/flows" in page.url or "流程" in page.content())

        # 监控页：等数据加载完成（Top 流程卡出现）
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
        page.wait_for_selector("text=Top 流程", timeout=10000)
        page.wait_for_timeout(800)

        # 1. 导出 CSV：捕获下载
        with page.expect_download(timeout=15000) as dl_info:
            page.click("button:has-text('导出 CSV')")
        download = dl_info.value
        fname = download.suggested_filename
        check("文件名 runs_YYYYMMDD_HHMM.csv", bool(re.fullmatch(r"runs_\d{8}_\d{4}\.csv", fname)), fname)
        csv_path = download.path()
        raw = open(csv_path, "rb").read()
        check("内容 UTF-8 带 BOM", raw.startswith(b"\xef\xbb\xbf"), f"head={raw[:8]!r}")
        text = raw.decode("utf-8-sig")
        lines = text.strip().split("\r\n") if "\r\n" in text else text.strip().split("\n")
        check("首行表头完整", lines[0] == '"时间","流程名","版本","状态","行数","耗时(ms)","触发方式"', lines[0])
        check("数据行数 = 4", len(lines) - 1 == 4, f"rows={len(lines) - 1}")
        check("含预置流程名", any(flow_name in ln for ln in lines[1:]), lines[1] if len(lines) > 1 else "")
        check("含触发方式列（开放端口/试运行）", any("开放端口" in ln for ln in lines[1:]) and any("试运行" in ln for ln in lines[1:]))
        check("含状态列（成功）", any('"成功"' in ln for ln in lines[1:]))
        check("行数字段有值", any(re.search(r',"\d+","\d+","', ln) for ln in lines[1:]))

        # 2. 空列表：清空运行记录 → 刷新 → 空态页导出提示
        delete_runs(flow_id)
        page.click("button:has-text('刷新')")
        page.wait_for_selector("text=还没有运行记录", timeout=10000)
        page.wait_for_timeout(500)
        page.click("button:has-text('导出 CSV')")
        page.wait_for_selector("text=无数据可导出", timeout=5000)
        check("空列表导出提示「无数据可导出」", True)

        page.screenshot(path="/tmp/w5-csv-monitor.png", full_page=False)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])

        browser.close()

    # 清理：删 Key / 流程 / 数据源（运行记录已删）
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("W5冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "W5冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    check("清理：无残留运行记录", count_runs(flow_id) == 0, f"left={count_runs(flow_id)}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
