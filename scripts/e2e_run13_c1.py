#!/usr/bin/env python3
"""Run 13 E2E 冒烟：C1 SQL 编写体验——表结构浏览器 + SELECT 模板生成 + 语法高亮。

验证链路：登录 → 建 SQLite 演示库（orders / "user info" 两张表）→ 建数据源 ×2 →
建「数据查询」流程 → 画布选中节点 → 表结构树自动加载（表/行数/字段/类型/主键）→
点击字段插入 SQL → SELECT 按钮生成模板 → 高亮层渲染 → 模板直接试运行 →
切换数据源自动刷新表结构 → 无 JS 错误 → 清理。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run13.py [base_url] [api_url]
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5176"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

from playwright.sync_api import sync_playwright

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
        return json.loads(r.read() or b"null")


def make_demo_db(path: str, second: bool = False):
    conn = sqlite3.connect(path)
    if second:
        conn.executescript(
            """
            CREATE TABLE products (pid INTEGER PRIMARY KEY, title TEXT, price REAL);
            INSERT INTO products VALUES (1, '键盘', 199.0), (2, '鼠标', 89.5);
            """
        )
    else:
        conn.executescript(
            """
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER,
                amount REAL,
                status TEXT,
                region TEXT
            );
            INSERT INTO orders (user_id, amount, status, region) VALUES
                (10, 199.0, 'PAID', 'east'),
                (10, 50.0, 'REFUNDED', 'east'),
                (20, 999.0, 'PAID', 'west'),
                (30, 120.5, 'PAID', 'north'),
                (30, 300.0, 'PAID', 'north');
            CREATE TABLE "user info" (uid INTEGER PRIMARY KEY, name TEXT NOT NULL);
            INSERT INTO "user info" VALUES (1, 'Alice'), (2, 'Bob');
            """
        )
    conn.commit()
    conn.close()


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    tmp = tempfile.mkdtemp(prefix="datasail_e2e13_")
    db1 = os.path.join(tmp, "shop.db")
    db2 = os.path.join(tmp, "inventory.db")
    make_demo_db(db1)
    make_demo_db(db2, second=True)

    DS1_ID = api("/api/datasources", "POST",
                 {"name": "E2E13 商城库", "db_type": "sqlite", "options": {"path": db1}}, token=token)["id"]
    DS2_ID = api("/api/datasources", "POST",
                 {"name": "E2E13 库存库", "db_type": "sqlite", "options": {"path": db2}}, token=token)["id"]

    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查订单",
             "config": {"datasource_id": DS1_ID, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    FLOW_ID = api("/api/flows", "POST", {"name": "E2E Run13 SQL 体验", "description": "", "dsl": dsl}, token=token)["id"]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # ---- 登录 ----
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            check("登录并进入流程列表", True)

            # ---- 打开流程，选中数据查询节点 ----
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            page.click(".react-flow__node >> nth=0")  # n1 数据查询节点
            page.wait_for_selector("[data-testid=schema-tree]", timeout=8000)
            page.wait_for_timeout(500)

            # ---- 1. 表结构树自动加载（数据来自所选数据源）----
            tree = page.locator("[data-testid=schema-tree]")
            check("表结构树加载：orders 表可见", tree.get_by_text("orders", exact=True).count() > 0)
            check("表结构树加载：user info 表可见（特殊表名）", tree.get_by_text("user info", exact=True).count() > 0)
            check("行数徽标（5 行）", tree.get_by_text("5 行", exact=True).count() > 0)
            check("行数徽标（2 行）", tree.get_by_text("2 行", exact=True).count() > 0)
            # 默认展开第一张表：字段可见（id / user_id / status）
            check("默认展开首表：字段 id 可见", tree.get_by_text("id", exact=True).count() > 0)
            check("默认展开首表：字段 user_id 可见", tree.get_by_text("user_id", exact=True).count() > 0)
            # 类型徽标
            check("字段类型显示（REAL / TEXT）", tree.get_by_text("REAL", exact=True).count() > 0
                  and tree.get_by_text("TEXT", exact=True).count() > 0)

            # ---- 2. 点击字段插入 SQL（光标处）----
            # 先清空初始占位 SQL（SELECT 1），再点字段
            page.locator("[data-testid=sql-editor]").click()
            page.keyboard.press("ControlOrMeta+a")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(200)
            page.click("[data-testid=schema-tree] button:has-text('user_id')")
            page.wait_for_timeout(300)
            sql_val = page.locator("[data-testid=sql-editor]").input_value()
            check("点击字段插入 SQL", sql_val == "user_id", sql_val)

            # ---- 3. SELECT 模板一键生成 ----
            page.locator("[data-testid=sql-editor]").click()
            page.keyboard.press("ControlOrMeta+a")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(300)
            tree.locator("button:has-text('SELECT')").first.click()
            page.wait_for_timeout(300)
            sql_val = page.locator("[data-testid=sql-editor]").input_value()
            check("SELECT 按钮生成模板", sql_val == "SELECT * FROM orders", sql_val)

            # ---- 4. 语法高亮层渲染 ----
            html = page.locator("pre.sql-editor-overlay").inner_html()
            check("关键字高亮（SELECT 天蓝）", "color:#7dd3fc" in html and "SELECT" in html)
            check("表名/字段名高亮（orders 淡紫）", "color:#c4b5fd" in html and "orders" in html)

            # ---- 5. 生成模板可直接试运行 ----
            page.click("button:has-text('试运行'):not([disabled])")
            page.wait_for_selector("text=试运行结果", timeout=15000)
            page.wait_for_timeout(800)
            check("试运行成功（结果面板出现）", True)
            # orders 5 行全部输出（SELECT * 全表）——「5 行 · 5 字段」是试运行中间输出格式
            page.wait_for_selector("text=5 行 · 5 字段", timeout=5000)
            check("SQL 模板直接跑通：输出 5 行", True)
            check("结果表头含 user_id", page.locator("text=user_id").count() > 0)

            # ---- 6. 补一句带 {{参数}} 的 SQL 验证参数高亮 ----
            page.locator("[data-testid=sql-editor]").click()
            page.keyboard.press("End")
            page.keyboard.type(" WHERE status = '{{status}}'")
            page.wait_for_timeout(300)
            html = page.locator("pre.sql-editor-overlay").inner_html()
            check("绑定参数高亮（{{status}} 琥珀）", "color:#fbbf24" in html and "{{status}}" in html)
            check("字符串高亮（绿色）", "color:#86efac" in html)

            # ---- 7. 切换数据源自动刷新表结构 ----
            page.locator("[data-testid=ds-select]").first.click()
            page.wait_for_timeout(300)
            page.get_by_text(f"#{DS2_ID} E2E13 库存库（sqlite）", exact=True).click()
            page.wait_for_timeout(1500)
            check("切换数据源后：products 表出现", tree.get_by_text("products", exact=True).count() > 0)
            check("切换数据源后：orders 表消失", tree.get_by_text("orders", exact=True).count() == 0)
            check("切换数据源后：字段 pid 可见", tree.get_by_text("pid", exact=True).count() > 0)
            # 切回原数据源 → 表结构恢复
            page.locator("[data-testid=ds-select]").first.click()
            page.wait_for_timeout(300)
            page.get_by_text(f"#{DS1_ID} E2E13 商城库（sqlite）", exact=True).click()
            page.wait_for_timeout(1500)
            check("切回原数据源：orders 恢复", tree.get_by_text("orders", exact=True).count() > 0)

            # ---- 0 JS 错误 ----
            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

            page.screenshot(path=os.path.join(tmp, "run13_final.png"), full_page=False)
            print(f"  截图: {tmp}/run13_final.png")
            browser.close()
    finally:
        # 清理：删除测试流程与数据源
        try:
            api(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
            api(f"/api/datasources/{DS1_ID}", "DELETE", token=token)
            api(f"/api/datasources/{DS2_ID}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
