#!/usr/bin/env python3
"""Run21-A E2E 冒烟：结果表格列排序（ResultTable 共享组件，试运行/运行详情/调试台三处受益）。

覆盖（验收标准）：
1) 画布搭 查询→输出，试运行出结果表（节点悬浮预览）：
   表头 4 列均为可排序按钮（aria-label=按<列>排序）；
2) 点数值列 amount 表头：升序 → 首行变为最小值（5）；再点 → 降序 → 首行变为最大值（9,999）；
   再点 → 取消 → 首行还原原序；排序指示 aria-label（排序指示：按amount升序/降序）可断言；
3) 点字符串列 city：中文 locale 排序（北京<成都<广州<上海<深圳，pinyin）；
   note 列含 null：升序时空值（—）恒排最后；
4) 回归：运行详情抽屉响应预览表 / 调试台调用历史表 同样获得排序（点表头生效）；
5) 全程 0 JS error；结束清理（删流程/数据源/Key/运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_a_result_sort.py [base_url] [api_url] [meta_db]
前置: 本分支后端(8021) + 前端(5183) 已启动（独立库 /tmp/datasail_run21a.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5183"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8022"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run21a.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run21-a-result-sort")

# 数据：5 行混合值（中文城市 / 数值 / 一个 null），原序按插入序（id 1..5）
# zh-CN pinyin: 北京<成都<广州<上海<深圳；note: 丁<甲<戊<乙，null 恒最后
ROWS = [
    {"id": 1, "city": "深圳", "amount": 40, "note": "丁"},
    {"id": 2, "city": "上海", "amount": 90, "note": "乙"},
    {"id": 3, "city": "北京", "amount": 5, "note": "甲"},
    {"id": 4, "city": "广州", "amount": 12, "note": None},
    {"id": 5, "city": "成都", "amount": 9999, "note": "戊"},
]
# 每行 tbody tr 的归一化文本（列序 id/city/amount/note；9999→千分位 9,999；null→—）
ROW_TXT = {1: "1深圳40丁", 2: "2上海90乙", 3: "3北京5甲", 4: "4广州12—", 5: "5成都9,999戊"}
ORIG_ORDER = [1, 2, 3, 4, 5]
AMOUNT_ASC = [3, 4, 1, 2, 5]
AMOUNT_DESC = [5, 2, 1, 4, 3]
CITY_ASC = [3, 5, 4, 2, 1]
CITY_DESC = [1, 2, 4, 5, 3]
NOTE_ASC = [1, 3, 5, 2, 4]  # 丁<甲<戊<乙，null(4) 最后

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
    """数据源 + 查询→输出 流程（发布 + API Key 供调试台历史）。返回 (token, flow_id, api_key, flow_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"A排冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("A排冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "A排冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("A排冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 数据源：5 行混合值
    db_path = os.path.join("/tmp", f"datasail_run21a_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE city_stats (id INTEGER, city TEXT, amount REAL, note TEXT)")
    for r in ROWS:
        conn.execute(
            "INSERT INTO city_stats VALUES (?, ?, ?, ?)",
            (r["id"], r["city"], r["amount"], r["note"]),
        )
    conn.commit()
    conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "A排冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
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
    _, k = api("/api/apikeys", "POST", {"name": "A排冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    return token, flow_id, k["key"], flow_name


def cleanup(token: str, flow_id: int):
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("A排冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "A排冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, flows = api("/api/flows?archived=true", token=token)
    for f in flows:
        if f["name"].startswith("A排冒烟-"):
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


def rows_text(table_scope) -> list[str]:
    """表格内每行归一化文本（去换行与 TAB 分隔）。"""
    out = []
    for tr in table_scope.locator("tbody tr").all():
        out.append(tr.inner_text().replace("\n", "").replace("\t", "").strip())
    return out


def main():
    token, flow_id, api_key, flow_name = seed()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")
    # 3 次开放调用 → 调试台「调用历史」行（source=open）
    for _ in range(3):
        st, _ = api(f"/api/open/{flow_id}/v1", "POST", {}, key=api_key)
        check(f"开放调用 {flow_id}/v1", st == 200, f"status={st}")
    st, _ = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("试运行（API 预热，生成运行记录）", st == 200, f"status={st}")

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

            # ===== 1) 画布 试运行 → 输出节点悬浮预览表（ResultTable） =====
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_timeout(2500)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_timeout(3500)
            out_node = page.locator(".react-flow__node", has_text="输出").first
            out_node.hover()
            # 预览表出现（表头 4 个排序按钮 = 4 列）
            sort_btn = lambda: page.locator("table.tbl thead button[aria-label^='按']")
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl thead button[aria-label^=\"按\"]').length >= 4",
                timeout=8000,
            )
            page.wait_for_timeout(500)
            check("悬浮预览表头 4 列可排序按钮", sort_btn().count() == 4, f"buttons={sort_btn().count()}")
            check("预览显示全部 5 行", "5 行 · 前 5 行" in page.locator("text=行 · 前").first.inner_text())
            preview = page.locator("table.tbl").first
            ind = lambda label: page.locator(f'table.tbl thead span[aria-label="排序指示：{label}"]')

            def expect_order(name: str, ids: list[int]):
                got = rows_text(preview)
                want = [ROW_TXT[i] for i in ids]
                check(name, got == want, " | ".join(got))

            expect_order("原序（未排序，插入序）", ORIG_ORDER)

            # 数值列 amount：升序 → 首行最小（5）；再点降序 → 首行最大（9,999）；再点取消 → 还原
            sort_btn().filter(has_text="amount").first.click()
            page.wait_for_timeout(300)
            check("amount 升序指示 ▲", ind("按amount升序").count() == 1)
            expect_order("amount 升序（首行=最小值 5）", AMOUNT_ASC)
            sort_btn().filter(has_text="amount").first.click()
            page.wait_for_timeout(300)
            check("amount 降序指示 ▼", ind("按amount降序").count() == 1)
            expect_order("amount 降序（首行=最大值 9,999）", AMOUNT_DESC)
            sort_btn().filter(has_text="amount").first.click()
            page.wait_for_timeout(300)
            check("再点取消（无排序指示）", ind("按amount升序").count() == 0 and ind("按amount降序").count() == 0)
            expect_order("取消后还原原序", ORIG_ORDER)

            # 字符串列 city：中文 locale 排序（北京<成都<广州<上海<深圳）
            sort_btn().filter(has_text="city").first.click()
            page.wait_for_timeout(300)
            check("city 升序指示 ▲", ind("按city升序").count() == 1)
            expect_order("city 中文 locale 升序（北京…深圳）", CITY_ASC)
            sort_btn().filter(has_text="city").first.click()
            page.wait_for_timeout(300)
            expect_order("city 降序（深圳…北京）", CITY_DESC)

            # note 列含 null：升序时空值（—）恒排最后
            sort_btn().filter(has_text="note").first.click()
            page.wait_for_timeout(300)
            got = rows_text(preview)
            check("note 升序（丁<甲<戊<乙）", got == [ROW_TXT[i] for i in NOTE_ASC], " | ".join(got))
            check("空值（null）恒排最后", got[-1] == ROW_TXT[4], f"last={got[-1]}")
            page.screenshot(path=os.path.join(SHOTS, "preview-sort.png"))

            # 移开鼠标 → 预览关闭
            page.mouse.move(20, 20)
            page.wait_for_timeout(500)
            check("移开鼠标预览关闭", page.locator(".ds-col-resizer").count() == 0)

            # ===== 2) 运行详情抽屉回归：响应预览表同样获得排序 =====
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1200)
            recent = page.locator("[data-testid='recent-runs']")
            rows = recent.locator("tbody tr")
            n = rows.count()
            idx = [i for i in range(n) if flow_name in rows.nth(i).inner_text()]
            check("最近运行列表找到本流程运行行", len(idx) >= 1, f"idx={idx}")
            rows.nth(idx[0]).click()
            drawer = page.locator("[data-testid='run-detail-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("响应预览", exact=False).wait_for(state="visible", timeout=8000)
            dbtn = drawer.locator("table.tbl thead button[aria-label^='按']")
            check("抽屉响应预览表头可排序按钮（4 列）", dbtn.count() == 4, f"buttons={dbtn.count()}")
            dbtn.filter(has_text="amount").first.click()
            page.wait_for_timeout(300)
            dgot = rows_text(drawer.locator("table.tbl").first)
            check("抽屉点 amount 升序首行=最小值", dgot[0] == ROW_TXT[3], f"first={dgot[0]}")
            check("抽屉排序指示可见", drawer.locator('span[aria-label="排序指示：按amount升序"]').count() == 1)
            page.screenshot(path=os.path.join(SHOTS, "drawer-sort.png"))
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(400)

            # ===== 3) 调试台调用历史回归：耗时列排序 =====
            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(1500)
            page.get_by_text("调试", exact=True).first.click()
            page.wait_for_selector("text=在线调试台", timeout=10000)
            page.wait_for_selector("text=调用历史", timeout=10000)
            page.wait_for_timeout(1500)
            hist = page.locator("text=调用历史").first.locator("xpath=ancestor::div[contains(@class,'card')]")
            hbtn = hist.locator("table.tbl thead button[aria-label^='按']")
            check("调试台调用历史表头可排序按钮（6 列）", hbtn.count() == 6, f"buttons={hbtn.count()}")
            hbtn.filter(has_text="耗时").first.click()
            page.wait_for_timeout(300)
            hbtn.filter(has_text="耗时").first.click()
            page.wait_for_timeout(300)
            check("调试台耗时降序指示 ▼", hist.locator('span[aria-label="排序指示：按耗时降序"]').count() == 1)
            durs: list[int] = []
            for tr in hist.locator("tbody tr").all():
                cells = tr.locator("td").all()
                if len(cells) >= 5:
                    t = cells[4].inner_text().replace(" ms", "").strip()
                    if t.isdigit():
                        durs.append(int(t))
            check("耗时列降序（非递增）", durs == sorted(durs, reverse=True), f"durs={durs}")
            page.screenshot(path=os.path.join(SHOTS, "debug-history-sort.png"))

            # 关闭调试台
            page.mouse.click(30, 500)
            page.wait_for_timeout(500)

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
