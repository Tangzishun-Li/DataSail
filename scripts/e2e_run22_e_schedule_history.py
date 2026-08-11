#!/usr/bin/env python3
"""Run22-E 调度运行历史查看冒烟：2 条调度各若干运行 → 行内「历史」按钮 → 抽屉列表/分页/详情。

覆盖（验收标准 ≥15 断言）：
1) seed：数据源 + 流程（发布 v1）；调度 S1 跑 23 次、S2 跑 3 次；
2) S1 行「历史」按钮 → 抽屉出现：标题/共 23 次运行；首屏 20 行（新→旧，首行 #max_id）；
3) 「加载更早（还剩 3 条）」→ 点击追加 → 23 行 + 按钮消失 + 「已显示全部（23 条）」；
4) 点击行 → RunDetailDrawer 打开（运行详情 #id）；Esc 先关详情、历史抽屉仍在；再 Esc 关历史抽屉；
5) S2 行「历史」→ 抽屉 3 条（无分页按钮，直接已显示全部）；
6) API 直连：schedule_id 过滤 total 精确 / limit+offset 分页 / 不存在 id 空列表；
7) 全程 0 JS error；结束清理（删调度/流程/数据源/临时库）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_e_schedule_history.py [base_url] [api_url] [meta_db]
前置: 本分支后端(8023) + 前端(5184) 已启动（独立库 /tmp/datasail_run22e.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5184"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8023"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run22e.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def seed() -> tuple:
    """造 2 条调度各若干运行。返回 (token, s1, s2, s1_last_id, s2_second_id)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    prefix = f"E历冒烟{stamp}"

    # 清理旧残留（上轮失败遗留：调度/流程/数据源 + 历史运行记录一并清空，
    # 删除调度不级联 FlowRun，残留记录会让本次 total 断言翻倍）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("E历冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds_all = api("/api/datasources", token=token)
    for d in ds_all:
        if d["name"].startswith("E历冒烟库"):
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, scheds = api("/api/schedules", token=token)
    for s in scheds:
        if s["name"].startswith("E历冒烟"):
            api(f"/api/schedules/{s['id']}", "DELETE", token=token)
    conn = sqlite3.connect(META_DB)
    conn.execute("DELETE FROM flow_runs")
    conn.commit()
    conn.close()

    # 外部库 + 数据源
    db_path = os.path.join("/tmp", f"datasail_run22e_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT)")
    conn.executemany(
        "INSERT INTO customers (name, city) VALUES (?, ?)",
        [("Alice", "Beijing"), ("Bob", "Shanghai"), ("Carol", "Guangzhou")],
    )
    conn.commit()
    conn.close()
    _, ds = api("/api/datasources", "POST", {"name": "E历冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds["id"]

    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户", "config": {
                "datasource_id": ds_id,
                "sql": "SELECT name, city FROM customers WHERE city = '{{city}}'",
                "params": {"city": "input.city"},
            }},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": f"E历冒烟流程-{stamp}", "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)

    s1 = api("/api/schedules", "POST", {"name": "E历冒烟S1", "flow_id": flow_id, "version": "v1",
                                        "cron": "0 9 * * *", "params": {"city": "Beijing"}, "enabled": True}, token)[1]
    s2 = api("/api/schedules", "POST", {"name": "E历冒烟S2", "flow_id": flow_id, "version": "v1",
                                        "cron": "30 9 * * *", "params": {"city": "Shanghai"}, "enabled": False}, token)[1]
    for _ in range(23):
        r = api(f"/api/schedules/{s1['id']}/run", "POST", token=token)
        assert r[0] == 200, r
    for _ in range(3):
        r = api(f"/api/schedules/{s2['id']}/run", "POST", token=token)
        assert r[0] == 200, r
    _, runs1 = api(f"/api/runs?schedule_id={s1['id']}", token=token)
    _, runs2 = api(f"/api/runs?schedule_id={s2['id']}", token=token)
    assert runs1["total"] == 23 and runs2["total"] == 3, (runs1["total"], runs2["total"])
    s1_last_id = runs1["items"][0]["id"]
    s2_second_id = runs2["items"][1]["id"]
    s2_first_id = runs2["items"][-1]["id"]
    return token, s1, s2, s1_last_id, s2_second_id, s2_first_id, db_path, flow_id


def cleanup(token: str, s1: dict, s2: dict, flow_id: int, db_path: str):
    for s in (s1, s2):
        api(f"/api/schedules/{s['id']}", "DELETE", token=token)
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    _, ds_all = api("/api/datasources", token=token)
    for d in ds_all:
        if d["name"].startswith("E历冒烟库"):
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    if os.path.exists(db_path):
        os.remove(db_path)


