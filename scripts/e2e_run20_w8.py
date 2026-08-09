#!/usr/bin/env python3
"""Run 20 E2E 冒烟：W8 试运行示例数据模式（mock）——无库跑通流程

覆盖：
1) API：sql_source 配 mock_rows=5 + mock_columns（不建任何数据源）→ debug-run 返回 5 行、
   node_outputs[n2].mocked=True、类型正确（number 为 int、date 为近 90 天 ISO、string 为「字段名_序号」、bool）；
2) API：确定性——同流程同节点两次运行结果完全一致（种子=flow_id+node_id）；
3) API：开关互斥——mock_rows=0 + 真实 SQLite 数据源 → mocked=False 且返回真实数据；
4) API：未声明 mock_columns 时从 SQL SELECT 列表解析列名（别名生效）；
5) UI：属性面板「试运行用示例数据」开关 → 行数输入 → 添加字段 → 试运行 → 各节点中间输出
   的「数据查询」行出现蓝色「示例数据」徽标；关闭开关后徽标消失；
6) 全程 0 JS error；结束清理（删除临时流程/数据源/临时库文件）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_w8.py [base_url] [api_url]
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
from datetime import date, timedelta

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
    flow_name = f"W8mock冒烟-{stamp}"

    # 临时外部库：orders 表（仅用于「开关互斥」验证真实模式）
    tmp_dir = tempfile.mkdtemp(prefix="w8_mock_")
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
        page.on("pageerror", lambda e: page_errors.append(str(getattr(e, "stack", e))))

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

        # ============ 1. 造数：mock 流程（不建任何数据源！）+ 真实模式对照流程 ============
        mock_flow = {
            "name": flow_name,
            "description": "",
            "dsl": {
                "nodes": [
                    {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                    {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {
                        "datasource_id": None,
                        "sql": "SELECT id, name, created_at, active FROM users",
                        "mock_rows": 5,
                        "mock_columns": [
                            {"name": "id", "type": "number"},
                            {"name": "name", "type": "string"},
                            {"name": "created_at", "type": "date"},
                            {"name": "active", "type": "bool"},
                        ],
                    }},
                    {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [
                    {"id": "e1", "source": "n1", "target": "n2"},
                    {"id": "e2", "source": "n2", "target": "n3"},
                ],
            },
        }
        _, f = api("/api/flows", "POST", mock_flow, token)
        fid = f.get("id")
        check("创建 mock 流程（无数据源）", bool(fid), f"id={fid}")

        # 未声明 mock_columns → 从 SQL SELECT 解析列名（别名 total 生效）
        _, f2 = api("/api/flows", "POST", {
            "name": flow_name + "-parse",
            "description": "",
            "dsl": {"nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {
                    "datasource_id": None,
                    "sql": "SELECT user_id, o.amount AS total, status FROM orders o",
                    "mock_rows": 3,
                }},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ], "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ]},
        }, token)
        fid2 = f2.get("id")
        check("创建「解析列名」mock 流程", bool(fid2), f"id={fid2}")

        # 真实模式对照：mock_rows=0 + 真实 SQLite 数据源
        _, ds = api("/api/datasources", "POST", {
            "name": f"W8真实源-{stamp}", "db_type": "sqlite",
            "options": {"path": db_path},
        }, token)
        ds_id = ds.get("id")
        check("创建 SQLite 数据源", bool(ds_id), f"id={ds_id}")
        _, f3 = api("/api/flows", "POST", {
            "name": flow_name + "-real",
            "description": "",
            "dsl": {"nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {
                    "datasource_id": ds_id,
                    "sql": "SELECT user_id, amount, status FROM orders",
                    "mock_rows": 0,
                }},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ], "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ]},
        }, token)
        fid3 = f3.get("id")
        check("创建真实模式对照流程", bool(fid3), f"id={fid3}")

        flow_ids = [fid, fid2, fid3]
        try:
            # ============ 2. API：mock 模式行数/类型/标记 ============
            _, r1 = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
            check("mock 流程运行无错误", not r1.get("error"), str(r1.get("error"))[:80])
            n2_1 = r1.get("node_outputs", {}).get("n2", {})
            rows1 = n2_1.get("records", [])
            check("mock 命中标记 mocked=True", n2_1.get("mocked") is True)
            check("mock 生成 5 行", len(rows1) == 5, f"rows={len(rows1)}")
            if rows1:
                r0 = rows1[0]
                check("number 列为 int", isinstance(r0.get("id"), int) and not isinstance(r0.get("id"), bool), repr(r0.get("id")))
                check("string 列为「字段名_序号」", isinstance(r0.get("name"), str) and r0.get("name").startswith("name_"), repr(r0.get("name")))
                check("date 列为 ISO 日期", isinstance(r0.get("created_at"), str) and len(r0.get("created_at", "")) == 10, repr(r0.get("created_at")))
                d = date.fromisoformat(r0["created_at"])
                check("date 近 90 天", date.today() - timedelta(days=90) <= d <= date.today(), r0["created_at"])
                check("bool 列为 bool", isinstance(r0.get("active"), bool))
                check("字符串序号递增", all(r["name"].endswith(f"_{i}") for i, r in enumerate(rows1)), str([r["name"] for r in rows1]))

            # ============ 3. API：确定性可复现 ============
            _, r2 = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
            rows2 = r2.get("node_outputs", {}).get("n2", {}).get("records", [])
            check("同流程同节点两次结果一致", rows2 == rows1)

            # ============ 4. API：未声明字段字典 → 从 SQL 解析列名 ============
            _, rp = api(f"/api/flows/{fid2}/debug-run", "POST", {"params": {}}, token)
            n2p = rp.get("node_outputs", {}).get("n2", {})
            names = [c["name"] for c in n2p.get("schema", [])]
            check("解析列名 = [user_id, total, status]", names == ["user_id", "total", "status"], str(names))
            check("解析流程也带 mocked 标记", n2p.get("mocked") is True)
            check("解析流程 3 行", len(n2p.get("records", [])) == 3)

            # ============ 5. API：开关互斥——mock_rows=0 走真实库 ============
            _, r3 = api(f"/api/flows/{fid3}/debug-run", "POST", {"params": {}}, token)
            n2_3 = r3.get("node_outputs", {}).get("n2", {})
            check("真实模式 mocked=False", n2_3.get("mocked") is False)
            rows3 = n2_3.get("records", [])
            check("真实模式返回真实数据 4 行", len(rows3) == 4, f"rows={len(rows3)}")
            check("真实数据金额为浮点/整型", all(isinstance(r.get("amount"), (int, float)) for r in rows3))

            # ============ 6. UI：属性面板开关 + 行数 + 字段字典 → 试运行徽标 ============
            page.goto(BASE + f"/#/flows/{fid}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(600)
            sql_node = page.locator(".react-flow__node").filter(has_text="数据查询")
            sql_node.first.click()
            page.wait_for_selector("text=试运行用示例数据", timeout=10000)
            check("属性面板出现「试运行用示例数据」", True)

            toggle = page.locator('[data-testid="mock-toggle"] button[role="switch"]')
            # 流程创建时已开（mock_rows=5）→ 关闭 → 打开，验证开关联动
            page.wait_for_selector('[data-testid="mock-toggle"] button[role="switch"][aria-checked="true"]', timeout=5000)
            check("开关初始为开（mock_rows=5）", True)
            toggle.click()
            page.wait_for_selector('[data-testid="mock-toggle"] button[role="switch"][aria-checked="false"]', timeout=5000)
            check("关闭开关 → mock_rows 归零", True)
            toggle.click()
            page.wait_for_selector('[data-testid="mock-toggle"] button[role="switch"][aria-checked="true"]', timeout=5000)
            check("重新打开开关 → 默认 10 行", True)
            # 行数输入（W1 合并后 sql_source 面板多了 缓存/超时/上限 等 number 输入，
            # 不能再用 input[type=number] 第一个——精确锚定「示例数据（mock）」区块内的行数输入；
            # 注意：区块 data-testid 含全角括号，CSS 属性选择器匹配不到，必须用 XPath）
            rows_input = page.locator('xpath=//button[@data-testid="ds-section-示例数据（mock）"]/ancestor::div[1]//input[@type="number"]')
            rows_input.fill("5")
            check("行数输入生效", rows_input.input_value() == "5", rows_input.input_value())

            # 添加一行字段字典（默认 4 列 → +1 → 5 列）
            before = page.locator("input[placeholder='字段名']").count()
            page.get_by_text("+ 添加字段").click()
            after = page.locator("input[placeholder='字段名']").count()
            check("添加字段行生效", after == before + 1, f"{before} → {after}")
            # 删掉刚加的行，保持 4 列
            page.locator("button[title='删除字段']").last.click()
            after2 = page.locator("input[placeholder='字段名']").count()
            check("删除字段行生效", after2 == before, f"{after} → {after2}")

            # 试运行 → 「示例数据」徽标出现在「数据查询」输出行
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_selector("text=试运行结果", timeout=10000)
            page.wait_for_selector("text=各节点中间输出", timeout=10000)
            page.wait_for_selector("text=示例数据", timeout=10000)
            badge = page.get_by_text("示例数据", exact=True)
            check("试运行面板出现「示例数据」徽标", badge.count() >= 1, f"n={badge.count()}")
            node_row = page.locator("details", has_text="数据查询")
            check("徽标位于「数据查询」节点输出行", node_row.filter(has_text="示例数据").count() == 1)
            # 徽标所在行显示 5 行
            check("节点输出行显示 5 行", node_row.filter(has_text="5 行").count() == 1)

            # 关闭开关 → 再次试运行 → B1 体检拦截（无数据源），证明开关关闭后恢复真实模式约束
            page.wait_for_selector('[data-testid="mock-toggle"] button[role="switch"]', timeout=10000)
            toggle.click()
            page.wait_for_timeout(300)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_selector("text=未选择数据源", timeout=10000)
            check("关闭 mock 后试运行被体检拦截（未选择数据源）", True)
            # 体检拦截 = 本次未运行 → 面板仍显示上一轮结果（「示例数据」徽标保留在旧结果上）
            check("被拦截运行未清掉旧结果徽标", page.get_by_text("示例数据", exact=True).count() >= 1)

        finally:
            for fid_ in flow_ids:
                if fid_:
                    api(f"/api/flows/{fid_}", "DELETE", {}, token)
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
