#!/usr/bin/env python3
"""A1 整合回归截图归档：空画布引导 / 模板骨架 / 长流程 1:1 / 缩放控件+小地图 / join 卡片 / 试运行面板。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_a1_shots.py
（依赖已启动的隔离实例 5174/8001；测试数据自建自删，输出 docs/screenshots/run12_a1_final/*.png）
"""
import json
import os
import urllib.request

BASE = os.environ.get("DS_E2E_BASE") or "http://127.0.0.1:5174"
API = os.environ.get("DS_E2E_API") or "http://127.0.0.1:8001"
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "screenshots", "run12_a1_final")

from playwright.sync_api import sync_playwright


def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(body).encode()
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def main():
    os.makedirs(OUT, exist_ok=True)
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 数据源（SQL 卡片显示数据源名）
    ds = api("/api/datasources", "POST", {"name": "本地示例库", "db_type": "sqlite", "options": {"path": "/tmp/datasail_shots.db"}}, token=token)
    ds_id = ds["id"]

    def flow(name, nodes, edges):
        return api("/api/flows", "POST", {"name": name, "description": "", "dsl": {"nodes": nodes, "edges": edges}}, token=token)

    # Flow B：join 卡片（显示名 + SQL 数据源名）
    flow_b = flow("A1截图-连接", [
        {"id": "n1", "type": "constant", "label": "左表常量", "config": {"fields": ["id", "name"], "rows": [{"id": 1, "name": "甲"}]}},
        {"id": "n2", "type": "constant", "label": "右表常量", "config": {"fields": ["id", "city"], "rows": [{"id": 1, "city": "北京"}]}},
        {"id": "n3", "type": "join", "label": "表连接", "config": {"left_node": "n1", "right_node": "n2", "join_type": "inner", "left_key": "id", "right_key": "id", "right_prefix": ""}},
        {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
    ], [
        {"id": "e1", "source": "n1", "target": "n3"},
        {"id": "e2", "source": "n2", "target": "n3"},
        {"id": "e3", "source": "n3", "target": "n4"},
    ])

    # Flow C：18 节点长链（打开 1:1 居中开始节点）
    nodes = [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 120, "y": 100}}]
    edges = []
    for i in range(2, 18):
        nodes.append({"id": f"n{i}", "type": "sql_source", "label": f"查询{i}",
                      "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}},
                      "position": {"x": 120 + (i - 1) * 240, "y": 100}})
        edges.append({"id": f"e{i - 1}", "source": f"n{i - 1}", "target": f"n{i}"})
    nodes.append({"id": "n18", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 120 + 17 * 240, "y": 100}})
    edges.append({"id": "e17", "source": "n17", "target": "n18"})
    flow_c = flow("A1截图-长链", nodes, edges)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(BASE + "/#/login")
        page.locator("input.input").first.fill("admin")
        page.fill('input[type="password"]', "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)

        # 1) 空画布引导浮层 + 模板入口（新建流程带开始节点 → 删除后出现引导）
        page.click("button:has-text('新建流程')")
        page.wait_for_selector("form input", timeout=5000)
        page.fill("form input", "A1截图-空画布")
        page.click("form button:has-text('创建并打开')")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(400)
        page.click(".react-flow__node >> nth=0")
        page.keyboard.press("Delete")
        page.wait_for_selector("text=从左侧节点库拖入", timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=os.path.join(OUT, "1_empty_canvas_guide.png"))

        # 2) 一键模板骨架（4 节点 + 3 边 + fitView）
        page.click("button:has-text('使用示例模板')")
        page.wait_for_selector(".react-flow__edge", timeout=10000)
        page.wait_for_timeout(900)
        page.screenshot(path=os.path.join(OUT, "2_template_skeleton.png"))

        # 3) 长流程打开 1:1 居中开始节点（zoom≈1）
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=A1截图-长链", timeout=10000)
        page.click("text=A1截图-长链")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(900)
        vp = page.eval_on_selector(".react-flow__viewport",
            "e => { const s = e.getAttribute('style'); const m = s.match(/translate\\(([-\\d.]+)px, (-?[\\d.]+)px\\) scale\\(([\\d.]+)\\)/); return m ? {x: parseFloat(m[1]), y: parseFloat(m[2]), z: parseFloat(m[3])} : null }")
        print("long-flow viewport:", vp)
        page.screenshot(path=os.path.join(OUT, "3_long_flow_zoom1.png"))

        # 4) 中文缩放控件 + 小地图（点「缩小」控件两次让控件/小地图完整入镜）
        page.click("button[title^='缩小']")
        page.click("button[title^='缩小']")
        page.wait_for_timeout(600)
        page.screenshot(path=os.path.join(OUT, "4_controls_minimap.png"))

        # 5) join 卡片特写（显示名 + 数据源名，无裸 ID）
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=A1截图-连接", timeout=10000)
        page.click("text=A1截图-连接")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(800)
        join_card = page.locator(".react-flow__node:has-text('表连接')").first
        join_card.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        join_card.screenshot(path=os.path.join(OUT, "5_join_card.png"))

        # 6) 试运行面板（显示名 + N 行 · M 字段 + 定位，无数值噪声）
        page.click("button:has-text('试运行')")
        page.wait_for_selector("text=试运行结果", timeout=15000)
        page.wait_for_timeout(600)
        page.screenshot(path=os.path.join(OUT, "6_debug_panel.png"))

        browser.close()

    # 清理自建流程
    for f in (flow_b, flow_c):
        try:
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
        except Exception:
            pass
    try:
        api(f"/api/datasources/{ds_id}", "DELETE", token=token)
    except Exception:
        pass
    print("screenshots ->", os.path.abspath(OUT))


if __name__ == "__main__":
    main()
