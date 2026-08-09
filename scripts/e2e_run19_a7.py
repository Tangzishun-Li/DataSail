#!/usr/bin/env python3
"""Run 19 E2E 冒烟：UI-A7 监控页 Top 流程显示名称替代 #id 裸编号

覆盖：
1) 预置流程 + 发布 + 真实开放调用 + 试运行 → Top 流程出现该流程；
2) Top 流程行左侧标签显示流程名（不再有 `#<id>` 前缀装饰），ID 仅存在于 title 悬浮；
3) 卡片内不存在旧式 `#<id> 名称` 前缀形态的标签；
4) 全程 0 JS 错误；
5) 结束清理：删除临时流程 + API Key + 其运行记录（直接 SQLite，防孤儿 #id 回显）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run19_a7.py [base_url] [api_url] [meta_db]
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/a7_smoke.db"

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
    flow_name = f"A7冒烟-{stamp}"
    # 清理旧残留（同名流程 / 同名数据源 / 同名 Key）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"] == flow_name:
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "A7冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("A7冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 建演示数据源 + 流程
    db_path = os.path.join("/tmp", f"datasail_e2e_a7_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.executescript("CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL); DELETE FROM orders; INSERT INTO orders VALUES ('east', 100), ('east', 200), ('west', 50);")
    conn.commit(); conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "A7冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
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
    _, k = api("/api/apikeys", "POST", {"name": "A7冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    return token, flow_id, flow_name, k["key"]


def main():
    token, flow_id, flow_name, api_key = seed_flow()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")

    # 3 次成功开放调用 + 1 次试运行 → Top 流程出现该流程
    for city in ("east", "west", "east"):
        st, body = api(f"/api/open/{flow_id}/v1", "POST", {"city": city}, key=api_key)
        check(f"开放调用 city={city}", st == 200, f"status={st}")
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"city": "east"}}, token=token)
    check("试运行 debug", st == 200, f"status={st}")

    # 确认统计 API 已把该流程放进 top_flows（带 flow_name）
    _, stats = api("/api/stats/overview?days=7", token=token)
    tf = [t for t in stats["top_flows"] if t["flow_id"] == flow_id]
    check("统计 API top_flows 含该流程且返回 flow_name", len(tf) == 1 and tf[0]["flow_name"] == flow_name, str(tf))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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

        # 监控页
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
        page.wait_for_selector("text=Top 流程", timeout=10000)
        page.wait_for_timeout(1200)

        body_text = page.inner_text("body")
        check("Top 流程卡出现", "Top 流程" in body_text)
        check("流程名可见（非 #id）", flow_name in body_text)

        # 定位 Top 流程卡片中的行标签（w-44 截断列）
        card = page.locator(".card", has_text="Top 流程").first
        labels = card.locator("div.w-44")
        n = labels.count()
        check("Top 流程存在行标签", n > 0, f"rows={n}")

        label_texts = [labels.nth(i).inner_text().strip() for i in range(n)]
        my_rows = [t for t in label_texts if t == flow_name]
        check("该流程行标签 = 流程名（无 #id 前缀）", len(my_rows) >= 1, str(label_texts[:5]))

        # 旧式装饰形态 `#<id> 名称`（# 前缀 + 空格 + 名称）必须绝迹；纯 `#<id>` 属后端对已删流程的兜底名，不算 UI 装饰
        prefix_forms = [t for t in label_texts if t != flow_name and t.startswith("#")]
        check("无 `#id 名称` 前缀形态标签", len(prefix_forms) == 0, str(prefix_forms[:5]))

        # 该流程行 title 悬浮含 ID
        title_ok = False
        for i in range(n):
            tt = labels.nth(i).get_attribute("title") or ""
            if labels.nth(i).inner_text().strip() == flow_name and f"#{flow_id}" in tt:
                title_ok = True
        check("ID 仅存在于 title 悬浮", title_ok)

        page.screenshot(path="/tmp/a7-monitor.png", full_page=False)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])

        browser.close()

    # 清理：删 Key / 流程 / 其运行记录（防孤儿 #id 回显到监控页）
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("A7冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "A7冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
            conn.commit()
            left = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
            check("无孤儿运行记录（级联已删或本脚本已清）", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理运行记录", False, str(e))
        finally:
            conn.close()
    else:
        check("清理运行记录", False, f"meta db 不存在: {META_DB}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
