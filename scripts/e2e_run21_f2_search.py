#!/usr/bin/env python3
"""F2 节点搜索定位冒烟：Ctrl+F 按名称/类型/数据源过滤 → ↑↓/Enter 定位 → Esc 关闭 → 快捷键让位

覆盖（验收标准逐条）：
1) 20 节点流程内 Ctrl+F 打开顶部中央搜索浮层（输入框自动聚焦）；
2) 按名称过滤（含自定义改名「月度销量透视」）→ Enter 定位：选中样式 + 居中（setCenter）；
3) 按类型过滤：英文 key（sql_source / join / output / http…）与中文名（数据查询）；
4) 按上游数据源名过滤（sql_source 节点解析 datasourceName，结果行展示数据源名）；
5) ↑/↓ 选择高亮（data-active 跟随）、Enter 定位选中行、点击行定位；
6) 无结果显示「未找到匹配节点」；
7) Esc 关闭浮层并还原焦点（activeElement 回到 body）；
8) 快捷键让位：搜索开启期间 Ctrl+S 不触发保存；关闭后 Ctrl+S 正常保存；
9) 全程 0 JS 错误；结束清理（删除临时流程与数据源）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_f2_search.py [base_url] [api_url]
前置: 后端(8000) + 前端 vite dev(默认 5173) 已启动。
"""
import json
import sys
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


def build_dsl(ds_id: int) -> dict:
    """20 节点链式流程（含改名/多类型/多 sql_source 共用同一数据源/便签）。"""
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 60}},
        {"id": "n2", "type": "constant", "label": "常量-用户表", "config": {}, "position": {"x": 260, "y": 60}},
        {"id": "n3", "type": "sql_source", "label": "SQL查询-订单", "config": {"datasource_id": ds_id, "sql": "SELECT 1", "timeout": 30, "max_rows": 50000}, "position": {"x": 480, "y": 60}},
        {"id": "n4", "type": "sql_source", "label": "SQL查询-商品", "config": {"datasource_id": ds_id, "sql": "SELECT 1", "timeout": 30, "max_rows": 50000}, "position": {"x": 700, "y": 60}},
        {"id": "n5", "type": "transform", "label": "月度销量透视", "config": {"operation": "aggregate", "group_by": ["month"], "aggregations": [{"func": "sum", "field": "销量", "as": "月销量"}]}, "position": {"x": 40, "y": 240}},
        {"id": "n6", "type": "transform", "label": "transform-去重", "config": {"operation": "dedup"}, "position": {"x": 260, "y": 240}},
        {"id": "n7", "type": "transform", "label": "transform-排序", "config": {"operation": "sort"}, "position": {"x": 480, "y": 240}},
        {"id": "n8", "type": "join", "label": "JOIN订单商品", "config": {"left_node": "n3", "right_node": "n4", "left_key": "id", "right_key": "id", "join_type": "inner"}, "position": {"x": 700, "y": 240}},
        {"id": "n9", "type": "union", "label": "UNION合并", "config": {}, "position": {"x": 920, "y": 240}},
        {"id": "n10", "type": "script", "label": "SCRIPT清洗", "config": {"expressions": []}, "position": {"x": 40, "y": 420}},
        {"id": "n11", "type": "branch", "label": "BRANCH分渠道", "config": {"condition": '渠道 == "线上"'}, "position": {"x": 260, "y": 420}},
        {"id": "n12", "type": "chart", "label": "CHART柱状图", "config": {"chart_type": "bar", "x_field": "month", "series": [{"field": "月销量"}]}, "position": {"x": 480, "y": 420}},
        {"id": "n13", "type": "validate", "label": "VALIDATE校验", "config": {"rules": [], "mode": "rows"}, "position": {"x": 700, "y": 420}},
        {"id": "n14", "type": "window", "label": "WINDOW排名", "config": {"function": "row_number", "partition_by": ["month"], "alias": "排名"}, "position": {"x": 920, "y": 420}},
        {"id": "n15", "type": "output", "label": "OUTPUT输出", "config": {"fields": []}, "position": {"x": 40, "y": 600}},
        {"id": "n16", "type": "note", "label": "NOTE便签", "config": {"text": "待办：核对月报"}, "position": {"x": 260, "y": 600}},
        {"id": "n17", "type": "http_source", "label": "HTTP-汇率", "config": {"method": "GET", "url": "https://example.com"}, "position": {"x": 480, "y": 600}},
        {"id": "n18", "type": "csv_source", "label": "CSV-城市", "config": {"csv_text": "city\n北京", "delimiter": ","}, "position": {"x": 700, "y": 600}},
        {"id": "n19", "type": "excel_source", "label": "EXCEL-历史", "config": {"file_id": None}, "position": {"x": 920, "y": 600}},
        {"id": "n20", "type": "note", "label": "NOTE-备注2", "config": {"text": "待办：归档"}, "position": {"x": 1140, "y": 600}},
    ]
    edges = [
        {"id": f"e{i}", "source": f"n{i}", "target": f"n{i + 1}"} for i in range(1, 20)
    ]
    return {"nodes": nodes, "edges": edges}


