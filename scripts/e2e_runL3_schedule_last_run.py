#!/usr/bin/env python3
"""L3 定时任务「上次运行」反馈 E2E 冒烟：成功绿 / 失败红 / 从未运行灰点 + 点击徽标看详情

覆盖（对照验收清单）：
1) 建调度 → 从未运行：列表「上次运行」列显示灰点「—」；
2) 手动触发一次成功 → 徽标变「成功」绿 + 相对时间（刚刚）+ 耗时；
3) 同一流程第二个调度不串扰（仍为从未运行）；
4) 手动触发一次失败（删外部表）→ 徽标变「失败」红；
5) 点击成功徽标 → RunDetailDrawer 打开「运行详情 #id」，含成功徽标与耗时；
6) 点击失败徽标 → 抽屉展示红色错误块；
7) 全程 0 JS error；结束清理测试调度/流程/数据源。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runL3_schedule_last_run.py [base_url] [api_url]
前置: 后端 :8013 + vite :5198 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8013）
"""
import json
import os
import sqlite3
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5198"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "l3-schedule-last-run")
PREFIX = "l3-lastrun"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


EXT_DB = "/tmp/l3_smoke_ext.db"


def seed(token: str) -> dict:
    """外部库（customers 2 行）+ 数据源 + 已发布流程 + 两个同流程调度。返回 {flow_id, sid_a, sid_b}。"""
    if os.path.exists(EXT_DB):
        os.remove(EXT_DB)
    conn = sqlite3.connect(EXT_DB)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
        """
    )
    conn.commit()
    conn.close()

    ds = api("/api/datasources", "POST", {"name": f"{PREFIX} 库", "db_type": "sqlite",
                                          "options": {"path": EXT_DB}}, token=token)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户", "config": {
                "datasource_id": ds["id"],
                "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                "params": {"city": "input.city"}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    flow = api("/api/flows", "POST", {"name": f"{PREFIX} 流程", "description": "", "dsl": dsl}, token=token)
    api(f"/api/flows/{flow['id']}/publish", "POST", token=token)
    sa = api("/api/schedules", "POST", {"name": f"{PREFIX} 任务A", "flow_id": flow["id"], "version": "v1",
                                        "cron": "0 9 * * *", "params": {"city": "Beijing"}, "enabled": True}, token=token)
    sb = api("/api/schedules", "POST", {"name": f"{PREFIX} 任务B", "flow_id": flow["id"], "version": "v1",
                                        "cron": "0 9 * * *", "params": {"city": "Shanghai"}, "enabled": True}, token=token)
    return {"flow_id": flow["id"], "sid_a": sa["id"], "sid_b": sb["id"], "ds_id": ds["id"]}


def cleanup(token: str):
    for s in api("/api/schedules", token=token):
        if s["name"].startswith(PREFIX):
            api(f"/api/schedules/{s['id']}", "DELETE", token=token)
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    for d in api("/api/datasources", token=token):
        if d["name"].startswith(PREFIX):
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)


def schedule_row(page, name: str):
    """表格中该调度所在行。"""
    return page.locator("table.tbl tbody tr", has_text=name)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    ctx = seed(token)
    sid_a, sid_b = ctx["sid_a"], ctx["sid_b"]
    try:
        # ---------- API 层：成功 / 失败 / 隔离 ----------
        list_a = next(s for s in api("/api/schedules", token=token) if s["id"] == sid_a)
        list_b = next(s for s in api("/api/schedules", token=token) if s["id"] == sid_b)
        check("API：从未运行 → last_status=None", list_a["last_status"] is None and list_a["last_run_id"] is None)

        ra = api(f"/api/schedules/{sid_a}/run", "POST", token=token)
        check("API：任务A 运行成功（2 行）", ra.get("ok") is True and ra.get("row_count") == 2, str(ra.get("row_count")))
        list_a = next(s for s in api("/api/schedules", token=token) if s["id"] == sid_a)
        list_b = next(s for s in api("/api/schedules", token=token) if s["id"] == sid_b)
        check("API：A last_status=ok + 时长", list_a["last_status"] == "ok" and list_a["last_duration_s"] is not None)
        check("API：B 同流程不串扰（仍 None）", list_b["last_status"] is None)

        # 删外部表 → B 运行失败
        conn = sqlite3.connect(EXT_DB)
        conn.execute("DROP TABLE customers")
        conn.commit()
        conn.close()
        rb = api(f"/api/schedules/{sid_b}/run", "POST", token=token)
        check("API：任务B 运行失败", rb.get("ok") is False, str(rb.get("error"))[:60])
        list_b = next(s for s in api("/api/schedules", token=token) if s["id"] == sid_b)
        check("API：B last_status=error 透传", list_b["last_status"] == "error" and list_b["last_run_id"] is not None)

        # ---------- UI 层 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            c = browser.new_context(viewport={"width": 1600, "height": 950})
            page = c.new_page()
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
            page.wait_for_selector("text=定时任务", timeout=10000)
            page.wait_for_selector("table.tbl tbody tr", timeout=10000)

            row_a = schedule_row(page, f"{PREFIX} 任务A")
            row_b = schedule_row(page, f"{PREFIX} 任务B")
            check("UI：表头含「上次运行」列", page.locator("table.tbl thead th", has_text="上次运行").count() == 1)

            # A 成功徽标（绿 badge + 刚刚 + 耗时），B 失败徽标（红）
            badge_a = row_a.locator("td:nth-child(6) button.badge")
            badge_b = row_b.locator("td:nth-child(6) button.badge")
            check("UI：A 成功徽标", badge_a.count() == 1 and "成功" in badge_a.inner_text() and "刚刚" in badge_a.inner_text(),
                  badge_a.inner_text() if badge_a.count() else "none")
            check("UI：B 失败徽标", badge_b.count() == 1 and "失败" in badge_b.inner_text(),
                  badge_b.inner_text() if badge_b.count() else "none")
            page.screenshot(path=f"{SHOTS}/1_list_badges.png")

            # 点击 A 徽标 → 抽屉：运行详情 #id + 成功
            run_a_id = list_a["last_run_id"]
            badge_a.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            drawer = page.locator("[data-testid=run-detail-drawer]")
            check("UI：抽屉标题 运行详情 #id", f"运行详情 #{run_a_id}" in drawer.inner_text(),
                  drawer.inner_text()[:40].replace("\n", " "))
            page.wait_for_selector("[data-testid=run-detail-skeleton]", state="detached", timeout=10000)
            check("UI：抽屉成功徽标 + 耗时", "成功" in drawer.inner_text() and "耗时" in drawer.inner_text())
            page.screenshot(path=f"{SHOTS}/2_drawer_ok.png")
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=5000)

            # 点击 B 徽标 → 抽屉：失败 + 红色错误块
            badge_b.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            drawer = page.locator("[data-testid=run-detail-drawer]")
            page.wait_for_selector("[data-testid=run-detail-skeleton]", state="detached", timeout=10000)
            check("UI：抽屉失败徽标", "失败" in drawer.inner_text())
            err = page.locator("[data-testid=run-detail-error]")
            check("UI：抽屉错误块可见", err.count() == 1 and "no such table" in err.inner_text().lower(),
                  err.inner_text()[:60] if err.count() else "none")
            page.screenshot(path=f"{SHOTS}/3_drawer_error.png")

            check("0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  "; ".join((js_errors + page_errors)[:3]))
            browser.close()
    finally:
        cleanup(token)
        if os.path.exists(EXT_DB):
            os.remove(EXT_DB)

    print(f"\n===== L3 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
