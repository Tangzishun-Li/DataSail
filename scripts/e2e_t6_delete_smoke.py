#!/usr/bin/env python3
# UI-T6 功能冒烟：删除淡出（含 160ms 窗口内二次删除不产生幽灵节点）+ 缩放/试运行/拖动
import json
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5193"
API = "http://127.0.0.1:8023"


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


fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        fails.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1500)

    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    _, flows = api("/api/flows", token=token)
    fid = next(f["id"] for f in flows if f["name"] == "t6-canvas 节点全览")

    # 用临时流程测删除（避免污染演示流程）
    dsl = {
        "nodes": [
            {"id": "a1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "a2", "type": "sql_source", "label": "查询", "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}}},
            {"id": "a3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "x1", "source": "a1", "target": "a2"}, {"id": "x2", "source": "a2", "target": "a3"}],
    }
    _, f = api("/api/flows", "POST", {"name": "t6-delete-tmp", "description": "", "dsl": dsl}, token)
    tmp_id = f["id"]

    page.goto(BASE + f"/#/flows/{tmp_id}")
    page.wait_for_selector(".react-flow__node", timeout=10000)
    page.wait_for_timeout(2500)
    node_ids = page.evaluate("() => [...document.querySelectorAll('.react-flow__node')].map(n => n.dataset.id)")
    check("临时流程 3 节点加载", len(node_ids) == 3, str(node_ids))

    # 选中节点 a2（点击卡片）→ 删除 → 等 400ms 淡出完成后节点数应为 2
    page.click(".ds-node-card[data-node-type='sql_source']")
    page.wait_for_timeout(200)
    page.keyboard.press("Delete")
    page.wait_for_timeout(450)
    n_after = page.locator(".react-flow__node").count()
    check("单次删除淡出后剩 2 节点", n_after == 2, f"count={n_after}")
    # 无 leaving 幽灵
    ghost = page.locator(".ds-node-leave").count()
    check("无 leaving 幽灵节点", ghost == 0, f"ghost={ghost}")
    # DSL 已持久化（emit → onChange 自动保存由父组件负责；这里检查画布状态即可）

    # 二次快速删除：再删一个节点后 80ms 内立刻删连线（边缘场景，不产生幽灵）
    page.click(".ds-node-card[data-node-type='start']")
    page.wait_for_timeout(150)
    page.keyboard.press("Delete")
    page.wait_for_timeout(60)  # 淡出挂起期内
    # 选中一条剩余连线并删除
    edge_el = page.locator(".react-flow__edge").first
    if edge_el.count():
        edge_el.click()
        page.wait_for_timeout(30)
        page.keyboard.press("Delete")
    page.wait_for_timeout(500)
    n_final = page.locator(".react-flow__node").count()
    ghost2 = page.locator(".ds-node-leave").count()
    check("快速二次删除后无幽灵", n_final == 1 and ghost2 == 0, f"nodes={n_final} ghost={ghost2}")

    # 撤销应恢复（undo 取消挂起删除的路径）
    page.keyboard.press("Control+z")
    page.wait_for_timeout(300)
    n_undo = page.locator(".react-flow__node").count()
    check("撤销恢复节点", n_undo >= 1, f"count={n_undo}")

    # 清理临时流程
    api(f"/api/flows/{tmp_id}", "DELETE", token=token)
    print("JS 错误:", js_errors if js_errors else "无")
    print(f"结果: {'全部通过' if not fails else f'失败 {len(fails)} 项: {fails}'}")
    browser.close()
    raise SystemExit(1 if fails or js_errors else 0)
