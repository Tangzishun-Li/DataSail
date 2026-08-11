#!/usr/bin/env python3
"""Run23-C E2E 冒烟：结果表格单元格右键复制（ResultTable 共享组件——试运行预览 / 运行详情抽屉两处回归）。

验收覆盖（≥12 断言，0 JS error）：
1) 画布搭 查询→输出，试运行出结果表（节点悬浮预览）：右键单元格弹出自绘菜单
   （[data-testid=ds-result-ctx-menu]），菜单 3 项齐全（复制单元格 / 复制整行·制表符 / 复制整行·JSON）；
2) 复制单元格 → 剪贴板 = 原始值（数值 9999 不带千分位，与显示格式「9,999」区分）；
   长文本（>200 字符，显示截断）复制全文不截断；
3) 空单元格（null）：菜单项显示「（空）」→ 复制得空串，toast「已复制单元格（空）」；
4) 复制整行（制表符）→ 精确串 "1\\t深圳\\t9999\\t丁\\n"；复制整行（JSON）→ JSON.parse 字段与列序一致；
5) 表格外左键点击关闭菜单；右键另一单元格菜单跟随（位置变化）；
6) 运行详情抽屉响应预览表回归：右键同样弹菜单 + 复制单元格生效（共享组件）；
7) 全程 0 JS error；结束清理（删流程/数据源/Key/运行记录，无孤儿 flow_runs）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_c_result_copy.py [base_url] [api_url] [meta_db]
前置: 后端(8023, DATABASE_URL=sqlite:////tmp/datasail_run23c.db) + 前端(vite 5184, VITE_PROXY_TARGET=http://127.0.0.1:8023) 已启动。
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
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8023"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run23c.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run23-c-result-copy")

# 数据：id1 全值（9999 验证千分位区分）；id2 note=null（空单元格）；id3 长文本（>200 字符，显示截断复制全文）
LONG_NOTE = "长文本" * 90  # 270 字符 > MAX_TEXT_LEN(200)
ROWS = [
    {"id": 1, "city": "深圳", "amount": 9999, "note": "丁"},
    {"id": 2, "city": "上海", "amount": 90, "note": None},
    {"id": 3, "city": "北京", "amount": 5, "note": LONG_NOTE},
]
ROW1_TSV = "1\t深圳\t9999\t丁\n"
ROW2_TSV = "2\t上海\t90\t\n"
ROW1_JSON = {"id": 1, "city": "深圳", "amount": 9999, "note": "丁"}

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", key: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("X-API-Key", key)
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
    """数据源 + 查询→输出 流程（发布 + API Key）。返回 (token, flow_id, api_key, flow_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"C复制冒烟-{stamp}"
    # 清理旧残留（重跑安全）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("C复制冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "C复制冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("C复制冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 数据源：3 行（含 null 与长文本）
    db_path = os.path.join("/tmp", f"datasail_run23c_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE city_stats (id INTEGER, city TEXT, amount REAL, note TEXT)")
    for r in ROWS:
        conn.execute("INSERT INTO city_stats VALUES (?, ?, ?, ?)", (r["id"], r["city"], r["amount"], r["note"]))
    conn.commit()
    conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "C复制冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查城市", "config": {"datasource_id": ds_id, "sql": "SELECT id, city, amount, note FROM city_stats ORDER BY id", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    _, k = api("/api/apikeys", "POST", {"name": "C复制冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    # 试运行（生成运行记录供抽屉回归）
    st, _ = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("试运行（API 预热，生成运行记录）", st == 200, f"status={st}")
    return token, flow_id, k["key"], flow_name


def cleanup(token: str, flow_id: int):
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("C复制冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "C复制冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, flows = api("/api/flows?archived=true", token=token)
    for f in flows:
        if f["name"].startswith("C复制冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
            conn.commit()
            left = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
            check("清理：无孤儿运行记录", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理：运行记录", False, str(e))
        finally:
            conn.close()
    else:
        check("清理：运行记录", False, f"meta db 不存在: {META_DB}")


def main():
    token, flow_id, api_key, flow_name = seed()
    check("预置流程并发布", bool(flow_id), f"flow_id={flow_id}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            # 剪贴板读写权限：复制断言依赖 navigator.clipboard.readText()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, permissions=["clipboard-read", "clipboard-write"])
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

            def clip() -> str:
                return page.evaluate("navigator.clipboard.readText()")

            def menu() -> object:
                return page.locator("[data-testid='ds-result-ctx-menu']")

            # ResultTable 定位：筛选带排序按钮的 table（悬浮预览卡 / 抽屉），
            # 排除 FlowEditorPage 试运行输出面板的朴素 <table className="tbl">（无右键菜单）。
            # 注意：filter(has=...) 的 inner locator 必须 page 级（scope 级会匹配 0 个，Playwright 行为）。
            rt = lambda scope=None: (scope if scope is not None else page).locator("table.tbl").filter(
                has=page.locator("thead button[aria-label^='按']")
            )

            # ===== 1) 画布试运行 → 输出节点悬浮预览表（ResultTable） =====
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_timeout(2500)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_timeout(3500)
            out_node = page.locator(".react-flow__node", has_text="输出").first
            out_node.hover()
            page.wait_for_selector("table.tbl", timeout=8000)
            page.wait_for_timeout(500)
            preview = rt().first
            rows = preview.locator("tbody tr")
            check("悬浮预览表出现 3 行数据", rows.count() == 3, f"rows={rows.count()}")

            # ===== 2) 右键单元格 → 自绘菜单弹出 =====
            first_row_cells = rows.nth(0).locator("td")
            first_row_cells.nth(2).click(button="right")  # amount=9999
            menu().wait_for(state="visible", timeout=5000)
            check("右键单元格弹出右键菜单", menu().count() == 1)
            check("菜单 3 项齐全（单元格/整行·制表符/整行·JSON）",
                  menu().locator("[data-testid='menu-copy-cell']").count() == 1
                  and menu().locator("[data-testid='menu-copy-row']").count() == 1
                  and menu().locator("[data-testid='menu-copy-row-json']").count() == 1)
            page.screenshot(path=os.path.join(SHOTS, "ctx-menu.png"))

            # ===== 3) 复制单元格：9999 → 剪贴板原始值（不带千分位） =====
            menu().locator("[data-testid='menu-copy-cell']").click()
            page.wait_for_timeout(300)
            got = clip()
            check("复制单元格值到剪贴板（9999 不带千分位）", got == "9999", f"clip={got!r}")
            check("复制成功 toast 提示", page.locator("text=已复制单元格").count() >= 1)
            check("复制后菜单自动关闭", menu().count() == 0)

            # ===== 4) 空单元格（note=null，id=2）：菜单项显示（空）+ 复制空串 =====
            rows.nth(1).locator("td").nth(3).click(button="right")  # note=null
            menu().wait_for(state="visible", timeout=5000)
            check("空单元格菜单项显示（空）", "（空）" in menu().locator("[data-testid='menu-copy-cell']").inner_text())
            menu().locator("[data-testid='menu-copy-cell']").click()
            page.wait_for_timeout(300)
            got = clip()
            check("复制空单元格得空串", got == "", f"clip={got!r}")
            check("空单元格 toast 提示（已复制单元格（空））", page.locator("text=已复制单元格（空）").count() >= 1)

            # ===== 5) 复制整行：制表符分隔精确串 =====
            rows.nth(0).locator("td").nth(0).click(button="right")
            menu().wait_for(state="visible", timeout=5000)
            menu().locator("[data-testid='menu-copy-row']").click()
            page.wait_for_timeout(300)
            got = clip()
            check("复制整行（制表符分隔）精确匹配", got == ROW1_TSV, f"clip={got!r}")

            # ===== 6) 复制整行 JSON：字段与列序一致 =====
            rows.nth(0).locator("td").nth(0).click(button="right")
            menu().wait_for(state="visible", timeout=5000)
            menu().locator("[data-testid='menu-copy-row-json']").click()
            page.wait_for_timeout(300)
            got = clip()
            try:
                parsed = json.loads(got)
                ok = parsed == ROW1_JSON
            except json.JSONDecodeError:
                parsed, ok = None, False
            check("复制整行 JSON 字段一致", ok, f"clip={got[:120]!r}")

            # ===== 7) 长文本单元格：显示截断但复制全文 =====
            rows.nth(2).locator("td").nth(3).click(button="right")
            menu().wait_for(state="visible", timeout=5000)
            displayed = rows.nth(2).locator("td").nth(3).inner_text()
            check("长文本显示被截断（≤200+…）", displayed.endswith("…") and len(displayed) < len(LONG_NOTE),
                  f"shown={len(displayed)}")
            menu().locator("[data-testid='menu-copy-cell']").click()
            page.wait_for_timeout(300)
            got = clip()
            check("复制长文本单元格为全文（不截断）", got == LONG_NOTE, f"len={len(got)}")

            # ===== 8) 表格外点击关闭菜单（画布空白，避开左侧节点面板） =====
            rows.nth(0).locator("td").nth(0).click(button="right")
            menu().wait_for(state="visible", timeout=5000)
            page.mouse.click(800, 470)
            page.wait_for_timeout(300)
            check("表格外点击关闭菜单", menu().count() == 0)

            # ===== 9) 右键另一单元格：菜单在新单元格处弹出（跟随） =====
            # 注意：菜单左上角=点击点，会盖住原单元格及右下区域，同表二次右键必被菜单拦截；
            # 故先外部点击关闭，再重新悬浮打开预览卡，右键另一单元格断言菜单位置变化。
            out_node.hover()
            page.wait_for_selector("table.tbl", timeout=8000)
            page.wait_for_timeout(400)
            rows.nth(0).locator("td").nth(0).click(button="right")
            menu().wait_for(state="visible", timeout=5000)
            pos1 = menu().bounding_box()
            page.mouse.click(800, 470)
            page.wait_for_timeout(400)
            out_node.hover()
            page.wait_for_timeout(500)
            rows.nth(0).locator("td").nth(1).click(button="right")
            menu().wait_for(state="visible", timeout=5000)
            pos2 = menu().bounding_box()
            moved = pos1 and pos2 and (abs(pos1["x"] - pos2["x"]) > 5 or abs(pos1["y"] - pos2["y"]) > 5)
            check("右键另一单元格菜单在新位置弹出（跟随）", menu().count() == 1 and moved, f"p1={pos1} p2={pos2}")
            page.mouse.click(800, 470)
            page.wait_for_timeout(300)

            # 移开鼠标 → 预览关闭
            page.mouse.move(20, 20)
            page.wait_for_timeout(500)

            # ===== 10) 运行详情抽屉回归：响应预览表同样获得右键复制 =====
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1200)
            recent = page.locator("[data-testid='recent-runs']")
            rrows = recent.locator("tbody tr")
            n = rrows.count()
            idx = [i for i in range(n) if flow_name in rrows.nth(i).inner_text()]
            check("最近运行列表找到本流程运行行", len(idx) >= 1, f"idx={idx}")
            rrows.nth(idx[0]).click()
            drawer = page.locator("[data-testid='run-detail-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("响应预览", exact=False).wait_for(state="visible", timeout=8000)
            dcell = rt(drawer).first.locator("tbody tr").nth(0).locator("td").nth(2)
            dcell.click(button="right")
            # 菜单 portal 到 body：必须用 page 级 locator（drawer scope 找不到）
            page.locator("[data-testid='ds-result-ctx-menu']").wait_for(state="visible", timeout=5000)
            check("抽屉响应预览表右键同样弹菜单", page.locator("[data-testid='ds-result-ctx-menu']").count() == 1)
            page.locator("[data-testid='menu-copy-cell']").click()
            page.wait_for_timeout(300)
            got = clip()
            check("抽屉复制单元格生效（9999）", got == "9999", f"clip={got!r}")
            page.screenshot(path=os.path.join(SHOTS, "drawer-copy.png"))
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)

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
