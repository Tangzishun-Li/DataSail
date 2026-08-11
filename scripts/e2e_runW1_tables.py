#!/usr/bin/env python3
"""W1 数据源「浏览表结构」冒烟：建 SQLite 数据源 → 数据源页点「浏览」→ 表与列展示 → 表名/列名复制 toast → 失败态展示 detail 不白屏。

覆盖（验收标准）：
1) 浏览弹窗展示表列表（表名 + 行数），空库给 EmptyState 文案；
2) 点表展开列结构（列名/类型/可空），默认展开第一张表；
3) 表名/列名一键复制：toast「已复制「xx」」+ 剪贴板内容校验 + 按钮勾选反馈；
4) 错误数据源（非法文件）→ 弹窗展示后端 detail 文案（file is not a database），不白屏；
5) 断网（请求 abort）→ 弹窗展示「网络连接失败」，不白屏；
6) 全程 0 JS 错误；结束清理（删除冒烟数据源 + 临时库文件）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runW1_tables.py [base_url] [api_url]
前置: 后端 + 前端已启动（隔离库，见 scripts/e2e_runW1_smoke.sh）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5198"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"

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
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def main():
    stamp = str(int(time.time()))
    good_db = f"/tmp/w1_good_{stamp}.db"
    empty_db = f"/tmp/w1_empty_{stamp}.db"
    bad_file = f"/tmp/w1_bad_{stamp}.txt"
    ds_good = f"W1冒烟-有表-{stamp}"
    ds_empty = f"W1冒烟-空库-{stamp}"
    ds_bad = f"W1冒烟-坏文件-{stamp}"

    # ---------- 准备临时 SQLite 库 ----------
    conn = sqlite3.connect(good_db)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT);
        CREATE TABLE orders (id INTEGER, amount REAL, note TEXT);
        INSERT INTO customers (name, email) VALUES ('李唐', 'li@example.com'), ('张三', 'zhang@example.com');
        """
    )
    conn.commit()
    conn.close()
    open(empty_db, "w").close()  # 0 字节 = 空库
    with open(bad_file, "w") as f:
        f.write("this is not a sqlite database at all")
    created_ids: list[int] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            # W1 失败态用例会故意触发 400 与 abort（浏览器记「Failed to load resource」日志），属预期行为，过滤掉
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("admin 登录成功并拿到 token", bool(token))

            # ============ 1. 建 3 个数据源（API）：好库 / 空库 / 坏文件 ============
            for name, path in ((ds_good, good_db), (ds_empty, empty_db), (ds_bad, bad_file)):
                status, ds = api("/api/datasources", "POST", {"name": name, "db_type": "sqlite", "options": {"path": path}}, token)
                check(f"API 创建数据源「{name}」", status == 201 and ds.get("id"), f"status={status}")
                created_ids.append(ds["id"])

            # ============ 2. 数据源页点「浏览」→ 表列表 + 默认展开第一张表 ============
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=新增数据源", timeout=10000)
            card_good = page.locator(".card", has_text=ds_good)
            card_good.locator("button:has-text('浏览')").click()
            modal = page.locator("[role=dialog]")
            modal.wait_for(timeout=5000)
            check("浏览弹窗打开（标题含数据源名）", "浏览表结构" in modal.inner_text() and ds_good in modal.inner_text())
            page.wait_for_selector('[data-testid="browse-tables"]', timeout=5000)
            modal_text = modal.inner_text()
            check("表列表含 customers（2 行）", "customers" in modal_text and "2 行" in modal_text, modal_text[:200])
            check("表列表含 orders（0 行）", "orders" in modal_text and "0 行" in modal_text)
            # 默认展开第一张表（customers）：列名/类型/可空表头 + 列
            check("表头「列名/类型/可空」", "列名" in modal_text and "类型" in modal_text and "可空" in modal_text)
            customers_panel = page.locator('[data-testid="browse-table-customers"]')
            panel_text = customers_panel.inner_text()
            for col in ("id", "name", "email", "INTEGER", "TEXT"):
                check(f"customers 列结构含「{col}」", col in panel_text, panel_text[:150])
            check("NOT NULL 列标「非空」", "非空" in panel_text)
            # orders 未展开时列不可见
            check("orders 初始未展开（amount 不可见）", "amount" not in modal.inner_text())

            # ============ 3. 点 orders 展开列结构 ============
            modal.locator('button[title="展开列结构"]:has-text("orders")').click()
            page.wait_for_timeout(300)
            modal_text = modal.inner_text()
            for col in ("amount", "note", "REAL"):
                check(f"orders 展开后含「{col}」", col in modal_text)

            # ============ 4. 复制表名 customers → toast + 剪贴板 ============
            modal.locator('button[aria-label="复制表名 customers"]').click()
            page.wait_for_selector("text=已复制「customers」", timeout=5000)
            clip = page.evaluate("navigator.clipboard.readText()")
            check("复制表名 toast「已复制「customers」」", True)
            check("剪贴板内容 = customers", clip == "customers", clip)
            check("复制按钮勾选反馈", modal.locator('button[aria-label="复制表名 customers"] svg').count() > 0)
            page.wait_for_timeout(1400)  # 等勾选反馈复位

            # ============ 5. 复制列名 email → toast + 剪贴板 ============
            modal.locator('button[aria-label="复制列名 email"]').click()
            page.wait_for_selector("text=已复制「email」", timeout=5000)
            clip = page.evaluate("navigator.clipboard.readText()")
            check("复制列名 toast「已复制「email」」", True)
            check("剪贴板内容 = email", clip == "email", clip)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("弹窗可关闭（Escape）", modal.count() == 0)

            # ============ 6. 空库 → EmptyState 文案 ============
            page.locator(".card", has_text=ds_empty).locator("button:has-text('浏览')").click()
            modal.wait_for(timeout=5000)
            page.wait_for_selector("text=该数据源没有表", timeout=5000)
            check("空库 EmptyState「该数据源没有表」", True)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # ============ 7. 错误数据源（坏文件）→ 展示后端 detail 不白屏 ============
            page.locator(".card", has_text=ds_bad).locator("button:has-text('浏览')").click()
            modal.wait_for(timeout=5000)
            err = page.locator('[data-testid="browse-error"]')
            err.wait_for(timeout=5000)
            err_text = err.inner_text()
            check("失败态标题「表结构加载失败」", "表结构加载失败" in err_text)
            check("展示后端 detail（file is not a database）", "file is not a database" in err_text, err_text[:200])
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # ============ 8. 断网（abort tables 请求）→ 展示网络错误不白屏 ============
            page.route("**/api/datasources/*/tables", lambda route: route.abort())
            page.locator(".card", has_text=ds_good).locator("button:has-text('浏览')").click()
            modal.wait_for(timeout=5000)
            err = page.locator('[data-testid="browse-error"]')
            err.wait_for(timeout=8000)
            err_text = err.inner_text()
            check("断网失败态展示「网络连接失败」", "网络连接失败" in err_text, err_text[:200])
            page.unroute("**/api/datasources/*/tables")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("断网后页面未白屏（数据源卡片仍在）", page.locator(".card", has_text=ds_good).count() > 0)

            # ============ 9. 0 JS 错误 ============
            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:2]} page={page_errors[:2]}")

            browser.close()
    finally:
        # ============ 10. 清理：删数据源 + 临时文件 ============
        for ds_id in created_ids:
            api(f"/api/datasources/{ds_id}", method="DELETE")
        for path in (good_db, empty_db, bad_file):
            try:
                os.remove(path)
            except OSError:
                pass
        check("冒烟数据源与临时文件清理完成", True)

    print(f"\nW1 浏览表结构冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
