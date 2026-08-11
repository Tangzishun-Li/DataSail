#!/usr/bin/env python3
"""Run25-C E2E 冒烟：结果表格列显隐（ResultTable 共享组件——运行详情响应预览 / 调试台调用历史）。

验收覆盖（≥30 断言，0 JS error）：
1) 运行详情抽屉响应预览表 = 大结果集（60 行 × 10 列，直写隔离库 output_preview + result_snapshot）：
   工具条出现「列设置」按钮（result-col-toggle）；初始渲染 10 列表头 + 每行 10 单元格；
2) 打开列设置面板：列出全部 10 列勾选项 + 「显示 10 / 10 列」计数；
   勾选取消 note / cat → 表头即 8 列、首行 8 单元格、隐藏列值（备注1/APPLE）不再出现在行文本、
   面板计数「显示 8 / 10 列」、localStorage(ds.resulttable.hidden.run-detail-preview) = ["note","cat"]；
3) 数据保留：搜索「仅注记」（仅存在于隐藏列 note 的值，行 id=12）→ 精确命中 1 行
   （搜索仍匹配隐藏列值）；统计联动「共 60 行 · 匹配 1 行」；
4) 排序不受影响：隐藏列后点 amount 升序 → 首行 id=1（amount 随 id 严格递增），降序 → id=60；
5) 表头右键菜单：右键 city 表头 → 菜单「隐藏「city」列」→ 点击后表头 7 列、计数「显示 7 / 10 列」；
6) 持久化：page.reload 后重开抽屉 → 仍是 7 列（localStorage 恢复），面板内 note/cat/city 三项未勾选；
7) 重置默认：面板「重置默认」→ 全部 10 列恢复、计数 10/10、localStorage key 移除（null）；
   Esc 关闭面板；
8) CSV 导出仍含隐藏列全量数据：GET /api/runs/{id}/export?format=csv →
   表头 10 列（含 note/cat/city）+ 60 数据行 + 含「仅注记12」值（后端快照导出，前端显隐不影响）；
9) 调试台调用历史（6 列）独立 storageKey：隐藏「参数」列 → 5 列、localStorage(debug-history)=["params_keys"]，
   且与 run-detail-preview key 互不串扰（已重置的 preview key 仍为 null）；重置恢复 6 列；
10) 全程 0 JS error；结束清理（删流程/数据源/Key/运行记录，无孤儿 flow_runs）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25c_col_toggle.py [base_url] [api_url] [meta_db]
前置: 后端(8050, DATASAIL_DATABASE_URL=sqlite:////tmp/datasail_run25c.db) + 前端(vite preview 5300, VITE_PROXY_TARGET=http://127.0.0.1:8050) 已启动。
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run25c.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run25-c-col-toggle")

# ---- 大结果集 60 行 × 10 列：确定性数据（amount=(i*37)%9000+1 与 id 严格同增，便于排序断言）----
COLS = ["id", "city", "amount", "note", "cat", "created_at", "source", "status", "tags", "score"]
ROWS: list[dict] = []
for i in range(1, 61):
    note = f"仅注记{i}" if i == 12 else (f"备注{i}" if i % 10 != 0 else None)  # i=12 行是隐藏列专属搜索靶
    ROWS.append(
        {
            "id": i,
            "city": ["深圳", "上海", "北京", "广州"][i % 4],
            "amount": (i * 37) % 9000 + 1,
            "note": note,
            "cat": ["APPLE", "banana", "Cherry", "DATE"][i % 4],
            "created_at": f"2026-08-{i % 28 + 1:02d}T10:{i % 60:02d}:00Z",
            "source": ["schedule", "webhook", "open"][i % 3],
            "status": "ok" if i % 3 else "failed",
            "tags": f"tag{i % 5}",
            "score": i * 0.5,
        }
    )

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
            raw = r.read()
            try:
                return r.status, json.loads(raw), dict(r.headers)
            except json.JSONDecodeError:
                return r.status, raw.decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}, dict(e.headers)


def seed() -> tuple:
    """数据源(60 行) + 查询→输出 流程（发布 + API Key + 3 次开放调用 + 1 次试运行）。
    返回 (token, flow_id, run_id, flow_name)。"""
    _, login, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"C列显隐冒烟-{stamp}"
    # 清理旧残留（重跑安全）
    _, flows, _ = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("C列显隐冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds, _ = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "C列显隐冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys, _ = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("C列显隐冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 数据源：60 行
    db_path = os.path.join("/tmp", f"datasail_run25c_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE wide_stats (id INTEGER, city TEXT, amount REAL, note TEXT, cat TEXT, "
        "created_at TEXT, source TEXT, status TEXT, tags TEXT, score REAL)"
    )
    for r in ROWS:
        conn.execute(
            "INSERT INTO wide_stats VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (r["id"], r["city"], r["amount"], r["note"], r["cat"], r["created_at"], r["source"], r["status"], r["tags"], r["score"]),
        )
    conn.commit()
    conn.close()
    _, ds_row, _ = api("/api/datasources", "POST", {"name": "C列显隐冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查宽表", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM wide_stats ORDER BY id", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f, _ = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    _, k, _ = api("/api/apikeys", "POST", {"name": "C列显隐冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    # 3 次开放调用 → 调试台「调用历史」（source=open）
    for _ in range(3):
        st, _, _ = api(f"/api/open/{flow_id}/v1", "POST", {}, key=k["key"])
        check("开放调用（生成调用历史）", st == 200, f"status={st}")
    # 1 次试运行 → 生成运行记录（快照直写扩成 60 行）
    st, dr, _ = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("试运行（生成运行记录）", st == 200, f"status={st}")
    run_id = dr.get("run_id") if isinstance(dr, dict) else None
    if not run_id:
        _, runs, _ = api(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
        run_id = runs["items"][0]["id"]
    return token, flow_id, run_id, flow_name


def inflate_snapshots(run_id: int) -> bool:
    """直写隔离库：output_preview（UI 渲染 {records,total}）+ result_snapshot（导出 {rows,columns}）
    各扩成 60 行 × 10 列（模拟大结果集快照），返回是否成功。"""
    try:
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute(
                "UPDATE flow_runs SET output_preview = ?, result_snapshot = ? WHERE id = ?",
                (
                    json.dumps({"records": ROWS, "total": len(ROWS)}),
                    json.dumps({"rows": ROWS, "columns": COLS, "row_count": len(ROWS), "complete": True}),
                    run_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as e:
        print("  FAIL inflate_snapshots:", e)
        return False
    return True


def _list_of(resp, what: str) -> list:
    """清理辅助：接口期望返回 list；异常响应（dict/None）时打印诊断并降级为空列表，避免清理中断。"""
    if isinstance(resp, list):
        return resp
    print(f"  WARN 清理 {what}: 期望 list 实际 {type(resp).__name__}: {str(resp)[:200]}")
    return []


def cleanup(token: str, flow_id: int):
    """清理：API 列表删除 + 直写 SQL 删运行记录。旧 token 可能因后端进程轮换失效 → 401 时重新登录兜底。"""
    # 探测旧 token 是否仍有效（诊断：打印状态与 token 指纹）
    st0, resp0, _ = api("/api/apikeys", token=token)
    if st0 != 200:
        print(f"  WARN 清理: 旧 token 已失效 (status={st0} resp={str(resp0)[:80]}) token={token[:24]}…，重新登录")
        _, login, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", token)
        st1, resp1, _ = api("/api/apikeys", token=token)
        print(f"  WARN 清理: 重新登录后 status={st1}")
        if st1 != 200:
            print(f"  WARN 清理: 重新登录后仍失败 resp={str(resp1)[:120]}")
    for k in _list_of(api("/api/apikeys", token=token)[1], "apikeys 列表"):
        if isinstance(k, dict) and k.get("name", "").startswith("C列显隐冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    for d in _list_of(api("/api/datasources", token=token)[1], "数据源列表"):
        if isinstance(d, dict) and d.get("name") == "C列显隐冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    for f in _list_of(api("/api/flows", token=token)[1], "流程列表"):
        if isinstance(f, dict) and f.get("name", "").startswith("C列显隐冒烟-"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    for f in _list_of(api("/api/flows?archived=true", token=token)[1], "回收站列表"):
        if isinstance(f, dict) and f.get("name", "").startswith("C列显隐冒烟-"):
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


def ls_get(page, key: str):
    return page.evaluate(f"localStorage.getItem({json.dumps(key)})")


def main():
    token, flow_id, run_id, flow_name = seed()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")
    check("快照注入（output_preview + result_snapshot 各 60 行）", inflate_snapshots(run_id), f"run_id={run_id}")
    st, detail, _ = api(f"/api/runs/{run_id}", token=token)
    recs = detail.get("output_preview", {}).get("records") if isinstance(detail, dict) else None
    check("API 回读快照 = 60 行", st == 200 and len(recs or []) == 60, f"st={st} recs={len(recs or [])}")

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

            # ResultTable 定位：筛选带排序按钮的 table（排除朴素 <table className="tbl">）
            rt = lambda scope=None: (scope if scope is not None else page).locator("table.tbl").filter(
                has=page.locator("thead button[aria-label^='按']")
            )

            # ================= 1) 运行详情抽屉：大结果集列显隐 =================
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
            toggle = drawer.locator("[data-testid='result-col-toggle']")
            check("抽屉：工具条出现（搜索框 + 统计 + 列设置按钮）",
                  drawer.locator("[data-testid='result-toolbar']").count() == 1 and toggle.count() == 1)
            check("抽屉：大结果集 60 行渲染", dtable.locator("tbody tr").count() == 60,
                  f"rows={dtable.locator('tbody tr').count()}")
            check("抽屉：初始 10 列表头", dtable.locator("thead th").count() == 10,
                  f"th={dtable.locator('thead th').count()}")
            check("抽屉：首行 10 单元格", dtable.locator("tbody tr").first.locator("td").count() == 10,
                  f"td={dtable.locator('tbody tr').first.locator('td').count()}")

            LS_PREVIEW = "ds.resulttable.hidden.run-detail-preview"

            # ---- 打开列设置面板：全部列 + 计数 ----
            toggle.click()
            panel = page.locator("[data-testid='result-col-settings']")
            panel.wait_for(state="visible", timeout=5000)
            count_el = panel.locator("[data-testid='result-col-count']")
            checks = panel.locator("[data-testid='result-col-check']")
            check("面板：列出全部 10 列勾选项", checks.count() == 10, f"checks={checks.count()}")
            check("面板：计数 显示 10 / 10 列", count_el.inner_text() == "显示 10 / 10 列", count_el.inner_text())
            check("面板：默认全部勾选", all(c.is_checked() for c in checks.all()))

            # ---- 取消勾选 note / cat → 即时刷新 ----
            panel.locator('label[data-col-key="note"]').click()
            page.wait_for_timeout(300)
            check("隐藏 note：表头 9 列", dtable.locator("thead th").count() == 9,
                  f"th={dtable.locator('thead th').count()}")
            check("隐藏 note：计数 9 / 10", count_el.inner_text() == "显示 9 / 10 列", count_el.inner_text())
            panel.locator('label[data-col-key="cat"]').click()
            page.wait_for_timeout(300)
            check("隐藏 note+cat：表头 8 列", dtable.locator("thead th").count() == 8,
                  f"th={dtable.locator('thead th').count()}")
            check("隐藏 note+cat：首行 8 单元格", dtable.locator("tbody tr").first.locator("td").count() == 8,
                  f"td={dtable.locator('tbody tr').first.locator('td').count()}")
            check("隐藏 note+cat：计数 8 / 10", count_el.inner_text() == "显示 8 / 10 列", count_el.inner_text())
            first_row_text = dtable.locator("tbody tr").first.inner_text()
            check("隐藏列值不参与渲染（备注1/APPLE 不在首行）", "备注1" not in first_row_text and "APPLE" not in first_row_text,
                  first_row_text.replace("\n", " "))
            head_texts = [t for t in dtable.locator("thead th").all_inner_texts()]
            check("表头无 note/cat", not any("note" in t or "cat" in t for t in head_texts), str(head_texts))
            check("localStorage = [note, cat]", json.loads(ls_get(page, LS_PREVIEW) or "[]") == ["note", "cat"],
                  str(ls_get(page, LS_PREVIEW)))
            check("列设置按钮显示隐藏计数角标 8/10",
                  toggle.inner_text().replace("\n", " ").count("8/10") == 1, toggle.inner_text().replace("\n", " "))
            page.screenshot(path=os.path.join(SHOTS, "drawer-hidden-2-cols.png"))

            # ---- 数据保留：搜索仅存在于隐藏列的值（note=仅注记12）----
            search = drawer.locator("[data-testid='result-search']")
            stats = drawer.locator("[data-testid='result-stats']")
            search.fill("仅注记")
            page.wait_for_timeout(400)
            check("搜索仅注记（隐藏列值）命中 1 行（隐藏列仍参与搜索）", dtable.locator("tbody tr").count() == 1,
                  f"rows={dtable.locator('tbody tr').count()}")
            check("命中行 id = 12（note=仅注记12）",
                  dtable.locator("tbody tr").first.locator("td").first.inner_text().strip() == "12")
            check("统计联动 共 60 行 · 匹配 1 行", stats.inner_text() == "共 60 行 · 匹配 1 行", stats.inner_text())
            search.fill("")
            page.wait_for_timeout(400)
            check("清空搜索恢复 60 行", dtable.locator("tbody tr").count() == 60,
                  f"rows={dtable.locator('tbody tr').count()}")

            # ---- 排序不受影响（amount 随 id 严格递增）----
            amount_btn = drawer.locator("table.tbl thead button[aria-label^='按']").filter(has_text="amount").first
            amount_btn.click()
            page.wait_for_timeout(400)
            first_id = lambda: dtable.locator("tbody tr").first.locator("td").first.inner_text().strip()
            check("隐藏列后 amount 升序：首行 id=1", first_id() == "1", f"first={first_id()}")
            amount_btn.click()
            page.wait_for_timeout(400)
            check("amount 降序：首行 id=60", first_id() == "60", f"first={first_id()}")
            amount_btn.click()  # 取消排序
            page.wait_for_timeout(300)
            page.screenshot(path=os.path.join(SHOTS, "drawer-hidden-sort.png"))

            # ---- 表头右键菜单：隐藏 city ----
            city_th = dtable.locator("thead th", has_text="city").first
            city_th.click(button="right")
            head_menu = page.locator("[data-testid='result-head-ctx-menu']")
            head_menu.wait_for(state="visible", timeout=5000)
            check("表头右键菜单出现 + 含隐藏项", head_menu.count() == 1
                  and "隐藏「city」列" in head_menu.inner_text(), head_menu.inner_text().replace("\n", " "))
            head_menu.locator("[data-testid='head-menu-hide']").click()
            page.wait_for_timeout(300)
            check("表头菜单隐藏 city：表头 7 列", dtable.locator("thead th").count() == 7,
                  f"th={dtable.locator('thead th').count()}")
            # 前面搜索/排序交互已按设计关闭面板；重新打开验证计数与勾选态
            toggle.click()
            panel = page.locator("[data-testid='result-col-settings']")
            panel.wait_for(state="visible", timeout=5000)
            check("隐藏 city：计数 7 / 10", panel.locator("[data-testid='result-col-count']").inner_text() == "显示 7 / 10 列")
            check("localStorage = [note, cat, city]", json.loads(ls_get(page, LS_PREVIEW) or "[]") == ["note", "cat", "city"],
                  str(ls_get(page, LS_PREVIEW)))

            # ---- 持久化：刷新页面后选择保持 ----
            page.reload()
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1500)
            recent = page.locator("[data-testid='recent-runs']")
            rrows = recent.locator("tbody tr")
            idx = [i for i in range(rrows.count()) if flow_name in rrows.nth(i).inner_text()]
            rrows.nth(idx[0]).click()
            drawer = page.locator("[data-testid='run-detail-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("响应预览", exact=False).wait_for(state="visible", timeout=8000)
            page.wait_for_timeout(800)
            dtable = rt(drawer).first
            toggle = drawer.locator("[data-testid='result-col-toggle']")
            check("刷新后选择保持：表头仍 7 列", dtable.locator("thead th").count() == 7,
                  f"th={dtable.locator('thead th').count()}")
            check("刷新后 localStorage 未变", json.loads(ls_get(page, LS_PREVIEW) or "[]") == ["note", "cat", "city"],
                  str(ls_get(page, LS_PREVIEW)))
            toggle.click()
            panel = page.locator("[data-testid='result-col-settings']")
            panel.wait_for(state="visible", timeout=5000)
            check("刷新后面板计数 7 / 10", panel.locator("[data-testid='result-col-count']").inner_text() == "显示 7 / 10 列")
            unchecked = [
                panel.locator(f'label[data-col-key="{k}"] input').is_checked()
                for k in ("note", "cat", "city")
            ]
            check("刷新后 note/cat/city 三项未勾选", unchecked == [False, False, False], str(unchecked))
            page.screenshot(path=os.path.join(SHOTS, "drawer-persisted.png"))

            # ---- 重置默认：全部恢复 + localStorage 移除 ----
            panel.locator("[data-testid='result-col-reset']").click()
            page.wait_for_timeout(300)
            check("重置默认：表头 10 列", dtable.locator("thead th").count() == 10,
                  f"th={dtable.locator('thead th').count()}")
            check("重置默认：计数 10 / 10", panel.locator("[data-testid='result-col-count']").inner_text() == "显示 10 / 10 列")
            check("重置默认：localStorage key 移除", ls_get(page, LS_PREVIEW) is None, str(ls_get(page, LS_PREVIEW)))
            check("重置默认：按钮角标消失", "8/10" not in toggle.inner_text() and "7/10" not in toggle.inner_text(),
                  toggle.inner_text().replace("\n", " "))
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("Esc 关闭列设置面板", panel.count() == 0 or not panel.is_visible())

            # ---- CSV 导出仍含隐藏列全量数据（后端快照导出）----
            st, body_csv, headers = api(f"/api/runs/{run_id}/export?format=csv", token=token)
            csv_text = body_csv if isinstance(body_csv, str) else body_csv.get("_raw", "")
            lines = csv_text.lstrip("\ufeff").splitlines()
            check("CSV 导出 200 + 61 行（表头 + 60 数据）", st == 200 and len(lines) == 61,
                  f"st={st} lines={len(lines)}")
            check("CSV 表头含全部 10 列（含隐藏列）", lines and lines[0].split(",") == COLS, lines[0] if lines else "")
            check("CSV 含隐藏列专属值（note 列数据全量导出）", any("仅注记12" in ln for ln in lines))
            check("CSV 含 cat 列值 APPLE", any("APPLE" in ln for ln in lines))
            st, body_json, _ = api(f"/api/runs/{run_id}/export?format=json", token=token)
            recs_out = body_json.get("records") if isinstance(body_json, dict) else None
            check("JSON 导出 records 60 行（隐藏列数据不受前端影响）", st == 200 and len(recs_out or []) == 60,
                  f"st={st} recs={len(recs_out or [])}")

            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(400)

            # ================= 2) 调试台调用历史：独立 storageKey + 无串扰 =================
            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(1500)
            page.get_by_text("调试", exact=True).first.click()
            page.wait_for_selector("text=在线调试台", timeout=10000)
            page.wait_for_selector("text=调用历史", timeout=10000)
            page.wait_for_timeout(1500)
            hist = page.locator("text=调用历史").first.locator("xpath=ancestor::div[contains(@class,'card')]")
            htable = rt(hist).first
            htoggle = hist.locator("[data-testid='result-col-toggle']")
            check("调试台：调用历史 3 行 × 6 列", htable.locator("tbody tr").count() == 3
                  and htable.locator("thead th").count() == 6,
                  f"rows={htable.locator('tbody tr').count()} th={htable.locator('thead th').count()}")
            check("调试台：列设置按钮存在", htoggle.count() == 1)
            htoggle.click()
            hpanel = page.locator("[data-testid='result-col-settings']")
            hpanel.wait_for(state="visible", timeout=5000)
            hcount = hpanel.locator("[data-testid='result-col-count']")
            check("调试台：计数 显示 6 / 6 列", hcount.inner_text() == "显示 6 / 6 列", hcount.inner_text())
            hpanel.locator('label[data-col-key="params_keys"]').click()
            page.wait_for_timeout(300)
            check("调试台：隐藏参数列 → 表头 5 列", htable.locator("thead th").count() == 5,
                  f"th={htable.locator('thead th').count()}")
            check("调试台：localStorage = [params_keys]", ls_get(page, "ds.resulttable.hidden.debug-history")
                  == json.dumps(["params_keys"]), str(ls_get(page, "ds.resulttable.hidden.debug-history")))
            check("调试台与预览 key 互不串扰（preview key 已重置为 null）",
                  ls_get(page, "ds.resulttable.hidden.run-detail-preview") is None,
                  str(ls_get(page, "ds.resulttable.hidden.run-detail-preview")))
            hpanel.locator("[data-testid='result-col-reset']").click()
            page.wait_for_timeout(300)
            check("调试台：重置恢复 6 列", htable.locator("thead th").count() == 6,
                  f"th={htable.locator('thead th').count()}")
            page.screenshot(path=os.path.join(SHOTS, "debug-history-toggle.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            page.mouse.click(30, 500)  # 关闭调试台
            page.wait_for_timeout(500)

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
