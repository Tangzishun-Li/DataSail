#!/usr/bin/env python3
# UI-T6 画布截图：节点全览 / 试运行着色 + 连线流动 / 小地图
# 前置：本 worktree 后端 :8023 + vite :5192 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8023）
import json
import os
import sqlite3
import tempfile
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5193"
API = "http://127.0.0.1:8023"
SHOTS = "/Users/litz/codespace/DataSail/.worktrees/t_9be0983d/docs/screenshots/t6-canvas"


def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def ensure_datasource(token):
    """重建临时 sqlite 库并让数据源指向它（上次运行的临时库已被系统清理）。"""
    db_path = os.path.join(tempfile.gettempdir(), "datasail_t6_canvas.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL); DELETE FROM orders;"
        "INSERT INTO orders VALUES ('east', 100), ('east', 200), ('west', 50), ('north', 80), ('south', 120);"
    )
    conn.commit()
    conn.close()
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"].startswith("t6-canvas"):
            api(f"/api/datasources/{d['id']}", "PUT", {"name": d["name"], "db_type": "sqlite", "options": {"path": db_path}}, token)
            print(f"  数据源 {d['id']} 路径已更新 -> {db_path}")


def main():
    os.makedirs(SHOTS, exist_ok=True)
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    ensure_datasource(token)
    _, flows = api("/api/flows", token=token)
    by_name = {f["name"]: f["id"] for f in flows}
    overview_id = by_name["t6-canvas 节点全览"]
    run_id = by_name["t6-canvas 试运行着色"]
    print(f"流程: 全览={overview_id} 试运行={run_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=2)
        js_errors = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(1500)

        # ---- 1. 节点全览（14 类节点，全部铺开） ----
        page.goto(BASE + f"/#/flows/{overview_id}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(2600)
        # 双击空白 = 适应画布
        page.mouse.dblclick(800, 500)
        page.wait_for_timeout(1200)
        page.screenshot(path=f"{SHOTS}/1_节点全览.png")
        print("截图: 1_节点全览.png")

        # ---- 2. 试运行着色 + 连线流动（流程 2：n2 成功 / n3 读缺失表失败） ----
        page.goto(BASE + f"/#/flows/{run_id}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(2200)
        page.mouse.dblclick(800, 500)  # 适应画布
        page.wait_for_timeout(900)
        # 点击功能区「试运行」（RibbonTool primary）
        page.click("button:has-text('试运行')")
        page.wait_for_timeout(3500)  # 等运行 + 着色 + 动画生效
        page.screenshot(path=f"{SHOTS}/2_试运行着色_连线流动.png")
        print("截图: 2_试运行着色_连线流动.png")

        # ---- 3. 小地图特写（全览流程右下角） ----
        page.goto(BASE + f"/#/flows/{overview_id}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(2400)
        page.mouse.dblclick(800, 500)
        page.wait_for_timeout(1000)
        minimap = page.locator(".react-flow__minimap")
        minimap.screenshot(path=f"{SHOTS}/3_小地图.png")
        print("截图: 3_小地图.png")

        print("JS 错误:", js_errors if js_errors else "无")
        browser.close()


if __name__ == "__main__":
    main()
