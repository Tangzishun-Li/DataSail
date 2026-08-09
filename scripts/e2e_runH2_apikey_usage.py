#!/usr/bin/env python3
"""H2 E2E 冒烟：API Key 使用审计 — last_used_at 列表展示与排序。

覆盖：
1) UI 建两个 Key（A/B）→ 列表均显示灰色「从未使用」；
2) 用 Key A 调一次开放端口（Bearer）→ 回列表刷新，A 显示「刚刚/分钟前」，B 仍「从未使用」；
3) 「最近使用」排序开关：打开后 A 排到 B 前面（未使用垫底）；
4) 全程 0 JS error / pageerror；结束清理（删 Key/流程/数据源/临时库）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH2_apikey_usage.py [base_url] [api_url]
前置: 本分支后端 + 前端已启动。
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5184"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8041"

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


def main():
    stamp = str(int(time.time()))
    name_a = f"H2冒烟-A-{stamp}"
    name_b = f"H2冒烟-B-{stamp}"
    ext_db = f"/private/tmp/ds_h2_ext_{stamp}.db"
    flow_id = None
    ds_id = None
    key_ids: list[int] = []

    # ============ 0. API 造数：登录 + 外部库 + 数据源 + 流程 + 发布 ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("admin 登录（API）", bool(token))

    conn = sqlite3.connect(ext_db)
    conn.executescript(
        "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
        "INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');"
        "INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');"
    )
    conn.commit()
    conn.close()

    _, ds = api("/api/datasources", "POST", {"name": f"H2源-{stamp}", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds_id = ds.get("id")
    check("创建临时数据源", bool(ds_id), f"id={ds_id}")
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户",
             "config": {"datasource_id": ds_id, "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                        "params": {"city": "input.city"}}},
            {"id": "n2", "type": "output", "label": "输出",
             "config": {"mapping": {"count": {"type": "count", "node": "n1"}}}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": f"H2流程-{stamp}", "dsl": dsl}, token=token)
    flow_id = f.get("id")
    check("创建临时流程", bool(flow_id), f"id={flow_id}")
    st_pub, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check("发布流程 v1", st_pub == 200, f"status={st_pub}")
    if not (ds_id and flow_id and st_pub == 200):
        print("  终止：造数失败")
        sys.exit(1)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 1. 登录 → API Key 页 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("h1:has-text('API Key')", timeout=10000)
        check("登录并进入 API Key 页", True)

        # ============ 2. UI 建 Key A / B，均显示「从未使用」 ============
        def create_key(name: str, prev_key: str = "") -> str:
            page.fill("input[placeholder*='Key 名称']", name)
            page.click("button:has-text('创建 Key')")
            if prev_key:
                # 等新 banner 出现（明文已变化，避免读到上一个 Key）
                page.wait_for_function(
                    "(prev) => { const c = document.querySelector('div.ds-pop code'); return c && c.innerText.trim() !== prev; }",
                    arg=prev_key,
                    timeout=10000,
                )
            else:
                page.wait_for_selector("div.ds-pop code", timeout=10000)
            raw = page.locator("div.ds-pop code").inner_text().strip()
            return raw

        raw_a = create_key(name_a)
        check("UI 创建 Key A（含明文展示）", raw_a.startswith("ds_"), raw_a[:12] + "…")
        raw_b = create_key(name_b, prev_key=raw_a)
        check("UI 创建 Key B（含明文展示）", raw_b.startswith("ds_"), raw_b[:12] + "…")

        row_a = page.locator(f"tr:has-text('{name_a}')")
        row_b = page.locator(f"tr:has-text('{name_b}')")
        check("新建 Key A 显示灰色「从未使用」", row_a.locator("text=从未使用").count() > 0)
        check("新建 Key B 显示灰色「从未使用」", row_b.locator("text=从未使用").count() > 0)

        # ============ 3. 用 Key A 调开放端口 ============
        code, body = api(
            f"/api/open/{flow_id}/v1",
            "POST",
            {"city": "Beijing"},
            token=raw_a,  # 开放端口用 API Key 而非登录态
        )
        check("Key A 调开放端口 200", code == 200, f"status={code} count={body.get('result', {}).get('count')}")

        # ============ 4. 回列表：A 显示最近使用，B 仍从未使用 ============
        page.reload()
        page.wait_for_selector(f"tr:has-text('{name_a}')", timeout=10000)
        page.wait_for_timeout(600)  # 等列表请求落地
        row_a = page.locator(f"tr:has-text('{name_a}')")
        row_b = page.locator(f"tr:has-text('{name_b}')")
        cell_a = row_a.inner_text()
        check("Key A 最近使用已更新（刚刚/分钟前）", "从未使用" not in cell_a and ("刚刚" in cell_a or "分钟前" in cell_a), cell_a.replace("\n", " | "))
        check("Key B 仍显示「从未使用」", row_b.locator("text=从未使用").count() > 0)

        # ============ 5. 「最近使用」排序开关 ============
        sort_btn = page.locator("th button[aria-pressed]")
        check("排序开关存在", sort_btn.count() == 1)
        sort_btn.click()
        page.wait_for_timeout(300)
        check("点击后开关进入按最近使用排序", sort_btn.get_attribute("aria-pressed") == "true")
        rows = page.locator("tbody tr").all_inner_texts()
        idx_a = next((i for i, t in enumerate(rows) if name_a in t), -1)
        idx_b = next((i for i, t in enumerate(rows) if name_b in t), -1)
        check("使用过的 Key A 排在未使用的 B 前", 0 <= idx_a < idx_b, f"idx_a={idx_a} idx_b={idx_b}")
        # 还原排序，避免影响其它状态
        sort_btn.click()
        page.wait_for_timeout(200)

        # ============ 6. 收尾 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 清理：删 Key / 流程 / 数据源 / 临时库 ============
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k.get("name") in (name_a, name_b):
            code, _ = api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
            key_ids.append(k["id"])
            check(f"清理 Key「{k['name']}」", code in (200, 204), f"code={code}")
    if flow_id:
        code, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("清理临时流程", code in (200, 204), f"code={code}")
    if ds_id:
        code, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        check("清理临时数据源", code in (200, 204), f"code={code}")
    import os
    if os.path.exists(ext_db):
        os.remove(ext_db)

    print(f"\n===== H2 API Key 使用审计冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
