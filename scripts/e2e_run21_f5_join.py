#!/usr/bin/env python3
"""F5 跨库 JOIN 冒烟：跨库提示条出现/消失/弱提示 + 引擎跨源 join 端到端

覆盖（验收标准逐条）：
1) 跨库 DSL：左表 sql_source(ds A) × 右表 sql_source(ds B) → join 属性面板出现
   「跨库/跨源连接」提示条 + 左右数据源名称 badge（蓝/黄）；
2) 引擎端到端：debug-run 跨两库 join 正常执行（无 error，records 正确）；
3) 同库 DSL：左右都指向 ds A → 刷新后提示条消失（零干扰）；
4) 弱提示：join 左右表引用无上游的 transform 节点 → 「请先连接左右输入」；
5) 全程 0 JS 错误；结束清理（删除临时流程与数据源）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_f5_join.py [base_url] [api_url]
前置: 后端(8000) + 工作树前端 dev server(5174) 已启动。
"""
import json
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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
    flow_name = f"F5跨库-{stamp}"
    ds_a_name, ds_b_name = f"F5库A-{stamp}", f"F5库B-{stamp}"
    tmp = tempfile.mkdtemp(prefix="f5-join-")
    db_a, db_b = f"{tmp}/a.db", f"{tmp}/b.db"
    for p, sql in [
        (db_a, """CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT);
                  INSERT INTO users VALUES (1,'alice'),(2,'bob'),(3,'carol');"""),
        (db_b, """CREATE TABLE orders(id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL);
                  INSERT INTO orders VALUES (10,1,99.5),(11,2,50.0),(12,9,7.0);"""),
    ]:
        c = sqlite3.connect(p)
        c.executescript(sql)
        c.commit()
        c.close()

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
        # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 准备数据源（两个独立 sqlite 库） ============
        code, ds_a = api("/api/datasources", "POST", {"name": ds_a_name, "db_type": "sqlite", "options": {"path": db_a}}, token)
        code2, ds_b = api("/api/datasources", "POST", {"name": ds_b_name, "db_type": "sqlite", "options": {"path": db_b}}, token)
        check("创建数据源 库A/库B", code == 201 and code2 == 201, f"a={code} b={code2}")
        da_id, db_id = ds_a.get("id"), ds_b.get("id")

        code, flow = api("/api/flows", "POST", {"name": flow_name, "dsl": {"nodes": [], "edges": []}}, token)
        fid = flow.get("id")
        check("创建流程", code == 201 and bool(fid), f"code={code} fid={fid}")

        # ============ 2. 写入跨库 DSL（左 A 右 B） ============
        def cross_dsl():
            return {
                "nodes": [
                    {"id": "n1", "type": "sql_source", "label": "用户表", "config": {
                        "datasource_id": da_id, "sql": "SELECT id, name FROM users", "params": {}},
                     "position": {"x": 60, "y": 140}},
                    {"id": "n2", "type": "sql_source", "label": "订单表", "config": {
                        "datasource_id": db_id, "sql": "SELECT user_id, amount FROM orders", "params": {}},
                     "position": {"x": 60, "y": 300}},
                    {"id": "n3", "type": "join", "label": "跨库连接", "config": {
                        "left_node": "n1", "right_node": "n2", "join_type": "inner",
                        "left_key": "id", "right_key": "user_id"},
                     "position": {"x": 300, "y": 220}},
                    {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []},
                     "position": {"x": 540, "y": 220}},
                ],
                "edges": [
                    {"id": "e1", "source": "n1", "target": "n3"},
                    {"id": "e2", "source": "n2", "target": "n3"},
                    {"id": "e3", "source": "n3", "target": "n4"},
                ],
            }

        code, _ = api(f"/api/flows/{fid}", "PUT", {"name": flow_name, "description": "", "dsl": cross_dsl()}, token)
        check("API 写入跨库 DSL", code == 200, f"code={code}")

        # ============ 3. 引擎端到端：跨两库 join 真实执行 ============
        code, dbg = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
        ok = code == 200 and "output" in dbg and not dbg.get("error")
        records = dbg.get("output", {}).get("records") if isinstance(dbg.get("output"), dict) else None
        # 注意：右表 join key 列（user_id）按命名规则不输出（与左 key 同值，避免冗余）
        expect = [{"id": 1, "name": "alice", "amount": 99.5},
                  {"id": 2, "name": "bob", "amount": 50.0}]
        check("引擎跨库 join 执行成功", ok, f"code={code} error={dbg.get('error')!r}")
        check("跨库 join 结果正确（A×B 内连接）", records == expect, f"records={records!r}")

        # ============ 4. 属性面板：跨库提示条 + 两侧 badge ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(800)
        page.locator(".react-flow__node", has_text="跨库连接").first.click(force=True)
        page.wait_for_selector("text=跨库/跨源连接", timeout=8000)
        check("跨库提示条出现（左 A × 右 B）", True)
        check("左侧 badge 显示 库A 名称", page.locator(f"text=左 · {ds_a_name}").count() == 1)
        check("右侧 badge 显示 库B 名称", page.locator(f"text=右 · {ds_b_name}").count() == 1)

        # ============ 5. 同库 DSL：提示条消失（零干扰） ============
        same_dsl = cross_dsl()
        same_dsl["nodes"][1]["config"]["datasource_id"] = da_id  # 订单表也指向库A
        code, _ = api(f"/api/flows/{fid}", "PUT", {"name": flow_name, "description": "", "dsl": same_dsl}, token)
        check("API 写入同库 DSL", code == 200, f"code={code}")
        page.reload()
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(800)
        page.locator(".react-flow__node", has_text="跨库连接").first.click(force=True)
        page.wait_for_timeout(600)
        check("同库连接提示条消失", page.locator("text=跨库/跨源连接").count() == 0)
        check("同库连接无 badge", page.locator(".badge", has_text="左 ·").count() == 0)

        # ============ 6. 弱提示：左右表无上游可解析 ============
        weak_dsl = cross_dsl()
        weak_dsl["nodes"].append({"id": "n5", "type": "transform", "label": "孤立转换", "config": {
            "operation": "filter", "rules": []}, "position": {"x": 300, "y": 420}})
        weak_dsl["nodes"][2]["config"]["left_node"] = "n5"
        weak_dsl["nodes"][2]["config"]["right_node"] = "n5"
        code, _ = api(f"/api/flows/{fid}", "PUT", {"name": flow_name, "description": "", "dsl": weak_dsl}, token)
        check("API 写入弱提示 DSL（无上游 transform）", code == 200, f"code={code}")
        page.reload()
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(800)
        page.locator(".react-flow__node", has_text="跨库连接").first.click(force=True)
        page.wait_for_selector("text=请先连接左右输入", timeout=8000)
        check("弱提示「请先连接左右输入」出现", True)
        check("弱提示时无跨库提示条", page.locator("text=跨库/跨源连接").count() == 0)

        # ============ 7. 全程 0 JS 错误 + 清理 ============
        check("全程 0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:3]} page={page_errors[:3]}")

        api(f"/api/flows/{fid}", "DELETE", token=token)
        for d_id in (da_id, db_id):
            api(f"/api/datasources/{d_id}", "DELETE", token=token)
        check("清理临时流程与数据源", True)

        browser.close()

    print(f"\nF5 跨库 JOIN 冒烟：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("FAILED:", " | ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
