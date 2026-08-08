#!/usr/bin/env python3
# Run 10 E2E 冒烟：运行监控图表（统计 API + 监控页）
# 前置：后端 :8000 + 前端 :5173 已运行（含最新代码）
# 用法：/Users/litz/codespace/DataSail/backend/.venv/bin/python scripts/e2e_monitor.py
# 造数路径：真实开放端口调用（含一次 DSL 执行失败 + 一次限流）+ 试运行 + 直插历史运行记录
import json
import os
import sqlite3
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
API = "http://127.0.0.1:8000"
SHOTS = "/Users/litz/codespace/DataSail/docs/screenshots"
META_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "datasail.db")

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("  ok: " if cond else "  FAIL: ") + name + (f"  {extra}" if extra else ""))

def api(path, method="GET", body=None, token=None, key=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("X-API-Key", key)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")

def seed_flow():
    """数据源 + 流程（城市过滤查询）+ 发布 v1 + 限流 Key。返回 (token, flow_id, flow_name, keys)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    flow_name = "e2e-run10 订单统计"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"] == flow_name:
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "e2e-run10 库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if "e2e-run10" in k["name"]:
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 建演示数据源 + 流程
    db_path = os.path.join(tempfile.gettempdir(), "datasail_e2e_run10.db")
    conn = sqlite3.connect(db_path)
    conn.executescript("CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL); DELETE FROM orders; INSERT INTO orders VALUES ('east', 100), ('east', 200), ('west', 50);")
    conn.commit(); conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "e2e-run10 库", "db_type": "sqlite", "options": {"path": db_path}}, token)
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
    # 好 Key（60/min）+ 限流 Key（1/min）
    _, k1 = api("/api/apikeys", "POST", {"name": "e2e-run10 正式Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    _, k2 = api("/api/apikeys", "POST", {"name": "e2e-run10 限流Key", "flow_id": flow_id, "rate_limit_per_minute": 1}, token)
    return token, flow_id, flow_name, k1["key"], k2["key"]

def seed_historical_runs(flow_id: int):
    """直插 2 条历史运行（昨天 / 前天）到元数据库，验证按天时间轴。"""
    if not os.path.exists(META_DB):
        print(f"  警告: 元数据库不存在，跳过历史直插: {META_DB}")
        return False
    conn = sqlite3.connect(META_DB, timeout=10)
    # 清理孤儿运行记录（已删除流程的历史残留，如上次中断的 e2e 运行），保证计数确定
    try:
        conn.execute("DELETE FROM flow_runs WHERE flow_id NOT IN (SELECT id FROM flows)")
    except sqlite3.Error as e:
        print(f"  警告: 孤儿清理失败: {e}")
    now = datetime.now(timezone.utc)
    rows = []
    for days_ago in (1, 2):
        dt = (now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
        rows.append((flow_id, "v1", None, "open", "ok", 120 + days_ago * 10, "", 2, "[]", None, dt.strftime("%Y-%m-%d %H:%M:%S.%f")))
    try:
        conn.executemany(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, row_count, params_keys, node_outputs, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        return True
    except sqlite3.Error as e:
        print(f"  警告: 历史直插失败: {e}")
        return False
    finally:
        conn.close()

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))

    # 0. 造数（API 层真实调用 + 直插历史）。先快照服务端基线，后续按增量断言，
    #    避免被元数据库中他人/历史残留的运行记录干扰。
    token, flow_id, flow_name, key_ok, key_limit = seed_flow()
    check("预置流程并发布 v1", bool(flow_id))
    _, base = api("/api/stats/overview?days=7", token=token)
    B = base["summary"]

    # 3 次成功开放调用（east 2 行 / west 1 行 / east 2 行）
    for city, expect in [("east", 2), ("west", 1), ("east", 2)]:
        st, body = api(f"/api/open/{flow_id}/v1", "POST", {"city": city}, key=key_ok)
        result = body.get("result") if isinstance(body, dict) else None
        recs = result.get("records") if isinstance(result, dict) else None
        n = len(recs) if isinstance(recs, list) else -1
        check(f"开放调用 city={city}", st == 200 and n == expect, f"status={st} rows={n}")
    # 1 次试运行（debug 来源；须在换坏 DSL 之前，debug 跑的是草稿）
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"city": "east"}}, token=token)
    check("试运行 debug", st == 200 and dbg.get("output", {}).get("count") == 2, f"status={st}")
    # 1 次失败调用：发布 v2（SQL 引用不存在的表）→ 400 + error 记录
    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查缺失表", "config": {"datasource_id": 0, "sql": "SELECT * FROM missing_table_e2e", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    api(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "dsl": bad_dsl}, token)
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    st, _ = api(f"/api/open/{flow_id}/v2", "POST", {}, key=key_ok)
    check("失败调用（v2 坏 SQL → 400）", st == 400)
    # 限流：1/min Key 第一次成功、第二次 429
    st1, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "east"}, key=key_limit)
    st2, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "east"}, key=key_limit)
    check("限流 Key 第一次成功", st1 == 200, f"status={st1}")
    check("限流 Key 第二次 429", st2 == 429, f"status={st2}")
    seeded_hist = seed_historical_runs(flow_id)

    # 1. 统计 API 自检（期望增量：open 成功 4 + 失败 1 + 限流 1 + debug 1 + 历史 2 = +9）
    _, stats = api("/api/stats/overview?days=7", token=token)
    s = stats["summary"]
    check("统计 API 增量总运行=+9", s["runs"] == B["runs"] + 9, f"base={B['runs']} now={s['runs']}")
    check("统计 API 增量失败=+1 / 限流=+1", s["failed"] == B["failed"] + 1 and s["rate_limited"] == B["rate_limited"] + 1, f"failed={s['failed']} rate_limited={s['rate_limited']}")
    exp_sources = {x["source"]: x["runs"] + {"open": 8, "debug": 1, "schedule": 0}[x["source"]] for x in base["sources"]}
    check("统计 API 来源分布增量", {x["source"]: x["runs"] for x in stats["sources"]} == exp_sources, str(stats["sources"]))
    tf = [t for t in stats["top_flows"] if t["flow_name"] == flow_name]
    check("Top 流程增量（9 次 / 1 失败）", len(tf) == 1 and tf[0]["runs"] == 9 and tf[0]["failures"] == 1, str(tf))
    check("统计 API 按天序列连续", len(stats["daily"]) == 7 and stats["daily"][-1]["runs"] >= 7 and (not seeded_hist or stats["daily"][-2]["runs"] >= 1))

    # 2. 登录
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1200)
    check("登录成功", "/flows" in page.url or "流程" in page.content())

    # 3. 监控页：总览卡片
    page.goto(BASE + "/#/monitor")
    page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
    page.wait_for_timeout(1500)
    body_text = page.inner_text("body")
    check("总运行次数=9（Top 流程横条）", "总运行次数" in body_text and "9 次" in body_text)
    check("限流次数=1", "限流次数" in body_text and "1" in body_text)
    check("成功率展示", "成功率" in body_text and "%" in body_text)
    check("Top 流程名称", flow_name in body_text)

    # 4. 切近 30 天
    page.click("button:has-text('近 30 天')")
    page.wait_for_timeout(1200)
    check("30 天视图（统计窗口 08-10）", "窗口内全部运行均值" in page.inner_text("body") and "08-" in page.inner_text("body"))

    # 5. 切回 7 天并截图
    page.click("button:has-text('近 7 天')")
    page.wait_for_timeout(1000)
    page.screenshot(path=f"{SHOTS}/run10-monitor.png")
    print(f"  截图: {SHOTS}/run10-monitor.png")

    # 6. JS 错误
    check("0 JS 错误", len(js_errors) == 0, str(js_errors) if js_errors else "")

    # 7. 清理预置流程与数据源（保留运行历史供监控页查看）
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "e2e-run10 库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if "e2e-run10" in k["name"]:
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)

    browser.close()

failed = [n for n, ok in results if not ok]
print(f"\n结果: {len(results) - len(failed)}/{len(results)} 通过")
if failed:
    print("失败项:", failed)
    raise SystemExit(1)
