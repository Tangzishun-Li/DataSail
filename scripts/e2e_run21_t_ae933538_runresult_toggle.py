#!/usr/bin/env python3
"""t_ae933538 E2E 冒烟：试运行结果画布叠加开关（用户反馈「试运行是什么？怎么隐藏？」）。

覆盖（验收标准）：
1) 画布搭 查询→输出，点「试运行」→ 断言画布叠加出现：
   节点着色（.ds-pulse-dot 绿点 ×2）+ 连线动画（.react-flow__edge.animated）+ 节点悬浮预览（"行 · 前"）；
2) 视图 tab 点「试运行结果 关」→ 断言叠加全部消失：无 pulse-dot、无 animated 边、悬浮不再出预览表；
3) 再点「试运行结果 开」→ 断言叠加恢复（着色/动画回来）；
4) 右侧结果面板（DebugPanel）不受开关影响——关闭叠加后仍在；
5) 全程 0 JS error；结束清理（删流程/数据源/运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_t_ae933538_runresult_toggle.py [base_url] [api_url] [meta_db]
前置: 本分支后端(8024) + 前端(5184) 已启动（独立库 /tmp/datasail_run21t.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5184"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8024"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run21t.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run21-t-runresult-toggle")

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
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def seed() -> tuple:
    """数据源 + 查询→输出 流程（发布）。返回 (token, flow_id, flow_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"T开关冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("T开关冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "T开关冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    # 数据源：3 行简单值
    db_path = os.path.join("/tmp", f"datasail_run21t_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INTEGER, city TEXT)")
    for i, c in enumerate(["北京", "上海", "广州"]):
        conn.execute("INSERT INTO t VALUES (?, ?)", (i + 1, c))
    conn.commit()
    conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "T开关冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查城市", "config": {"datasource_id": ds_id, "sql": "SELECT id, city FROM t ORDER BY id", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    return token, flow_id, flow_name


def cleanup(token: str, flow_id: int):
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "T开关冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, flows = api("/api/flows?archived=true", token=token)
    for f in flows:
        if f["name"].startswith("T开关冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
            conn.commit()
            left = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
            check("无孤儿运行记录", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理运行记录", False, str(e))
        finally:
            conn.close()
    else:
        check("清理运行记录", False, f"meta db 不存在: {META_DB}")


def main():
    token, flow_id, flow_name = seed()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")
    st, _ = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("试运行（API 预热）", st == 200, f"status={st}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            os.makedirs(SHOTS, exist_ok=True)

            # ===== 1) 画布试运行 → 叠加出现（着色 + 动画 + 悬浮预览） =====
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_timeout(2500)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_timeout(3000)

            pulse = lambda: page.locator(".react-flow__node .ds-pulse-dot")
            animated = lambda: page.locator(".react-flow__edge.animated")
            page.wait_for_function(
                "() => document.querySelectorAll('.react-flow__node .ds-pulse-dot').length >= 2", timeout=8000
            )
            check("节点着色出现（绿点 ≥2）", pulse().count() >= 2, f"dots={pulse().count()}")
            page.wait_for_function(
                "() => document.querySelectorAll('.react-flow__edge.animated').length >= 1", timeout=5000
            )
            check("连线动画出现（animated 边）", animated().count() >= 1, f"edges={animated().count()}")

            out_node = page.locator(".react-flow__node", has_text="输出").first
            out_node.hover()
            page.wait_for_function(
                "() => [...document.querySelectorAll('div')].some(d => d.textContent.includes('行 · 前'))",
                timeout=8000,
            )
            check("节点悬浮预览出现（行 · 前）", True)
            page.screenshot(path=os.path.join(SHOTS, "overlay-on.png"))
            # 移开鼠标关预览
            page.mouse.move(20, 20)
            page.wait_for_timeout(500)

            # ===== 2) 视图 tab → 试运行结果 关 → 叠加全部消失 =====
            page.get_by_text("视图", exact=True).first.click()
            page.wait_for_timeout(400)
            page.get_by_text("试运行结果 开", exact=False).first.click()
            page.wait_for_timeout(800)
            check("按钮变为「试运行结果 关」", page.get_by_text("试运行结果 关", exact=False).count() >= 1)
            check("节点着色消失（0 绿点）", pulse().count() == 0, f"dots={pulse().count()}")
            check("连线动画消失（0 animated 边）", animated().count() == 0, f"edges={animated().count()}")

            # 悬浮预览不再出现
            out_node.hover()
            page.wait_for_timeout(1000)
            preview_visible = any("行 · 前" in (el.inner_text() or "") for el in page.locator("div").all())
            check("悬浮预览不再出现", not preview_visible)
            page.screenshot(path=os.path.join(SHOTS, "overlay-off.png"))

            # 右侧结果面板不受影响（仍在；面板根类名 ds-slide-up，与画布叠加独立）
            panel_count = page.locator(".ds-slide-up").count()
            check("右侧结果面板仍在（不受开关影响）", panel_count >= 1, f"panels={panel_count}")

            # ===== 3) 再点「试运行结果 开」→ 叠加恢复 =====
            page.get_by_text("试运行结果 关", exact=False).first.click()
            page.wait_for_timeout(800)
            check("按钮回到「试运行结果 开」", page.get_by_text("试运行结果 开", exact=False).count() >= 1)
            page.wait_for_function(
                "() => document.querySelectorAll('.react-flow__node .ds-pulse-dot').length >= 2", timeout=8000
            )
            check("节点着色恢复（绿点 ≥2）", pulse().count() >= 2, f"dots={pulse().count()}")
            check("连线动画恢复（animated 边）", animated().count() >= 1, f"edges={animated().count()}")
            page.screenshot(path=os.path.join(SHOTS, "overlay-back.png"))

            check("全程 0 JS error", not js_errors and not page_errors, f"console={len(js_errors)} page={len(page_errors)}")
            if js_errors:
                print("  JS errors:", js_errors[:5])
    finally:
        cleanup(token, flow_id)

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
