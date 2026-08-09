#!/usr/bin/env python3
# UI-T1 截图：列表页 / 编辑器 / 监控页（新设计基座生效后）
# 前置：后端 :8000 + 本 worktree vite :5190 已运行
import json
import os
import sqlite3
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5190"
API = "http://127.0.0.1:8041"
SHOTS = "/Users/litz/codespace/DataSail/.worktrees/t_1a9fd9c9/docs/screenshots/t1-tokens"
META_DB = "/Users/litz/codespace/DataSail/.worktrees/t_1a9fd9c9/backend/datasail.db"


def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def seed():
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("t1-tokens"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"].startswith("t1-tokens"):
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)

    db_path = os.path.join(tempfile.gettempdir(), "datasail_t1_tokens.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL); DELETE FROM orders;"
        "INSERT INTO orders VALUES ('east', 100), ('east', 200), ('west', 50), ('north', 80), ('south', 120);"
    )
    conn.commit()
    conn.close()

    _, ds_row = api("/api/datasources", "POST",
                    {"name": "t1-tokens 销售库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]

    flows = [
        ("t1-tokens 订单统计", [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": [{"name": "city", "type": "string", "required": True}]}},
            {"id": "n2", "type": "sql_source", "label": "查询订单", "config": {"datasource_id": ds_id, "sql": "SELECT city, amount FROM orders WHERE city = '{{city}}'", "params": {"city": "input.city"}}},
            {"id": "n3", "type": "output", "label": "输出结果", "config": {"fields": []}},
        ], [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}]),
        ("t1-tokens 实时监控告警", [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "拉取订单", "config": {"datasource_id": ds_id, "sql": "SELECT city, SUM(amount) AS total FROM orders GROUP BY city", "params": {}}},
            {"id": "n3", "type": "output", "label": "告警输出", "config": {"fields": []}},
        ], [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}]),
        ("t1-tokens 数据清洗管道", [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "原始数据", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM orders", "params": {}}},
            {"id": "n3", "type": "output", "label": "结果输出", "config": {"fields": []}},
        ], [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}]),
    ]
    ids = []
    for name, nodes, edges in flows:
        dsl = {"nodes": nodes, "edges": edges}
        _, f = api("/api/flows", "POST", {"name": name, "description": "2026 现代化 UI 演示流程", "dsl": dsl}, token)
        ids.append(f["id"])
    # 发布第一个并跑几次，制造运行记录
    api(f"/api/flows/{ids[0]}/publish", "POST", token=token)
    for city in ("east", "west", "east", "north"):
        api(f"/api/flows/{ids[0]}/debug-run", "POST", {"params": {"city": city}}, token=token)
    # 直插历史运行记录（昨天/前天）
    try:
        conn = sqlite3.connect(META_DB, timeout=10)
        now = datetime.now(timezone.utc)
        for i, days_ago in enumerate((1, 2)):
            dt = (now - timedelta(days=days_ago)).replace(hour=10, minute=30, second=0, microsecond=0)
            conn.execute(
                "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, row_count, params_keys, node_outputs, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ids[0], "v1", None, "open", "ok", 80 + i * 20, "", 2, "[]", "[]", dt.strftime("%Y-%m-%d %H:%M:%S.%f")))
        conn.commit()
        conn.close()
    except sqlite3.Error as e:
        print("  历史直插跳过:", e)
    return token, ids[0]


def main():
    os.makedirs(SHOTS, exist_ok=True)
    token, flow_id = seed()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        js_errors = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(1500)

        # 1. 列表页
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("h1:has-text('流程')", timeout=10000)
        page.wait_for_timeout(1200)
        page.screenshot(path=f"{SHOTS}/1_flows_list.png")
        print("截图: 1_flows_list.png")

        # 2. 编辑器
        page.goto(BASE + f"/#/flows/{flow_id}")
        page.wait_for_timeout(2500)
        page.screenshot(path=f"{SHOTS}/2_editor.png")
        print("截图: 2_editor.png")

        # 3. 监控页
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
        page.wait_for_timeout(1500)
        page.screenshot(path=f"{SHOTS}/3_monitor.png")
        print("截图: 3_monitor.png")

        print("JS 错误:", js_errors if js_errors else "无")
        browser.close()


if __name__ == "__main__":
    main()
