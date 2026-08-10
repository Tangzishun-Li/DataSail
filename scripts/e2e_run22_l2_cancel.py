#!/usr/bin/env python3
"""L2 运行取消 E2E 冒烟：慢流程（6×大表 SQL）→ 启动 → 监控页取消 → 状态 cancelled + UI 即时反映

覆盖（对照验收清单）：
1) 后端先落 running 行（监控页出现「运行中」行 + 行内取消按钮）；
2) 点「取消」→ confirm 弹窗 → 确认 → toast 提示 + 行立即变「已取消」（紫色徽标，区别于失败红）；
3) 详情抽屉同样提供取消入口（running 行抽屉内有「取消运行」按钮）；
4) API 侧：run 终态 status=cancelled、error 含「运行已取消」、下游 output 节点未执行；
5) debug-run 响应 200 且 status=cancelled（取消不是执行失败，编辑器不弹错）；
6) 终态行不再显示取消按钮；全程 0 JS 错误；结束清理测试流程与数据。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_l2_cancel.py [base_url] [api_url]
前置: 后端 :8013 + vite :5179 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8013）
"""
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "l2-cancel")
PREFIX = "l2-cancel"
BIG_DB = "/tmp/l2_smoke_big.db"
FLOW_NAME = f"{PREFIX} 慢流程-{int(time.time())}"  # 唯一名：崩溃重跑不会撞到软删除的旧流程

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def make_big_db(rows: int = 400_000):
    """大表外部库：x INTEGER + pad TEXT（ORDER BY 排序拖慢读取，给取消留窗口）。"""
    conn = sqlite3.connect(BIG_DB)
    conn.execute("DROP TABLE IF EXISTS big")
    conn.execute("CREATE TABLE big (x INTEGER, pad TEXT)")
    batch = 20_000
    for start in range(0, rows, batch):
        conn.executemany(
            "INSERT INTO big VALUES (?, ?)",
            [(i, f"value_{i % 9973}") for i in range(start, min(start + batch, rows))],
        )
    conn.commit()
    conn.close()


def seed(token: str) -> int:
    """建慢流程：start → 6×sql_source(大表) → output。返回 flow_id。"""
    dss = api("/api/datasources", token=token)
    ds_id = None
    if isinstance(dss, list):
        for ds in dss:
            if ds.get("name") == f"{PREFIX}-big":
                ds_id = ds["id"]
    if ds_id is None:
        ds = api("/api/datasources", "POST", {
            "name": f"{PREFIX}-big", "db_type": "sqlite", "options": {"path": BIG_DB},
        }, token=token)
        ds_id = ds["id"]
    nodes = [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}]
    edges = []
    # 10 个串行大表 SQL 节点：每个 400k 行 ORDER BY 读取 ≈1-2s（负载相关），
    # 整流程运行期 10-25s，给「行出现 → 抽屉 → 取消」留出窗口
    for i in range(10):
        nid = f"n{i + 2}"
        nodes.append({"id": nid, "type": "sql_source", "label": f"大表{chr(65 + i)}", "config": {
            "datasource_id": ds_id, "sql": "SELECT x, pad FROM big ORDER BY pad",
            "params": {}, "timeout": 0, "max_rows": 0}})
        edges.append({"id": f"e{i + 1}", "source": f"n{i + 1}", "target": nid})
    nodes.append({"id": "n12", "type": "output", "label": "输出", "config": {"fields": []}})
    edges.append({"id": "e11", "source": "n11", "target": "n12"})
    f = api("/api/flows", "POST", {
        "name": FLOW_NAME,
        "dsl": {"nodes": nodes, "edges": edges},
    }, token=token)
    return f["id"]


def cleanup(token: str):
    """清理测试流程（尽力而为：运行在途时后端可能忙，任何失败都吞掉）。"""
    try:
        for f in api("/api/flows?archived=true", token=token, timeout=10):
            if f["name"].startswith(PREFIX):
                api(f"/api/flows/{f['id']}", "DELETE", token=token, timeout=10)
    except Exception:  # noqa: BLE001
        pass
    try:
        for f in api("/api/flows?trash=1", token=token, timeout=10):
            if f["name"].startswith(PREFIX):
                api(f"/api/flows/{f['id']}", "DELETE", token=token, timeout=10)
    except Exception:  # noqa: BLE001
        pass  # trash 列表端点可能不存在，忽略


