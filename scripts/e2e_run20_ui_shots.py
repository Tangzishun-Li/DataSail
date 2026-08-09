#!/usr/bin/env python3
"""UI-INTEG2 收口截图：6 张关键页面 → docs/screenshots/run20-ui/

登录页 / 流程列表 / 编辑器画布 / 监控页 / 调度页 / 文档页
手法参照 e2e_a1_shots.py：API 登录 + 自建演示流程（含节点）+ 真实运行记录，
Playwright 1440x900 全页截图，结束清理（删除演示流程）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_ui_shots.py
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "screenshots", "run20-ui")

from playwright.sync_api import sync_playwright


def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(body).encode()
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def main():
    os.makedirs(OUT, exist_ok=True)
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    auth = {"Authorization": f"Bearer {token}"}

    # 演示流程：start → constant → join 双路 → output，节点铺开 + 一条真实运行记录
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 60, "y": 240}},
        {"id": "n2", "type": "constant", "label": "订单表", "config": {"fields": ["id", "name", "amount"], "rows": [{"id": 1, "name": "甲", "amount": 100}, {"id": 2, "name": "乙", "amount": 200}]}, "position": {"x": 320, "y": 120}},
        {"id": "n3", "type": "constant", "label": "城市表", "config": {"fields": ["id", "city"], "rows": [{"id": 1, "city": "北京"}, {"id": 2, "city": "上海"}]}, "position": {"x": 320, "y": 380}},
        {"id": "n4", "type": "join", "label": "表连接", "config": {"left_node": "n2", "right_node": "n3", "join_type": "inner", "left_key": "id", "right_key": "id", "right_prefix": ""}, "position": {"x": 620, "y": 250}},
        {"id": "n5", "type": "transform", "label": "金额汇总", "config": {"operation": "aggregate", "group_by": ["city"], "aggregations": [{"field": "amount", "agg": "sum", "as": "total"}]}, "position": {"x": 920, "y": 250}},
        {"id": "n6", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 1220, "y": 250}},
    ]
    edges = [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n1", "target": "n3"},
        {"id": "e3", "source": "n2", "target": "n4"},
        {"id": "e4", "source": "n3", "target": "n4"},
        {"id": "e5", "source": "n4", "target": "n5"},
        {"id": "e6", "source": "n5", "target": "n6"},
    ]
    flow = api("/api/flows", "POST", {"name": "run20-演示流程", "description": "UI 收口截图演示：双表连接 + 聚合汇总", "dsl": {"nodes": nodes, "edges": edges}}, token=token)
    fid = flow["id"]

    # 发布 + 真实运行一次（生成运行记录 + node_status，供监控页展示）+ 建一个定时任务（供调度页展示）
    try:
        api(f"/api/flows/{fid}/publish", "POST", {}, token=token)
        api(f"/api/flows/{fid}/debug-run", "POST", {}, token=token)
        sch = api("/api/schedules", "POST", {
            "name": "run20-每日汇总", "flow_id": fid, "version": "v1",
            "cron": "0 9 * * *", "params": {}, "enabled": True, "max_retries": 1,
        }, token=token)
        sch_id = sch["id"]
    except Exception as e:
        print(f"  (造数失败，继续: {e})")
        sch_id = None

    shots = []

    def shoot(page, name, wait_ms=900):
        page.wait_for_timeout(wait_ms)
        p = os.path.join(OUT, name)
        page.screenshot(path=p, full_page=False)
        shots.append(p)
        print(f"  截图: {p}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        # 1) 登录页：无 token 新上下文
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(f"{BASE}/#/login", wait_until="networkidle")
        shoot(page, "01_login.png")
        ctx.close()

        # 2) 流程列表 + 3) 编辑器画布 + 4) 监控 + 5) 调度 + 6) 文档：登录态上下文
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(token)})")
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(f"{BASE}/#/flows", wait_until="networkidle")
        shoot(page, "02_flows.png")

        page.goto(f"{BASE}/#/flows/{fid}", wait_until="networkidle")
        page.wait_for_timeout(1200)  # 画布布局 + 入场动画
        shoot(page, "03_editor_canvas.png")

        page.goto(f"{BASE}/#/monitor", wait_until="networkidle")
        shoot(page, "04_monitor.png")

        page.goto(f"{BASE}/#/schedules", wait_until="networkidle")
        shoot(page, "05_schedules.png")

        page.goto(f"{BASE}/#/docs", wait_until="networkidle")
        shoot(page, "06_docs.png")

        js_errors = [e for e in errors]
        ctx.close()
        browser.close()

    # 清理演示流程（级联删定时任务/运行记录）
    try:
        if sch_id:
            api(f"/api/schedules/{sch_id}", "DELETE", token=token)
        api(f"/api/flows/{fid}", "DELETE", token=token)
        print("  演示流程已清理")
    except Exception as e:
        print(f"  清理失败: {e}")

    print(f"\n结果: {len(shots)} 张截图 -> {OUT}")
    if js_errors:
        print(f"JS 错误 {len(js_errors)} 个: {js_errors[:5]}")
        sys.exit(1)
    print("0 JS 错误")


if __name__ == "__main__":
    main()