def main():
    token, s1, s2, s1_last_id, s2_second_id, s2_first_id, db_path, flow_id = seed()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

        try:
            # ============ 0. UI 登录 → 调度页 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_selector("text=定时任务", timeout=10000)
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector(f"tr:has-text('{s1['name']}')", timeout=10000)
            check("调度页加载出 S1 行", True)

            # ============ 1. S1 行内「历史」按钮 → 抽屉 ============
            s1_row = page.locator(f"tr:has-text('{s1['name']}')")
            s1_row.locator("button:has-text('历史')").first.click()
            page.wait_for_selector('[data-testid="run-history-drawer"]', timeout=8000)
            drawer = page.locator('[data-testid="run-history-drawer"]')
            check("历史抽屉打开", drawer.count() == 1)
            check("标题含任务名", s1["name"] in drawer.inner_text(), drawer.inner_text()[:60])
            page.wait_for_function(
                "document.querySelectorAll('[data-testid^=run-history-row-]').length === 20", timeout=8000
            )
            rows = page.locator('[data-testid^="run-history-row-"]')
            check("首屏正好 20 行", rows.count() == 20, str(rows.count()))
            first_txt = rows.first.inner_text()
            check("首行是最新运行 #max_id", f"#{s1_last_id}" in first_txt, first_txt[:80])
            check("头部统计共 23 次运行", "共 23 次运行" in drawer.inner_text())

            # 状态徽标：首行成功
            check("首行状态徽标=成功", "成功" in first_txt, first_txt[:60])

            # ============ 2. 分页：加载更早 ============
            btn = page.locator('[data-testid="run-history-load-more"]')
            check("「加载更早」按钮存在", btn.count() == 1, btn.inner_text() if btn.count() else "")
            check("按钮文案带剩余数", "还剩 3 条" in btn.inner_text(), btn.inner_text())
            btn.click()
            page.wait_for_function(
                "document.querySelectorAll('[data-testid^=run-history-row-]').length === 23", timeout=8000
            )
            check("追加后共 23 行", rows.count() == 23, str(rows.count()))
            check("按钮消失", page.locator('[data-testid="run-history-load-more"]').count() == 0)
            end = page.locator('[data-testid="run-history-end"]')
            check("显示已显示全部(23)", end.count() == 1 and "已显示全部（23 条）" in end.inner_text(), end.inner_text())

            # ============ 3. 点击行 → 详情抽屉 ============
            rows.first.click()
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=8000)
            detail = page.locator('[data-testid="run-detail-drawer"]')
            check("详情抽屉打开", detail.count() == 1)
            check("详情标题含运行 id", f"运行详情 #{s1_last_id}" in detail.inner_text(), detail.inner_text()[:80])

            # Esc 先关详情（历史抽屉保留）
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            check("Esc 关详情后历史抽屉仍在", page.locator('[data-testid="run-history-drawer"]').count() == 1)
            check("详情抽屉已关闭", page.locator('[data-testid="run-detail-drawer"]').count() == 0)

            # 再 Esc 关历史抽屉
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            check("再 Esc 关闭历史抽屉", page.locator('[data-testid="run-history-drawer"]').count() == 0)

            # ============ 4. S2 行 → 抽屉 3 条（无分页按钮） ============
            s2_row = page.locator(f"tr:has-text('{s2['name']}')")
            s2_row.locator("button:has-text('历史')").first.click()
            page.wait_for_selector('[data-testid="run-history-drawer"]', timeout=8000)
            page.wait_for_function(
                "document.querySelectorAll('[data-testid^=run-history-row-]').length === 3", timeout=8000
            )
            check("S2 抽屉正好 3 行", page.locator('[data-testid^="run-history-row-"]').count() == 3)
            check("S2 无加载更早按钮", page.locator('[data-testid="run-history-load-more"]').count() == 0)
            check("S2 显示已显示全部(3)", "已显示全部（3 条）" in page.locator('[data-testid="run-history-end"]').inner_text())
            second_txt = page.locator('[data-testid^="run-history-row-"]').nth(1).inner_text()
            check("S2 第二行为倒数第二次 #id", f"#{s2_second_id}" in second_txt, second_txt[:80])
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # ============ 5. API 直连断言 ============
            st, r = api(f"/api/runs?schedule_id={s1['id']}", token=token)
            check("API S1 total=23", st == 200 and r["total"] == 23, str(r.get("total")))
            check("API 全部 source=schedule", all(it["source"] == "schedule" for it in r["items"]))
            st, r = api(f"/api/runs?schedule_id={s2['id']}&limit=2&offset=1", token=token)
            check("API S2 limit2 offset1 → 2 条 total=3",
                  st == 200 and len(r["items"]) == 2 and r["total"] == 3)
            st, r = api(f"/api/runs?schedule_id={s2['id']}&limit=1&offset=2", token=token)
            check("API S2 翻到最后一页 → 最早那条",
                  st == 200 and len(r["items"]) == 1 and r["items"][0]["id"] == s2_first_id)
            st, r = api("/api/runs?schedule_id=99999", token=token)
            check("API 不存在 id → 空", st == 200 and r["total"] == 0 and r["items"] == [])
            # 不带 source 也强制 schedule（防御双条件）
            st, r = api(f"/api/runs?schedule_id={s1['id']}", token=token)
            check("API 不传 source 也只返回 schedule 来源", all(it["source"] == "schedule" for it in r["items"]))
        finally:
            cleanup(token, s1, s2, flow_id, db_path)
            browser.close()

    check("全程 0 JS 错误", len(js_errors) == 0, "; ".join(js_errors[:3]))
    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
