#!/usr/bin/env python3
"""Run20-B E2E 冒烟：结果表格表头吸顶 + 列宽拖拽（ResultTable 共享组件，试运行/运行详情/调试台共用）。

覆盖（验收标准）：
1) 试运行输出（节点悬浮预览表）拖动列宽手柄 → 列宽变化（>60px 且 <600px）；
2) 拖动中 body 挂 ds-col-resizing（user-select none）、无文本选中、松开即移除；
3) 容器纵向滚动时表头 sticky 保持可见（position sticky + top 0 + 不透明背景）；
4) 列宽总宽超容器 → 横向滚动（table-layout fixed + width max-content）；
5) 三处替换后回归：运行详情抽屉响应预览表 / 调试台调用历史表（徽标渲染）/ 节点定位（Ctrl+F 搜索）正常；
6) 单元格格式：null→「—」、数值千分位（1,234,567）；
7) 全程 0 JS error；结束清理（删除冒烟流程/数据源/Key/运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_b_result_table.py [base_url] [api_url] [meta_db]
前置: 本分支后端(8026) + 前端(5182) 已启动（独立库 /tmp/datasail_e2e_b.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5182"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8026"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_e2e_b.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run20-b-result-table")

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
    """数据源 + 主流程（可开放调用）+ 常量流程（6 行混合值，供悬浮预览/详情抽屉）。返回 (token, flow_id, api_key, const_flow_id, const_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"B冒烟-{stamp}"
    const_name = f"B常量-{stamp}"
    # 清理旧残留（前缀匹配，覆盖此前崩溃运行留下的孤儿）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith(("B冒烟-", "B常量-")):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "B冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("B冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 演示数据源
    db_path = os.path.join("/tmp", f"datasail_e2e_b_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL);"
        " DELETE FROM orders;"
        " INSERT INTO orders VALUES ('east', 100), ('west', 50), ('north', 7), ('south', 9999);"
    )
    conn.commit()
    conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "B冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查订单", "config": {"datasource_id": ds_id, "sql": "SELECT city, amount FROM orders WHERE city = '{{city}}'", "params": {"city": "input.city"}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    _, k = api("/api/apikeys", "POST", {"name": "B冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    # 常量流程：6 行混合值（整数/浮点/null/超长串），悬浮预览显示前 5 行
    long_note = "长" * 220
    rows = [
        {"id": 1, "city": "east", "amount": 1234567, "note": "备注A"},
        {"id": 2, "city": "west", "amount": 98.5, "note": None},
        {"id": 3, "city": "north", "amount": 0, "note": long_note},
        {"id": 4, "city": "south", "amount": 42, "note": "短"},
        {"id": 5, "city": "center", "amount": 7, "note": ""},
        {"id": 6, "city": "east2", "amount": 999, "note": "备注F"},
    ]
    const_dsl = {
        "nodes": [
            {"id": "c1", "type": "constant", "label": "常量", "config": {"rows": rows}},
            {"id": "c2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "c2"}],
    }
    _, cf = api("/api/flows", "POST", {"name": const_name, "description": "", "dsl": const_dsl}, token)
    const_flow_id = cf["id"]
    return token, flow_id, k["key"], const_flow_id, const_name


def cleanup(token: str, flow_id: int, const_flow_id: int):
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("B冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "B冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, flows = api("/api/flows?archived=true", token=token)
    for f in flows:
        if f["name"].startswith(("B冒烟-", "B常量-")):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM flow_runs WHERE flow_id IN (?, ?)", (flow_id, const_flow_id))
            conn.commit()
            left = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id IN (?, ?)", (flow_id, const_flow_id)).fetchone()[0]
            check("无孤儿运行记录", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理运行记录", False, str(e))
        finally:
            conn.close()
    else:
        check("清理运行记录", False, f"meta db 不存在: {META_DB}")


def main():
    token, flow_id, api_key, const_flow_id, const_name = seed()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")

    # 3 次开放调用 → 调试台「调用历史」行
    for city in ("east", "west", "south"):
        st, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": city}, key=api_key)
        check(f"开放调用 city={city}", st == 200, f"status={st}")
    st, _ = api(f"/api/flows/{const_flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("常量流程试运行（API 预热）", st == 200, f"status={st}")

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

            # ===== 1) 试运行输出悬浮预览：吸顶 + 列宽拖拽 + 滚动 =====
            page.goto(BASE + f"/#/flows/{const_flow_id}")
            page.wait_for_timeout(2500)  # 画布加载 + 自动保存
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_timeout(3500)  # 运行完成 + 结果渲染
            # 悬浮「输出」节点 → HoverPreview
            out_node = page.locator(".react-flow__node", has_text="输出").first
            out_node.hover()
            page.wait_for_timeout(700)
            resizer = page.locator(".ds-col-resizer")
            check("悬浮预览表出现（4 列拖拽手柄）", resizer.count() == 4, f"resizers={resizer.count()}")
            check("预览表头显示前 5 行计数", "5 行" in page.locator("text=行 · 前").first.inner_text())

            # 吸顶机制：th position sticky + top 0 + 不透明背景
            sticky = page.evaluate(
                """() => {
                  const th = document.querySelector('.ds-col-resizer').closest('th')
                  const cs = getComputedStyle(th)
                  return { position: cs.position, top: cs.top, bg: cs.backgroundColor }
                }"""
            )
            check("表头 sticky 定位", sticky["position"] == "sticky" and sticky["top"] == "0px", str(sticky))
            check("表头背景不透明", sticky["bg"].startswith("rgb(") and "rgba" not in sticky["bg"], sticky["bg"])

            # 列宽拖拽：+90px → 宽度变化且落在 (60, 600)
            th0 = page.locator(".ds-col-resizer").first.locator("xpath=ancestor::th")
            w_before = th0.bounding_box()["width"]
            hb = page.locator(".ds-col-resizer").first.bounding_box()
            page.mouse.move(hb["x"] + 2, hb["y"] + hb["height"] / 2)
            page.mouse.down()
            mid = page.evaluate(
                "() => ({ cls: document.body.classList.contains('ds-col-resizing'), sel: window.getSelection().toString() })"
            )
            check("拖动中 body 挂 ds-col-resizing", mid["cls"])
            check("拖动中无文本选中", mid["sel"] == "", repr(mid["sel"][:40]))
            page.mouse.move(hb["x"] + 2 + 90, hb["y"] + hb["height"] / 2, steps=6)
            page.mouse.up()
            page.wait_for_timeout(250)
            w_after = th0.bounding_box()["width"]
            check("列宽拖拽生效（约 +90px）", abs((w_after - w_before) - 90) <= 6, f"{w_before:.0f}→{w_after:.0f}")
            check("列宽在 60–600px 夹取内", 60 < w_after < 600, f"w={w_after:.0f}")
            body_cls = page.evaluate("() => document.body.classList.contains('ds-col-resizing')")
            check("松手后移除拖拽态", not body_cls)

            # 纵向滚动 → 表头保持可见
            sc = page.evaluate(
                """() => {
                  const c = document.querySelector('.ds-col-resizer').closest('div.overflow-auto')
                  const before = { scrollTop: c.scrollTop, scrollHeight: c.scrollHeight, clientHeight: c.clientHeight }
                  c.scrollTop = c.scrollHeight
                  const th = c.querySelector('thead th').getBoundingClientRect()
                  const cb = c.getBoundingClientRect()
                  const td = c.querySelector('tbody td').getBoundingClientRect()
                  return { before, scrollTop: c.scrollTop, thTop: th.top, cTop: cb.top, tdTop: td.top, scrollWidth: c.scrollWidth, clientWidth: c.clientWidth }
                }"""
            )
            check("预览表可纵向滚动", sc["before"]["scrollHeight"] > sc["before"]["clientHeight"] and sc["scrollTop"] > 0, f"{sc['before']['clientHeight']}/{sc['before']['scrollHeight']}")
            check("滚动后表头吸顶可见", abs(sc["thTop"] - sc["cTop"]) <= 2 and sc["tdTop"] < sc["cTop"] - 4, f"thTop={sc['thTop']:.1f} cTop={sc['cTop']:.1f} tdTop={sc['tdTop']:.1f}")
            check("列宽总宽超出容器可横向滚动", sc["scrollWidth"] > sc["clientWidth"], f"{sc['clientWidth']}/{sc['scrollWidth']}")

            # 拖宽后单元格值格式：null→「—」、千分位
            page.evaluate("() => { const c = document.querySelector('.ds-col-resizer').closest('div.overflow-auto'); c.scrollTop = 0 }")
            preview_text = page.locator(".ds-col-resizer").first.locator("xpath=ancestor::div[contains(@class,'overflow-auto')]").inner_text()
            check("悬浮预览：null 显示 —", "—" in preview_text)
            check("悬浮预览：千分位", "1,234,567" in preview_text, preview_text[:80].replace("\n", " "))
            page.screenshot(path=os.path.join(SHOTS, "hover-preview.png"))

            # 移开鼠标 → 预览关闭（节点悬浮联动未破坏）
            page.mouse.move(20, 20)
            page.wait_for_timeout(500)
            check("移开鼠标预览关闭", page.locator(".ds-col-resizer").count() == 0)

            # ===== 2) 节点定位联动回归（Ctrl+F 搜索） =====
            page.keyboard.press("Control+f")
            page.wait_for_timeout(500)
            search = page.get_by_placeholder("搜索节点名称 / 类型 / 数据源…")
            check("节点搜索浮层打开", search.count() == 1)
            search.fill("输出")
            page.wait_for_timeout(400)
            matches = page.locator("button[data-active=true]")
            check("搜索匹配「输出」节点", matches.count() == 1, f"matches={matches.count()}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            check("Esc 关闭搜索浮层", search.count() == 0)

            # ===== 3) 运行详情抽屉回归：响应预览表（ResultTable） =====
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1200)
            recent = page.locator("[data-testid='recent-runs']")
            rows = recent.locator("tbody tr")
            n = rows.count()
            check("最近运行列表有行", n >= 2, f"rows={n}")
            const_rows = [i for i in range(n) if const_name in rows.nth(i).inner_text()]
            check("找到常量流程运行行", len(const_rows) >= 1, f"idx={const_rows}")
            rows.nth(const_rows[0]).click()
            drawer = page.locator("[data-testid='run-detail-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("响应预览", exact=False).wait_for(state="visible", timeout=8000)
            dtext = drawer.inner_text()
            check("抽屉响应预览表渲染", "响应预览" in dtext and "amount" in dtext and "city" in dtext)
            check("预览表：千分位 1,234,567", "1,234,567" in dtext)
            check("预览表：null→—", "—" in dtext)
            drawer_resizers = drawer.locator(".ds-col-resizer").count()
            check("抽屉预览表可拖拽（4 列）", drawer_resizers == 4, f"resizers={drawer_resizers}")
            dstick = page.evaluate(
                """() => {
                  const th = document.querySelector('[data-testid="run-detail-drawer"] .ds-col-resizer').closest('th')
                  return getComputedStyle(th).position
                }"""
            )
            check("抽屉预览表头 sticky", dstick == "sticky", dstick)
            page.screenshot(path=os.path.join(SHOTS, "run-detail-drawer.png"))
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(400)
            check("Esc 关闭抽屉", drawer.count() == 0)

            # ===== 4) 调试台回归：调用历史表（自定义徽标渲染 + 吸顶 + 拖拽） =====
            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(1500)
            page.get_by_text("调试", exact=True).first.click()
            page.wait_for_selector("text=在线调试台", timeout=10000)
            page.wait_for_selector("text=调用历史", timeout=10000)
            page.wait_for_timeout(1200)
            dd = page.locator("text=在线调试台").first.locator("xpath=ancestor::div[contains(@class,'fixed')]")
            hist = dd.locator("xpath=ancestor::div[contains(@class,'fixed')]") if dd.count() == 0 else dd
            hist_text = page.locator("text=调用历史").first.locator("xpath=ancestor::div[contains(@class,'card')]").inner_text()
            check("调用历史表有行（3 次开放调用）", hist_text.count("成功") >= 3, f"成功x{hist_text.count('成功')}")
            check("调用历史表头列齐（时间/状态/版本/耗时/行数/参数）", all(h in hist_text for h in ["时间", "状态", "版本", "耗时", "行数", "参数"]))
            dd_resizers = page.locator("text=调用历史").first.locator("xpath=ancestor::div[contains(@class,'card')]").locator(".ds-col-resizer").count()
            check("调用历史表可拖拽（6 列）", dd_resizers == 6, f"resizers={dd_resizers}")
            ddsticky = page.evaluate(
                """() => {
                  const card = [...document.querySelectorAll('div')].find((d) => d.className && String(d.className).includes('card') && d.innerText && d.innerText.includes('调用历史'))
                  const th = card.querySelector('thead th')
                  const cs = getComputedStyle(th)
                  return { position: cs.position, top: cs.top }
                }"""
            )
            check("调用历史表头 sticky", ddsticky["position"] == "sticky" and ddsticky["top"] == "0px", str(ddsticky))
            page.screenshot(path=os.path.join(SHOTS, "debug-drawer.png"))

            # 关闭调试台（遮罩点击）
            page.mouse.click(30, 500)
            page.wait_for_timeout(500)

            check("全程 0 JS error", not js_errors and not page_errors, f"console={len(js_errors)} page={len(page_errors)}")
            if js_errors:
                print("  JS errors:", js_errors[:5])
    finally:
        cleanup(token, flow_id, const_flow_id)

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
