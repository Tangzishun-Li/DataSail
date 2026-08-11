#!/usr/bin/env python3
"""O7 E2E 冒烟：API Key 轮换（rotate）— 同元数据换新密钥体。

覆盖：
1) UI 创建 Key（API 造数后刷新列表）→ 行内「轮换」按钮存在；
2) 点「轮换」→ 确认弹窗（「将生成新 Key…旧 Key 立即失效」）→ 确认；
3) 弹窗关闭后新 Key 明文一次性展示（标题含「轮换成功」）+ 复制按钮 → 复制成功反馈；
4) API 层断言：旧密钥体调 /api/open 401，新密钥体 200；元数据（作用域/限流/名称）不变；
5) 全程 0 JS error / pageerror；结束清理（删 Key/流程/数据源/临时库）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runO7_rotate.py [base_url] [api_url]
前置: 本分支后端 + 前端已启动。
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
    name = f"O7冒烟-{stamp}"
    ext_db = f"/private/tmp/ds_o7_ext_{stamp}.db"
    flow_id = None
    ds_id = None
    key_id = None

    # ============ 0. API 造数：登录 + 外部库 + 数据源 + 流程 + 发布 + Key ============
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

    _, ds = api("/api/datasources", "POST", {"name": f"O7源-{stamp}", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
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
    _, f = api("/api/flows", "POST", {"name": f"O7流程-{stamp}", "dsl": dsl}, token=token)
    flow_id = f.get("id")
    check("创建临时流程", bool(flow_id), f"id={flow_id}")
    st_pub, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check("发布流程 v1", st_pub == 200, f"status={st_pub}")

    # API 建 Key（绑定流程作用域 + 自定义限流，用于验证元数据保留）
    st_key, created = api(
        "/api/apikeys",
        "POST",
        {"name": name, "flow_id": flow_id, "rate_limit_per_minute": 7},
        token=token,
    )
    key_id = created.get("id")
    old_key = created.get("key", "")
    check("API 创建待轮换 Key", st_key == 201 and old_key.startswith("ds_"), f"id={key_id}")
    if not (ds_id and flow_id and st_pub == 200 and key_id):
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
        row = page.locator(f"tr:has-text('{name}')")
        row.wait_for(timeout=10000)
        check("登录并进入 API Key 页，列表含待轮换 Key", True)

        # ============ 2. 行内「轮换」按钮 → 确认弹窗 ============
        row.hover()
        page.wait_for_timeout(200)
        rotate_btn = row.locator("button:has-text('轮换')")
        check("行内「轮换」按钮可见", rotate_btn.count() == 1)
        rotate_btn.click()
        dlg = page.locator('div[role=dialog][aria-label="轮换 API Key"]')
        dlg.wait_for(timeout=10000)
        dlg_text = dlg.inner_text()
        check("确认弹窗出现且含失效提示", "旧 Key 立即失效" in dlg_text, dlg_text.replace("\n", " | ")[:60])
        dlg.locator("button:has-text('轮换')").click()

        # ============ 3. 新 Key 明文一次性展示 + 复制 ============
        banner = page.locator("div.ds-pop")
        banner.wait_for(timeout=10000)
        banner_text = banner.inner_text()
        check("展示卡标题为「轮换成功」", "轮换成功" in banner_text, banner_text.split("\n")[0])
        new_key = banner.locator("code").inner_text().strip()
        check("新 Key 明文展示且与旧 Key 不同", new_key.startswith("ds_") and new_key != old_key, new_key[:12] + "…")

        copy_btn = banner.locator("button:has-text('复制')")
        copy_btn.click()
        page.wait_for_timeout(400)
        check("复制按钮出现勾选反馈「已复制」", banner.locator("button:has-text('已复制')").count() > 0)
        page.wait_for_timeout(1300)  # 等勾选动画结束

        # ============ 4. API 层断言：旧 Key 401、新 Key 200、元数据保留 ============
        code_old, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=old_key)
        check("旧密钥体立即失效（开放端口 401）", code_old == 401, f"status={code_old}")
        code_new, body = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token=new_key)
        check("新密钥体可用（开放端口 200）", code_new == 200, f"status={code_new} count={body.get('result', {}).get('count')}")

        _, keys = api("/api/apikeys", token=token)
        item = next((k for k in keys if k["id"] == key_id), None)
        check("轮换后 id 不变（同一条记录）", item is not None and item["id"] == key_id)
        check("元数据保留：名称", item and item["name"] == name)
        check("元数据保留：作用域绑定流程", item and item["flow_id"] == flow_id)
        check("元数据保留：限流不变", item and item["rate_limit_per_minute"] == 7)
        check("元数据保留：仍为启用", item and item["enabled"] is True)
        check("密钥前缀已更新", item and item["key_prefix"] == new_key[:10])

        # ============ 5. 收尾 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 清理：删 Key / 流程 / 数据源 / 临时库 ============
    if key_id:
        code, _ = api(f"/api/apikeys/{key_id}", "DELETE", token=token)
        check("清理临时 Key", code in (200, 204), f"code={code}")
    if flow_id:
        code, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("清理临时流程", code in (200, 204), f"code={code}")
    if ds_id:
        code, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        check("清理临时数据源", code in (200, 204), f"code={code}")
    if os.path.exists(ext_db):
        os.remove(ext_db)

    print(f"\n===== O7 API Key 轮换冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
