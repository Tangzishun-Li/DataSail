#!/usr/bin/env python3
"""Run24-A E2E 冒烟：结果表格行内搜索过滤（ResultTable 共享组件——试运行/运行详情/调试台三处）。

验收覆盖（≥20 断言，0 JS error）：
1) 运行详情抽屉响应预览表 = 大结果集（150 行，直写隔离库 output_preview 模拟 SQL 截断上限外场景）：
   工具条出现（result-toolbar / result-search / result-stats「共 150 行 · 匹配 150 行」）；
2) 搜索「深圳」→ 38 行命中、统计联动「匹配 38 行」、命中单元格 <mark> 高亮（38 个，文本=深圳）、
   行数≠全量（150 行中定位）；输入 ≥1 字符即过滤（单字符「上」→ 上海 37 行）；
3) 大小写不敏感：apple / APPLE 均 37 行（cat 列英文值）；
4) 数值子串匹配原始值：搜索「99」→ 命中 amount/note/id 含 99 的行（与 Python 期望一致）；
5) 与列排序叠加（先过滤后排序）：搜索「深圳」后点 amount 升序 → 首行 = 深圳行中 amount 最小者
   （非全局最小，证明过滤先行）；再点降序 → 首行 = 最大者；清除搜索后排序保持（150 行仍按 amount 降序）；
6) 无命中：「zzz」→ 「无匹配行」+ 一键清除按钮 → 点击恢复 150 行、输入框清空；工具条 × 清除按钮同样生效；
7) Esc 清空搜索（调试台调用历史表：输入 v1 过滤 → Esc → 恢复）；
8) 试运行节点悬浮预览表（5 行）回归：工具条存在、搜索过滤生效（深圳 2/5）、Esc 恢复；
9) Run23-C 回归：右键单元格弹菜单 + 复制单元格值到剪贴板；
10) 全程 0 JS error；结束清理（删流程/数据源/Key/运行记录，无孤儿 flow_runs）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24a_result_search.py [base_url] [api_url] [meta_db]
前置: 后端(8050, DATASAIL_DATABASE_URL=sqlite:////tmp/datasail_run24a.db) + 前端(vite 5300, VITE_PROXY_TARGET=http://127.0.0.1:8050) 已启动。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5300"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8050"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run24a.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run24-a-result-search")

# ---- 大结果集 150 行：确定性数据（amount 互异，(i*37)%9000+1，37 与 9000 互质）----
ROWS: list[dict] = []
for i in range(1, 151):
    ROWS.append(
        {
            "id": i,
            "city": ["深圳", "上海", "北京", "广州"][i % 4],
            "amount": (i * 37) % 9000 + 1,
            "note": f"备注{i}" if i % 10 != 0 else None,  # 每 10 行一个空值
            "cat": ["APPLE", "banana", "Cherry", "DATE"][i % 4],  # 英文大小写测试
        }
    )


def js_str(v) -> str:
    """镜像前端 cellSearchText：null→''、数值整数化（JS String(99.0)='99'）、其余 String()。"""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, dict):
        return json.dumps(v)
    return str(v)


def expect_count(term: str) -> int:
    """前端过滤语义：任意可见列值子串匹配（大小写不敏感）。"""
    t = term.lower()
    return sum(1 for r in ROWS if any(t in js_str(r[k]).lower() for k in ("id", "city", "amount", "note", "cat")))


C_SZ = expect_count("深圳")  # 38
C_SH = expect_count("上")  # 上海 38
C_APPLE = expect_count("apple")  # 37
C_99 = expect_count("99")
_SZ_ROWS = [r for r in ROWS if r["city"] == "深圳"]
SZ_MIN_ID = min(_SZ_ROWS, key=lambda r: r["amount"])["id"]  # 深圳行中 amount 最小者 id
SZ_MAX_ID = max(_SZ_ROWS, key=lambda r: r["amount"])["id"]  # 深圳行中 amount 最大者 id
GLOBAL_MAX_ID = max(ROWS, key=lambda r: r["amount"])["id"]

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
    """数据源(150 行) + 查询→输出 流程（发布 + API Key + 3 次开放调用 + 1 次试运行）。
    返回 (token, flow_id, run_id, api_key, flow_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"A搜冒烟-{stamp}"
    # 清理旧残留（重跑安全）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("A搜冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "A搜冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("A搜冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 数据源：150 行
    db_path = os.path.join("/tmp", f"datasail_run24a_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE city_stats (id INTEGER, city TEXT, amount REAL, note TEXT, cat TEXT)")
    for r in ROWS:
        conn.execute("INSERT INTO city_stats VALUES (?, ?, ?, ?, ?)", (r["id"], r["city"], r["amount"], r["note"], r["cat"]))
    conn.commit()
    conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "A搜冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查城市", "config": {"datasource_id": ds_id, "sql": "SELECT id, city, amount, note, cat FROM city_stats ORDER BY id", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    _, k = api("/api/apikeys", "POST", {"name": "A搜冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    # 3 次开放调用 → 调试台「调用历史」（source=open）
    for _ in range(3):
        st, _ = api(f"/api/open/{flow_id}/v1", "POST", {}, key=k["key"])
        check("开放调用（生成调用历史）", st == 200, f"status={st}")
    # 1 次试运行 → 生成运行记录（后端快照只存前 10 行，下面直写隔离库扩成 150 行）
    st, dr = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("试运行（生成运行记录）", st == 200, f"status={st}")
    run_id = dr.get("run_id") if isinstance(dr, dict) else None
    if not run_id:
        _, runs = api(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
        run_id = runs["items"][0]["id"]
    return token, flow_id, run_id, k["key"], flow_name


def inflate_preview(run_id: int) -> bool:
    """直写隔离库：把该运行的 output_preview 扩成 150 行（模拟大结果集快照），返回是否成功。"""
    try:
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute(
                "UPDATE flow_runs SET output_preview = ? WHERE id = ?",
                (json.dumps({"records": ROWS, "total": len(ROWS)}), run_id),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as e:
        print("  FAIL inflate_preview:", e)
        return False
    return True


def cleanup(token: str, flow_id: int):
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("A搜冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "A搜冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    # 流程删除：活动列表 + 回收站列表都扫（DELETE 是软删，?archived=true 只返回已归档）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("A搜冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, flows = api("/api/flows?archived=true", token=token)
    for f in flows:
        if f["name"].startswith("A搜冒烟-"):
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
    token, flow_id, run_id, api_key, flow_name = seed()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")
    check("大结果集快照注入（150 行 output_preview）", inflate_preview(run_id), f"run_id={run_id}")
    # 注入后经 API 回读验证（防止直写 SQL 与接口序列化不一致）
    st, detail = api(f"/api/runs/{run_id}", token=token)
    recs = detail.get("output_preview", {}).get("records") if isinstance(detail, dict) else None
    check("API 回读快照 = 150 行", st == 200 and len(recs or []) == 150, f"st={st} recs={len(recs or [])}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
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

            # ResultTable 定位：筛选带排序按钮的 table（悬浮预览卡 / 抽屉 / 调试台），
            # 排除 FlowEditorPage 试运行输出面板的朴素 <table className="tbl">（无排序按钮）。
            rt = lambda scope=None: (scope if scope is not None else page).locator("table.tbl").filter(
                has=page.locator("thead button[aria-label^='按']")
            )

            # ================= 1) 运行详情抽屉：大结果集（150 行）搜索过滤 =================
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1500)
            recent = page.locator("[data-testid='recent-runs']")
            rrows = recent.locator("tbody tr")
            idx = [i for i in range(rrows.count()) if flow_name in rrows.nth(i).inner_text()]
            check("最近运行列表找到本流程运行行", len(idx) >= 1, f"idx={idx}")
            rrows.nth(idx[0]).click()
            drawer = page.locator("[data-testid='run-detail-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("响应预览", exact=False).wait_for(state="visible", timeout=8000)
            page.wait_for_timeout(800)

            dtable = rt(drawer).first
            toolbar = drawer.locator("[data-testid='result-toolbar']")
            search = drawer.locator("[data-testid='result-search']")
            stats = drawer.locator("[data-testid='result-stats']")
            check("抽屉：工具条出现（搜索框 + 统计）", toolbar.count() == 1 and search.count() == 1)
            check("抽屉：大结果集 150 行渲染", dtable.locator("tbody tr").count() == 150,
                  f"rows={dtable.locator('tbody tr').count()}")
            check("抽屉：初始统计 共 150 行 · 匹配 150 行", stats.inner_text() == f"共 150 行 · 匹配 {len(ROWS)} 行",
                  stats.inner_text())

            def rows_count() -> int:
                return dtable.locator("tbody tr").count()

            def first_id() -> str:
                return dtable.locator("tbody tr").first.locator("td").first.inner_text().strip()

            # ---- 搜索「深圳」：命中 + 统计联动 + 高亮 ----
            search.fill("深圳")
            page.wait_for_timeout(400)
            check("搜索「深圳」过滤到 38 行", rows_count() == C_SZ, f"rows={rows_count()} expect={C_SZ}")
            check("统计联动「匹配 38 行」", stats.inner_text() == f"共 150 行 · 匹配 {C_SZ} 行", stats.inner_text())
            marks = dtable.locator("mark")
            check("命中行高亮 <mark> = 38 个且文本=深圳", marks.count() == C_SZ
                  and all(m.inner_text() == "深圳" for m in marks.all()), f"marks={marks.count()}")
            sz_ids = [r["id"] for r in ROWS if r["city"] == "深圳"]
            got_ids = [int(dtable.locator("tbody tr").nth(i).locator("td").first.inner_text().strip())
                       for i in range(rows_count())]
            check("过滤后行集合 = 深圳行集合（原始顺序保持）", got_ids == sorted(sz_ids), f"got={got_ids[:6]}…")

            # ---- 与列排序叠加：先过滤后排序 ----
            amount_btn = drawer.locator("table.tbl thead button[aria-label^='按']").filter(has_text="amount").first
            amount_btn.click()
            page.wait_for_timeout(400)
            check("过滤+amount 升序：首行 = 深圳行中 amount 最小者", first_id() == str(SZ_MIN_ID), f"first={first_id()}")
            amount_btn.click()
            page.wait_for_timeout(400)
            check("过滤+amount 降序：首行 = 深圳行中 amount 最大者", first_id() == str(SZ_MAX_ID), f"first={first_id()}")
            check("排序叠加后行数仍为 38（过滤优先）", rows_count() == C_SZ, f"rows={rows_count()}")
            page.screenshot(path=os.path.join(SHOTS, "drawer-filter-sort.png"))

            # ---- 数值子串匹配原始值（金额/备注/id 含 99）----
            search.fill("99")
            page.wait_for_timeout(400)
            check(f"搜索「99」命中 {C_99} 行（原始值子串匹配）", rows_count() == C_99,
                  f"rows={rows_count()} expect={C_99}")

            # ---- 大小写不敏感：apple / APPLE ----
            search.fill("apple")
            page.wait_for_timeout(400)
            check("搜索 apple（小写）命中 37 行", rows_count() == C_APPLE, f"rows={rows_count()} expect={C_APPLE}")
            search.fill("APPLE")
            page.wait_for_timeout(400)
            check("搜索 APPLE（大写）同样命中 37 行（大小写不敏感）", rows_count() == C_APPLE,
                  f"rows={rows_count()} expect={C_APPLE}")

            # ---- 单字符即过滤（≥1 字符）----
            search.fill("上")
            page.wait_for_timeout(400)
            check("单字符「上」即过滤（上海 37 行）", rows_count() == C_SH, f"rows={rows_count()} expect={C_SH}")

            # ---- 无命中：无匹配行 + 一键清除 ----
            search.fill("zzz不存在")
            page.wait_for_timeout(400)
            empty_row = dtable.locator("tbody tr")
            check("无命中显示「无匹配行」", empty_row.count() == 1 and "无匹配行" in empty_row.first.inner_text(),
                  empty_row.first.inner_text().replace("\n", " "))
            clear_btn = drawer.locator("[data-testid='result-empty-clear']")
            check("无命中提供一键清除按钮", clear_btn.count() == 1)
            clear_btn.click()
            page.wait_for_timeout(400)
            check("清除后恢复 150 行", rows_count() == 150, f"rows={rows_count()}")
            check("清除后输入框为空", search.input_value() == "", search.input_value())
            # 排序状态保持（amount 降序仍在）→ 首行 = 全局 amount 最大
            check("清除后排序保持（amount 降序首行=全局最大）", first_id() == str(GLOBAL_MAX_ID), f"first={first_id()}")

            # ---- 工具条 × 清除按钮 ----
            search.fill("深圳")
            page.wait_for_timeout(400)
            xbtn = drawer.locator("[data-testid='result-search-clear']")
            check("有输入时工具条 × 清除按钮出现", xbtn.count() == 1)
            xbtn.click()
            page.wait_for_timeout(400)
            check("× 清除后恢复 150 行", rows_count() == 150, f"rows={rows_count()}")
            page.screenshot(path=os.path.join(SHOTS, "drawer-clear.png"))

            # ---- Run23-C 回归：右键复制单元格仍生效 ----
            dtable.locator("tbody tr").first.locator("td").nth(2).click(button="right")  # amount 列
            page.locator("[data-testid='ds-result-ctx-menu']").wait_for(state="visible", timeout=5000)
            page.locator("[data-testid='menu-copy-cell']").click()
            page.wait_for_timeout(300)
            got = page.evaluate("navigator.clipboard.readText()")
            check("右键复制单元格回归（剪贴板=金额原始值）", got == js_str(ROWS[GLOBAL_MAX_ID - 1]["amount"]), f"clip={got!r}")
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(400)

            # ================= 2) 调试台调用历史：工具条 + Esc 清空 =================
            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(1500)
            page.get_by_text("调试", exact=True).first.click()
            page.wait_for_selector("text=在线调试台", timeout=10000)
            page.wait_for_selector("text=调用历史", timeout=10000)
            page.wait_for_timeout(1500)
            hist = page.locator("text=调用历史").first.locator("xpath=ancestor::div[contains(@class,'card')]")
            hsearch = hist.locator("[data-testid='result-search']")
            hstats = hist.locator("[data-testid='result-stats']")
            check("调试台：调用历史工具条出现", hist.locator("[data-testid='result-toolbar']").count() == 1)
            check("调试台：3 条调用历史", hist.locator("tbody tr").count() == 3,
                  f"rows={hist.locator('tbody tr').count()}")
            hsearch.fill("v1")
            page.wait_for_timeout(400)
            check("调试台：搜索 v1 过滤（版本列命中 3 条）", hist.locator("tbody tr").count() == 3,
                  f"rows={hist.locator('tbody tr').count()}")
            check("调试台：统计联动 共 3 行 · 匹配 3 行", hstats.inner_text() == "共 3 行 · 匹配 3 行", hstats.inner_text())
            hsearch.fill("v9")
            page.wait_for_timeout(400)
            check("调试台：无命中显示无匹配行", hist.locator("tbody tr").count() == 1
                  and "无匹配行" in hist.locator("tbody tr").first.inner_text())
            hsearch.fill("v1")
            page.wait_for_timeout(400)
            hsearch.press("Escape")
            page.wait_for_timeout(400)
            check("调试台：Esc 清空搜索（输入框空）", hsearch.input_value() == "", hsearch.input_value())
            check("调试台：Esc 后恢复 3 行", hist.locator("tbody tr").count() == 3,
                  f"rows={hist.locator('tbody tr').count()}")
            page.screenshot(path=os.path.join(SHOTS, "debug-history-search.png"))
            page.mouse.click(30, 500)  # 关闭调试台
            page.wait_for_timeout(500)

            # ================= 3) 试运行节点悬浮预览（5 行）回归 =================
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_timeout(2500)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_timeout(3500)
            out_node = page.locator(".react-flow__node", has_text="输出").first
            out_node.hover()
            page.wait_for_selector("table.tbl", timeout=8000)
            page.wait_for_timeout(500)
            preview = rt().first
            check("悬浮预览：工具条出现", page.locator("[data-testid='result-toolbar']").count() >= 1)
            check("悬浮预览：5 行数据", preview.locator("tbody tr").count() == 5,
                  f"rows={preview.locator('tbody tr').count()}")
            # 引擎节点输出保留尾部窗口——不假设展示哪 5 行，动态取当前行集合做期望
            pre_rows = [r.inner_text() for r in preview.locator("tbody tr").all()]
            sz_in_preview = sum(1 for t in pre_rows if "深圳" in t)
            psearch = page.locator("[data-testid='result-search']").first
            psearch.fill("深圳")
            page.wait_for_timeout(400)
            check(f"悬浮预览：搜索深圳过滤到 {sz_in_preview} 行（当前 5 行中命中）",
                  preview.locator("tbody tr").count() == sz_in_preview,
                  f"rows={preview.locator('tbody tr').count()} expect={sz_in_preview}")
            check(f"悬浮预览：统计 共 5 行 · 匹配 {sz_in_preview} 行",
                  page.locator("[data-testid='result-stats']").first.inner_text()
                  == f"共 5 行 · 匹配 {sz_in_preview} 行")
            psearch.press("Escape")
            page.wait_for_timeout(400)
            check("悬浮预览：Esc 清空恢复 5 行", preview.locator("tbody tr").count() == 5,
                  f"rows={preview.locator('tbody tr').count()}")
            page.screenshot(path=os.path.join(SHOTS, "hover-preview-search.png"))

            check("全程 0 JS error", not js_errors and not page_errors,
                  f"console={len(js_errors)} page={len(page_errors)}")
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