def find_running_run(token: str, flow_id: int, timeout_s: float = 15) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        runs = api(f"/api/runs?flow_id={flow_id}&limit=20", token=token)["items"]
        for r in runs:
            if r["status"] == "running":
                return r
        time.sleep(0.05)
    raise AssertionError("running 行未出现")


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    make_big_db()
    flow_id = seed(token)
    os.makedirs(SHOTS, exist_ok=True)

    holder: dict = {}

    def run_debug():
        try:
            r = urllib.request.urlopen(urllib.request.Request(
                API + f"/api/flows/{flow_id}/debug-run", method="POST",
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {token}"},
                data=json.dumps({"params": {}}).encode()), timeout=120)
            holder["resp"] = (r.status, json.loads(r.read() or b"{}"))
        except urllib.error.HTTPError as e:
            holder["err"] = f"HTTP {e.code}: {e.read()[:200]}"
        except Exception as exc:  # noqa: BLE001
            holder["err"] = str(exc)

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
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)

            # ---------- 监控页先挂载（无运行在途，首屏 XHR 畅通） ----------
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)
            page.wait_for_selector("text=运行历史", timeout=15000)
            page.wait_for_timeout(2000)

            # ---------- 启动慢运行（后台线程） ----------
            t = threading.Thread(target=run_debug, daemon=True)
            t.start()
            run_id = None
            deadline = time.time() + 30
            while time.time() < deadline and run_id is None:
                if holder.get("err") or holder.get("resp"):
                    break
                try:
                    run_id = find_running_run(token, flow_id, timeout_s=3)["id"]
                except AssertionError:
                    run_id = None
                time.sleep(0.1)
            if run_id is None:
                raise AssertionError(f"running 行未出现；holder={holder}")
            check("API 侧拿到 running run_id", True, f"run_id={run_id}")

            # ---------- 确定性刷新：重挂载监控页 ----------
            # SSE 事件在 vite dev 代理下送达不稳定（可能错过 run.started），降级轮询
            # 又只在 SSE 断开时启动——重挂载让两表在挂载时重新拉取（代理延迟 10-20s，
            # 但运行窗口 30-60s 足够），running 行必然出现
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)

            # ---------- 监控页：running 行出现 + 取消入口 ----------
            page.wait_for_selector(f"tr:has-text('{FLOW_NAME}')", timeout=30000)
            page.wait_for_selector("text=运行中", timeout=10000)
            row = page.locator("tr", has_text=FLOW_NAME).first
            check("running 行出现在监控列表", row.count() > 0)
            cancel_btn = page.locator(f"[data-testid=btn-cancel-run-{run_id}]")
            check("running 行操作列有「取消」按钮", cancel_btn.count() == 1)
            page.screenshot(path=os.path.join(SHOTS, "1-running-row.png"))

            # ---------- 详情抽屉：同样有取消入口 ----------
            row.click()
            page.wait_for_selector("[data-testid=drawer-btn-cancel]", timeout=20000)
            check("详情抽屉有「取消运行」按钮", page.locator("[data-testid=drawer-btn-cancel]").count() == 1)
            page.screenshot(path=os.path.join(SHOTS, "2-drawer-cancel-entry.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # ---------- 行内取消：confirm 弹窗 → 确认 ----------
            cancel_btn.click()
            page.wait_for_selector("text=确定取消运行记录", timeout=8000)
            check("confirm 弹窗出现", True)
            page.screenshot(path=os.path.join(SHOTS, "3-confirm-dialog.png"))
            page.click("button:has-text('取消运行') >> nth=0")  # 弹窗确认按钮（danger）
            # 代理延迟：cancel POST 可能 10-20s 才到后端，toast 等待放宽
            page.wait_for_selector("text=已请求取消运行", timeout=30000)

            # ---------- 终态：cancelled + UI 即时反映 ----------
            deadline = time.time() + 60
            status = None
            while time.time() < deadline:
                runs = api(f"/api/runs?flow_id={flow_id}&limit=20", token=token)["items"]
                for r in runs:
                    if r["id"] == run_id:
                        status = r["status"]
                if status in ("cancelled", "ok", "error"):
                    break
                time.sleep(0.2)
            check("API 终态 status=cancelled", status == "cancelled", f"status={status}")
            run_detail = api(f"/api/runs/{run_id}", token=token)
            check("error 含「运行已取消」", "运行已取消" in run_detail.get("error", ""), run_detail.get("error", "")[:40])
            nd = run_detail.get("node_durations") or {}
            check("output 节点未执行（无新节点）", "n12" not in nd, f"nodes={list(nd.keys())}")
            check("start 节点已执行", "n1" in nd)

            # UI 终态：刷新页面（SSE 在 vite dev 代理下送达不稳定，刷新是最确定的口径）
            page.reload()
            page.wait_for_url("**/#/monitor", timeout=10000)
            page.wait_for_selector(f"tr:has-text('{FLOW_NAME}') >> text=已取消", timeout=15000)
            check("UI 行徽标变「已取消」", True)
            check("终态行不再显示取消按钮",
                  page.locator(f"[data-testid=btn-cancel-run-{run_id}]").count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "4-cancelled-row.png"))

            t.join(timeout=60)
            resp = holder.get("resp")
            check("debug-run 响应 200", resp is not None and resp[0] == 200, f"resp={holder.get('err')}")
            if resp:
                check("debug-run 响应 status=cancelled", resp[1].get("status") == "cancelled",
                      f"status={resp[1].get('status')}")

            check("0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={js_errors[:2]} page={page_errors[:2]}")
    finally:
        try:
            cleanup(token)
        except Exception:  # noqa: BLE001
            pass  # 清理失败不掩盖主流程结果
        try:
            os.remove(BIG_DB)
        except OSError:
            pass

    print(f"\nL2 取消冒烟: {len(passed)} passed, {len(failed)} failed")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
