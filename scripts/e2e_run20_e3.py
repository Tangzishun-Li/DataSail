#!/usr/bin/env python3
"""Run 20 E2E 冒烟：E3 SQL 节点 TTL 结果缓存 + 命中标记

覆盖：
1) 同参二次运行走缓存：API debug-run node_outputs[n2].cached 首次 false → 二次 true，行数/内容一致；
2) 不同参数不误命中：cached=false 且结果行不同；
3) 缓存开启不改变结果语义（同参两次输出完全一致）；
4) UI 试运行面板：sql 节点输出行出现绿色「缓存命中」徽标；
5) 全程 0 JS error；结束清理（删除临时流程/数据源/临时库文件）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_e3.py [base_url] [api_url]
前置: 后端 + 前端已启动（vite dev --host 127.0.0.1，VITE_PROXY_TARGET 指向后端）。
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5180"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"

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
    flow_name = f"E3缓存冒烟-{stamp}"

    # 临时外部库：orders 表（模拟用户业务库）
    tmp_dir = tempfile.mkdtemp(prefix="e3_cache_")
    db_path = os.path.join(tmp_dir, "ext.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, status TEXT);
        INSERT INTO orders (user_id, amount, status) VALUES
            (1, 199.0, 'PAID'), (2, 999.0, 'PAID'), (3, 120.5, 'PAID'), (3, 300.0, 'REFUNDED');
        """
    )
    conn.commit()
    conn.close()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 造数：数据源 + 流程（start → sql_source(cache_ttl=60) → output） ============
        _, ds = api("/api/datasources", "POST", {
            "name": f"E3缓存源-{stamp}", "db_type": "sqlite",
            "options": {"path": db_path},
        }, token)
        ds_id = ds.get("id")
        check("创建 SQLite 数据源", bool(ds_id), f"id={ds_id}")

        f = api("/api/flows", "POST", {
            "name": flow_name, "description": "",
            "dsl": {"nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {
                    "params": [{"name": "status", "type": "string", "required": False, "default": "PAID", "description": ""}],
                }},
                {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {
                    "datasource_id": ds_id,
                    # SQL 里带本次运行唯一戳：防止 SQLite id 复用 + 长驻进程缓存导致跨 run 误命中
                    "sql": f"SELECT user_id, amount, status FROM orders WHERE status = '{{{{status}}}}' -- e2e{stamp}",
                    "params": {"status": "input.status"},
                    "cache_ttl": 60,
                }},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ], "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ]},
        }, token)
        fid = f[1].get("id")
        check("创建临时流程", bool(fid), f"id={fid}")
        flow_id = fid

        try:
            # ============ 2. API：同参二次运行走缓存 ============
            _, r1 = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"status": "PAID"}}, token)
            n2_1 = r1.get("node_outputs", {}).get("n2", {})
            rows1 = n2_1.get("records", [])
            check("首次运行未命中缓存", n2_1.get("cached") is False, f"rows={len(rows1)}")
            check("首次结果只有 PAID", {r["status"] for r in rows1} == {"PAID"})

            _, r2 = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"status": "PAID"}}, token)
            n2_2 = r2.get("node_outputs", {}).get("n2", {})
            rows2 = n2_2.get("records", [])
            check("同参二次运行命中缓存", n2_2.get("cached") is True)
            check("命中后行数一致", len(rows2) == len(rows1), f"{len(rows2)} == {len(rows1)}")
            check("命中后内容一致（缓存不改变语义）", rows2 == rows1)

            # ============ 3. API：不同参数不误命中 ============
            _, r3 = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"status": "REFUNDED"}}, token)
            n2_3 = r3.get("node_outputs", {}).get("n2", {})
            check("不同参数不误命中", n2_3.get("cached") is False)
            check("不同参数结果不同", {r["status"] for r in n2_3.get("records", [])} == {"REFUNDED"})

            # ============ 4. UI：试运行面板「缓存命中」徽标 ============
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector("text=试运行", timeout=10000)
            page.wait_for_timeout(800)  # 等画布渲染
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_selector("text=试运行结果", timeout=10000)
            page.wait_for_selector("text=各节点中间输出", timeout=10000)
            # 第一次 UI 运行：PAID 已在 TTL 内 → 直接命中，徽标应出现
            page.wait_for_selector("text=缓存命中", timeout=10000)
            badge = page.get_by_text("缓存命中", exact=True)
            check("试运行面板出现「缓存命中」徽标", badge.count() >= 1, f"n={badge.count()}")
            # 徽标挂在 sql 节点（数据查询）输出行
            node_row = page.locator("details", has_text="数据查询")
            check("徽标位于「数据查询」节点输出行", node_row.filter(has_text="缓存命中").count() == 1)

            # 再点一次试运行：仍命中，结果语义不变（行数一致）
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_timeout(1500)
            badge2 = page.get_by_text("缓存命中", exact=True)
            check("二次试运行仍显示命中徽标", badge2.count() >= 1, f"n={badge2.count()}")

        finally:
            api(f"/api/flows/{flow_id}", "DELETE", {}, token)  # 级联删除运行记录
            if ds_id:
                api(f"/api/datasources/{ds_id}", "DELETE", {}, token)
            try:
                os.remove(db_path)
                os.rmdir(tmp_dir)
            except OSError:
                pass

        check("全程 0 console error", len(js_errors) == 0, f"n={len(js_errors)}")
        if js_errors:
            print("  console errors:", js_errors[:5])
        check("全程 0 pageerror", len(page_errors) == 0, f"n={len(page_errors)}")
        if page_errors:
            print("  page errors:", page_errors[:5])
        browser.close()

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