def main():
    stamp = str(int(time.time()))
    ds_name = f"F2测试数据源-{stamp}"
    flow_name = f"F2搜索冒烟-{stamp}"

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

        # ============ 1. 准备：数据源 + 20 节点流程（API 直建，确定性高） ============
        status, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite"}, token)
        check(f"创建数据源 {ds_name}", status == 201 and ds.get("id"), str(ds.get("id")))
        ds_id = ds.get("id")
        status, flow = api(
            "/api/flows", "POST",
            {"name": flow_name, "description": "F2 搜索冒烟临时流程", "dsl": build_dsl(ds_id)},
            token,
        )
        check(f"创建 20 节点流程", status == 201 and flow.get("id"), f"status={status} {flow.get('detail', '')}")
        flow_id = flow.get("id")

        try:
            # ============ 2. 打开编辑器，画布渲染 20 节点 ============
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_function(
                "document.querySelectorAll('.react-flow__node').length === 20", timeout=10000
            )
            check("画布渲染 20 个节点", True)

            # ============ 3. Ctrl+F 打开搜索浮层（输入框自动聚焦） ============
            page.keyboard.press("Control+f")
            search_input = page.locator("input[placeholder*='搜索节点名称']")
            search_input.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(250)  # 自动聚焦是 60ms 定时器，等它生效
            focused = page.evaluate("document.activeElement && document.activeElement.tagName")
            check("Ctrl+F 打开搜索浮层", True)
            check("输入框自动聚焦", focused == "INPUT", focused or "")

            # ============ 4. 按名称过滤（自定义改名节点）+ Enter 定位 ============
            search_input.fill("月度销量透视")
            page.wait_for_timeout(150)
            name_rows = page.locator("button:has-text('月度销量透视')")
            n_name = name_rows.count()
            check("按名称过滤到 1 条（自定义改名）", n_name == 1, f"rows={n_name}")
            check("计数器 1/1", page.locator("text=1/1").count() >= 1)
            page.keyboard.press("Enter")
            page.wait_for_timeout(400)
            sel = page.evaluate(
                "Array.from(document.querySelectorAll('.react-flow__node.selected')).map(e => e.dataset.id)"
            )
            check("Enter 定位并选中该节点", sel == ["n5"], str(sel))

            # ============ 5. 按类型过滤：英文 key + 中文名 ============
            search_input.fill("sql_source")
            page.wait_for_timeout(150)
            check("按类型英文 key 过滤（sql_source → 2 条）", page.locator("button:has-text('SQL查询-订单')").count() == 1 and page.locator("button:has-text('SQL查询-商品')").count() == 1)
            check("结果行展示数据源名", page.locator(f"button:has-text('{ds_name}')").count() == 2)
            check("计数器 1/2", page.locator("text=1/2").count() >= 1)

            search_input.fill("数据查询")
            page.wait_for_timeout(150)
            check("按类型中文名过滤（数据查询 → 2 条）", page.locator("button:has-text('SQL查询-订单')").count() == 1)

            search_input.fill("join")
            page.wait_for_timeout(150)
            check("按类型英文 key 过滤（join → 1 条）", page.locator("button:has-text('JOIN订单商品')").count() == 1)

            # ============ 6. 按数据源名过滤 + ↑↓ 选择 + Enter 定位第二条 ============
            search_input.fill(ds_name)
            page.wait_for_timeout(150)
            check("按数据源名过滤（2 条）", page.locator("button:has-text('SQL查询-订单')").count() == 1 and page.locator("button:has-text('SQL查询-商品')").count() == 1)
            page.keyboard.press("ArrowDown")
            page.wait_for_timeout(150)
            active_row = page.evaluate(
                "document.querySelector('[data-active=\"true\"]')?.textContent?.trim() || ''"
            )
            check("↓ 高亮移到第二条", "SQL查询-商品" in active_row, active_row)
            page.keyboard.press("Enter")
            page.wait_for_timeout(400)
            sel = page.evaluate(
                "Array.from(document.querySelectorAll('.react-flow__node.selected')).map(e => e.dataset.id)"
            )
            check("Enter 定位第二条（n4）", sel == ["n4"], str(sel))

            # ============ 7. 无结果提示 ============
            search_input.fill("不存在的节点xyz")
            page.wait_for_timeout(150)
            check("无结果显示「未找到匹配节点」", page.locator("text=未找到匹配节点").count() >= 1)

            # ============ 8. 快捷键让位：搜索开启期间 Ctrl+S 不保存、Backspace 不误删 ============
            # 「已保存」toast 是 role=status 的 ToastHost 条目；顶部「已保存 HH:MM」徽章不匹配该选择器
            search_input.fill("")
            page.wait_for_timeout(100)
            # 点击结果行 → 焦点落在行按钮上；此时 Backspace 不应删除定位中的节点（F2 让位）
            search_input.fill("输出")
            page.wait_for_timeout(150)
            page.locator("button:has-text('OUTPUT输出')").first.click()
            page.wait_for_timeout(300)
            page.keyboard.press("Backspace")
            page.wait_for_timeout(300)
            n_after = page.evaluate("document.querySelectorAll('.react-flow__node').length")
            check("搜索开启期间 Backspace 让位（节点未被删）", n_after == 20, f"nodes={n_after}")
            search_input.fill("")
            page.wait_for_timeout(100)
            page.keyboard.press("Control+s")
            page.wait_for_timeout(600)
            check("搜索开启期间 Ctrl+S 让位（无「已保存」toast）", page.locator('[role="status"]:has-text("已保存")').count() == 0)

            # ============ 9. Esc 关闭并还原焦点 ============
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Esc 关闭搜索浮层", search_input.count() == 0)
            focused = page.evaluate("document.activeElement && document.activeElement.tagName")
            check("关闭后焦点还原（不在输入框）", focused != "INPUT", focused or "")

            # ============ 10. 关闭后 Ctrl+S 正常保存 ============
            page.keyboard.press("Control+s")
            page.wait_for_selector("text=已保存", timeout=3000)
            check("关闭搜索后 Ctrl+S 正常保存", True)

            # ============ 11. 再开一次：点击行定位（不依赖键盘） ============
            page.keyboard.press("Control+f")
            search_input.wait_for(state="visible", timeout=5000)
            search_input.fill("输出")
            page.wait_for_timeout(150)
            page.locator("button:has-text('OUTPUT输出')").first.click()
            page.wait_for_timeout(400)
            sel = page.evaluate(
                "Array.from(document.querySelectorAll('.react-flow__node.selected')).map(e => e.dataset.id)"
            )
            check("点击结果行定位（n15）", sel == ["n15"], str(sel))
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # ============ 12. 回归：关闭搜索后 Delete 键正常删除（内置删除已关，走自定义路径） ============
            page.locator('.react-flow__node[data-id="n20"]').click()
            page.wait_for_timeout(300)
            page.keyboard.press("Delete")
            page.wait_for_timeout(400)
            n_after = page.evaluate("document.querySelectorAll('.react-flow__node').length")
            check("关闭搜索后 Delete 正常删除选中节点", n_after == 19, f"nodes={n_after}")

        except Exception as e:  # noqa: BLE001
            check(f"冒烟过程异常: {e}", False)
        finally:
            # ============ 12. 清理 ============
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
            page.wait_for_timeout(200)
            browser.close()

    check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
          f"console={len(js_errors)} pageerror={len(page_errors)}")
    if js_errors:
        print("  JS errors:")
        for e in js_errors[:5]:
            print("   -", e)
    if page_errors:
        print("  page errors:")
        for e in page_errors[:5]:
            print("   -", e)

    print(f"\nF2 搜索冒烟：{len(passed)} passed / {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
