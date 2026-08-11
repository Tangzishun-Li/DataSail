#!/usr/bin/env python3
"""R3 E2E 冒烟：API Key 测试调用（生成后即刻验证「Key 能不能用、链路通不通」）。

覆盖（验收标准）：
1) 建 Key（绑定已发布流程）+ 发布流程 → banner「测试调用」→ 弹窗带明文 →
   真实调用开放端口 → 成功反馈「调用成功（用时 xx ms，N 行）」+ 绿徽标；
2) 成功后 Key 行「最近使用」变为「刚刚」（H2 联动 last_used_at）；
3) 绑定未发布流程的 Key → 弹窗提示「流程未发布，发布后可用」且无调用按钮；
4) 未绑定流程的 Key → banner 与行内「测试调用」按钮禁用 + tooltip「先绑定流程」；
5) 全程 0 JS error / pageerror；结束清理（删 Key/流程/数据源/临时库）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runR3_apikey_test.py [base_url] [api_url]
前置: 本分支后端（DATASAIL_DATABASE_URL 隔离空库）+ 前端已启动。
"""
import json
import os
import sqlite3
import sys
import time

from playwright.sync_api import sync_playwright

from e2e_common import BASE, API, check, api, summary

STAMP = str(int(time.time()))[-6:]


def main():
    name_a = f"R3冒烟-A-{STAMP}"
    name_b = f"R3冒烟-B-{STAMP}"
    name_c = f"R3冒烟-C-{STAMP}"
    flow_a_name = f"R3流程A-{STAMP}"
    flow_b_name = f"R3流程B-{STAMP}"
    ext_db = f"/tmp/ds_r3_ext_{STAMP}.db"
    flow_a_id = flow_b_id = ds_id = None
    key_ids: list[int] = []

    # ============ 0. API 造数：登录 + 外部库 + 数据源 + 流程（A 发布 / B 未发布） ============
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

    _, ds = api("/api/datasources", "POST", {"name": f"R3源-{STAMP}", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds_id = ds.get("id")
    check("创建临时数据源", bool(ds_id), f"id={ds_id}")

    # 无必填参数流程：空参 POST {} 即全量 2 行（count 输出）
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户",
             "config": {"datasource_id": ds_id, "sql": "SELECT name, amount, city FROM customers"}},
            {"id": "n2", "type": "output", "label": "输出",
             "config": {"mapping": {"count": {"type": "count", "node": "n1"}}}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_a_name, "dsl": dsl}, token=token)
    flow_a_id = f.get("id")
    check("创建临时流程 A", bool(flow_a_id), f"id={flow_a_id}")
    st_pub, _ = api(f"/api/flows/{flow_a_id}/publish", "POST", token=token)
    check("发布流程 A v1", st_pub == 200, f"status={st_pub}")
    _, f = api("/api/flows", "POST", {"name": flow_b_name, "dsl": dsl}, token=token)
    flow_b_id = f.get("id")
    check("创建临时流程 B（不发布）", bool(flow_b_id), f"id={flow_b_id}")
    if not (ds_id and flow_a_id and flow_b_id and st_pub == 200):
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
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("h1:has-text('API Key')", timeout=10000)
        check("登录并进入 API Key 页", True)

        def create_key(name: str, flow_label: str, prev_key: str = "") -> str:
            """填表创建 Key：绑定 flow_label（如 '#3 名字'；'' = 不限流程），返回明文 Key。"""
            page.fill("input[placeholder*='Key 名称']", name)
            if flow_label:
                page.locator("[data-testid='ds-select']").click()
                page.locator("button", has_text=flow_label).first.click()
                page.wait_for_timeout(150)
            page.click("button:has-text('创建 Key')")
            if prev_key:
                page.wait_for_function(
                    "(prev) => { const c = document.querySelector('div.ds-pop code'); return c && c.innerText.trim() !== prev; }",
                    arg=prev_key, timeout=10000,
                )
            else:
                page.wait_for_selector("div.ds-pop code", timeout=10000)
            return page.locator("div.ds-pop code").inner_text().strip()

        def banner_test_btn():
            return page.locator("div.ds-pop button:has-text('测试调用')")

        def dialog():
            return page.locator("[role='dialog']")

        # ============ 2. Key A（绑定已发布流程 A）：banner 测试调用 → 成功 ============
        raw_a = create_key(name_a, f"#{flow_a_id} {flow_a_name}")
        check("UI 创建 Key A（绑定流程 A，明文展示）", raw_a.startswith("ds_"), raw_a[:12] + "…")
        btn_a = banner_test_btn()
        check("banner「测试调用」可用（已绑定流程）", btn_a.is_enabled())
        btn_a.click()
        dlg = dialog()
        dlg.locator("text=开始测试（真实调用）").wait_for(timeout=10000)
        dlg_text = dlg.inner_text()
        check("弹窗标注真实调用与限流", "真实调用" in dlg_text and "60/min" in dlg_text, dlg_text.replace("\n", " | ")[:80])
        check("弹窗 Key 明文已预填（新建即测）", dlg.locator("input").input_value() == raw_a)
        dlg.locator("button:has-text('开始测试')").click()
        dlg.locator("text=调用成功").first.wait_for(timeout=15000)
        res_text = dlg.inner_text()
        check("成功反馈「调用成功（用时 xx ms，2 行）」", "调用成功" in res_text and "2 行" in res_text, res_text.replace("\n", " | ")[-90:])
        check("成功绿徽标", dlg.locator(".badge-green:has-text('调用成功')").count() > 0)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ============ 3. Key A 行联动：最近使用已更新 ============
        page.reload()
        page.wait_for_selector(f"tr:has-text('{name_a}')", timeout=10000)
        page.wait_for_timeout(600)
        row_a = page.locator(f"tr:has-text('{name_a}')")
        cell_a = row_a.inner_text()
        check("Key A「最近使用」已更新（刚刚/分钟前）", "从未使用" not in cell_a and ("刚刚" in cell_a or "分钟前" in cell_a), cell_a.replace("\n", " | "))
        row_a.hover()
        row_btn_a = row_a.locator("button:has-text('测试调用')")
        check("行内「测试调用」按钮可用（已绑定流程）", row_btn_a.is_enabled())

        # ============ 4. Key B（绑定未发布流程 B）：弹窗友好提示 ============
        raw_b = create_key(name_b, f"#{flow_b_id} {flow_b_name}", prev_key=raw_a)
        check("UI 创建 Key B（绑定未发布流程 B）", raw_b.startswith("ds_"))
        banner_test_btn().click()
        dlg = dialog()
        dlg.locator("text=流程未发布").wait_for(timeout=10000)
        check("未发布流程提示「流程未发布，发布后可用」", "发布后可用" in dlg.inner_text())
        check("未发布流程无「开始测试」按钮", dlg.locator("button:has-text('开始测试')").count() == 0)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ============ 5. Key C（不绑定流程）：按钮禁用 + tooltip ============
        raw_c = create_key(name_c, "", prev_key=raw_b)
        check("UI 创建 Key C（不限流程）", raw_c.startswith("ds_"))
        check("banner「测试调用」禁用（未绑定流程）", not banner_test_btn().is_enabled())
        check("banner tooltip「先绑定流程」", banner_test_btn().get_attribute("title") == "先绑定流程")
        page.reload()
        page.wait_for_selector(f"tr:has-text('{name_c}')", timeout=10000)
        page.wait_for_timeout(400)
        row_c = page.locator(f"tr:has-text('{name_c}')")
        row_c.hover()
        row_btn_c = row_c.locator("button:has-text('测试调用')")
        check("行内「测试调用」禁用（未绑定流程）", not row_btn_c.is_enabled())
        check("行内 tooltip「先绑定流程」", row_btn_c.get_attribute("title") == "先绑定流程")

        # ============ 6. JS 错误 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 清理：删 Key / 流程 / 数据源 / 临时库 ============
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k.get("name") in (name_a, name_b, name_c):
            code, _ = api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
            key_ids.append(k["id"])
            check(f"清理 Key「{k['name']}」", code in (200, 204), f"code={code}")
    for fid, fname in ((flow_a_id, flow_a_name), (flow_b_id, flow_b_name)):
        code, _ = api(f"/api/flows/{fid}", "DELETE", token=token)
        check(f"清理临时流程「{fname}」", code in (200, 204), f"code={code}")
    if ds_id:
        code, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        check("清理临时数据源", code in (200, 204), f"code={code}")
    if os.path.exists(ext_db):
        os.remove(ext_db)

    sys.exit(summary("R3 API Key 测试调用冒烟"))


if __name__ == "__main__":
    main()
