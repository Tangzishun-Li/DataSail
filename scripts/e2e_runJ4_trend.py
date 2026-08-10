#!/usr/bin/env python3
"""Run J4 E2E 冒烟：监控页「运行趋势」卡片（近 7/30 天 SVG 迷你柱状图）

覆盖（验收标准）：
1) 后端 /api/stats/trend：7 天聚合正确（success/failed/avg_ms 口径与 overview 一致）、
   30 天窗口边界正确、days 白名单外 422、响应形状 {date,runs,success,failed,avg_ms}；
2) 监控页「运行趋势」卡片渲染：SVG 柱状图存在（data-testid=trend-chart）、
   成功/失败双色矩形、悬停 title 含 日期/次数/成功率/平均耗时、窗口合计文案；
3) 卡片内 近 7 天/近 30 天 SegmentedControl 切换 → 重新请求 trend 且柱数与合计变化；
4) 空数据占位：删除近期运行（H1 清理语义）后趋势同步减少 → 占位文案而非空白；
5) 全程 0 JS error；结束清理（删除临时流程与其运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runJ4_trend.py [base_url] [api_url] [meta_db]
前置: 本分支后端(:8000，DATASAIL_DATABASE_URL 指向 meta_db) + 前端(:5173) 已启动。
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_j4_smoke/meta.db"
SHANGHAI = ZoneInfo("Asia/Shanghai")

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
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def seed_runs(flow_id: int):
    """直插 7 条运行：今天×3（ok/ok/error）、1/8/29/45 天前各 1 ok。

    与 test_stats.py 同口径：锚定上海正午再回退 days_ago，保证落桶日期稳定。
    → trend 7 天=4 条、30 天=6 条、90 天=7 条。
    """
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    spec = [(0, "ok", 100), (0, "ok", 200), (0, "error", 50), (1, "ok", 100), (8, "ok", 100), (29, "ok", 100), (45, "ok", 100)]
    rows = []
    for days_ago, status, dur in spec:
        noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
        created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
        rows.append((flow_id, "v1", None, "open", 0, status, dur, "", 1, "[]", None, created.strftime("%Y-%m-%d %H:%M:%S.%f")))
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.executemany(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, cancel_requested, status, duration_ms, error, row_count, params_keys, node_outputs, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        return True
    finally:
        conn.close()


def cleanup_runs(flow_id: int):
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
        conn.commit()
    finally:
        conn.close()


def keep_only_oldest(flow_id: int):
    """H1 语义：删掉 45 天前以外的所有运行（模拟清理历史），只留 1 条 45 天前的。"""
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    keep_after = (sh_now - timedelta(days=45)).replace(hour=12, minute=0, second=0, microsecond=0)
    cutoff = keep_after.astimezone(timezone.utc).replace(tzinfo=None)
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute(
            "DELETE FROM flow_runs WHERE flow_id = ? AND created_at > ?",
            (flow_id, cutoff.strftime("%Y-%m-%d %H:%M:%S.%f")),
        )
        conn.commit()
    finally:
        conn.close()


def main():
    stamp = str(int(time.time()))
    flow_name = f"J4冒烟-{stamp}"

    # ============ 0. API 造数：登录 + 建流程 + 直插运行记录 ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("admin 登录（API）", bool(token))

    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": {"nodes": [], "edges": []}}, token=token)
    flow_id = f.get("id")
    check("创建临时流程", bool(flow_id), f"id={flow_id}")
    if not flow_id:
        print("  终止：流程创建失败，无法继续")
        sys.exit(1)
    check("直插 7 条运行记录", seed_runs(flow_id))

    # ============ 1. 后端 /api/stats/trend 校验（真实服务） ============
    st45, _ = api("/api/stats/trend?days=45", token=token)
    st31, _ = api("/api/stats/trend?days=31", token=token)
    st0, _ = api("/api/stats/trend?days=0", token=token)
    check("trend days=45 → 422（白名单外）", st45 == 422, f"status={st45}")
    check("trend days=31 → 422（白名单外）", st31 == 422, f"status={st31}")
    check("trend days=0 → 422（越界）", st0 == 422, f"status={st0}")

    st7, d7 = api("/api/stats/trend?days=7", token=token)
    st30, d30 = api("/api/stats/trend?days=30", token=token)
    check("trend days=7 → 200", st7 == 200, f"status={st7}")
    check("trend 响应形状 {date,runs,success,failed,avg_ms}", set(d7[0].keys()) == {"date", "runs", "success", "failed", "avg_ms"}, str(sorted(d7[0].keys())))
    check("7 天序列长度 = 7", len(d7) == 7, f"len={len(d7)}")
    today = d7[-1]
    check("7 天聚合：今天 3 次（2 成功 1 失败）", today["runs"] == 3 and today["success"] == 2 and today["failed"] == 1, str(today))
    check("7 天聚合：今天 avg_ms = 117", today["avg_ms"] == round((100 + 200 + 50) / 3), f"avg={today['avg_ms']}")
    check("7 天聚合：昨天 1 次成功", d7[-2]["runs"] == 1 and d7[-2]["success"] == 1 and d7[-2]["failed"] == 0, str(d7[-2]))
    check("7 天聚合：首日空桶补零", d7[0]["runs"] == 0 and d7[0]["avg_ms"] == 0)
    check("30 天序列长度 = 30 且共 6 条", len(d30) == 30 and sum(x["runs"] for x in d30) == 6, f"runs={sum(x['runs'] for x in d30)}")
    check("30 天：窗口起点为 29 天前、28 天前无数据", d30[0]["runs"] == 1 and d30[0]["date"] == (datetime.now(SHANGHAI).date() - timedelta(days=29)).isoformat() and d30[1]["runs"] == 0, str(d30[0]))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        trend_reqs: list[str] = []
        overview_reqs: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("request", lambda r: trend_reqs.append(r.url) if "/api/stats/trend" in r.url else None)
        page.on("request", lambda r: overview_reqs.append(r.url) if "/api/stats/overview" in r.url else None)

        # ============ 2. 登录 + 进入监控页（F6 默认近 7 天） ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("div:text-is('总运行次数')", timeout=10000)
        check("监控页加载完成（统计卡出现）", True)

        # ============ 3. 运行趋势卡片：SVG 柱状图（近 7 天） ============
        page.wait_for_selector('[data-testid="trend-card"] svg[data-testid="trend-chart"]', timeout=10000)
        check("趋势卡片渲染（SVG 柱状图存在）", True)
        check("默认请求 trend?days=7", any("days=7" in u for u in trend_reqs), "; ".join(trend_reqs[-2:]))
        svg = page.locator('[data-testid="trend-chart"]')
        n_rect = svg.locator("rect").count()
        n_green = svg.locator('rect[fill="#22c55e"]').count()
        n_red = svg.locator('rect[fill="#ef4444"]').count()
        check("7 天共 8 个矩形（3 彩色段 + 5 空日轨道）", n_rect == 8, f"rects={n_rect}")
        check("成功绿色段 = 2（今天堆叠段 1 + 昨天 1）", n_green == 2, f"green={n_green}")
        check("失败红色段 = 1（今天）", n_red == 1, f"red={n_red}")
        titles = svg.locator("title")
        check("悬停 title 数量 = 7（每天一个）", titles.count() == 7, f"titles={titles.count()}")
        last_title = titles.nth(6).text_content() or ""
        check(
            "悬停 title 含 日期/次数/成功率/平均耗时",
            "成功率 66.7%" in last_title and "平均 117 ms" in last_title and "运行 3 次" in last_title,
            last_title.replace("\n", " | "),
        )
        card_text = page.locator('[data-testid="trend-card"]').inner_text()
        check("窗口合计文案（4 次 · 75.0% · 113 ms）", "窗口合计 4 次" in card_text and "75.0%" in card_text and "113 ms" in card_text, card_text.split("窗口合计")[-1].strip().splitlines()[0])

        # ============ 4. 卡片内切近 30 天 ============
        page.click('[data-testid="trend-card"] button:has-text("近 30 天")')
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=\"trend-chart\"] rect').length === 31", timeout=10000
        )
        check("切换后请求 trend?days=30", any("days=30" in u for u in trend_reqs[-3:]), "; ".join(trend_reqs[-3:]))
        n_rect30 = svg.locator("rect").count()
        n_green30 = svg.locator('rect[fill="#22c55e"]').count()
        n_red30 = svg.locator('rect[fill="#ef4444"]').count()
        check("30 天共 31 个矩形（5 彩色段 + 26 空日轨道）", n_rect30 == 31, f"rects={n_rect30}")
        check("30 天绿色段 = 4、红色段 = 1", n_green30 == 4 and n_red30 == 1, f"green={n_green30} red={n_red30}")
        check("30 天日期标签每 5 天一个（6 个）", svg.locator("text").count() == 6, f"labels={svg.locator('text').count()}")
        card_text30 = page.locator('[data-testid="trend-card"]').inner_text()
        check("30 天窗口合计 6 次 · 83.3%", "窗口合计 6 次" in card_text30 and "83.3%" in card_text30, card_text30.split("窗口合计")[-1].strip().splitlines()[0])
        # 切回近 7 天 → 图表与合计同步恢复
        page.click('[data-testid="trend-card"] button:has-text("近 7 天")')
        page.wait_for_function(
            "document.querySelector('[data-testid=\"trend-card\"]').innerText.includes('窗口合计 4 次')", timeout=10000
        )
        check("切回近 7 天 → 合计恢复 4 次", True)

        # ============ 5. H1 语义：UI 删除单条运行 → 趋势同步减少 ============
        page.locator("table.tbl button:has-text('删除')").first.click()
        page.wait_for_selector('[role="dialog"][aria-label="删除运行记录"]', timeout=5000)
        check("删除确认弹窗出现", True)
        page.click('[role="dialog"] button:has-text("删除")')
        page.wait_for_function(
            "document.querySelector('[data-testid=\"trend-card\"]').innerText.includes('窗口合计 3 次')", timeout=10000
        )
        card5 = page.locator('[data-testid="trend-card"]').inner_text()
        check("删除 1 条后趋势合计 4 → 3 次", "窗口合计 3 次" in card5 and "窗口合计 4 次" not in card5, card5.split("窗口合计")[-1].strip().splitlines()[0])

        # ============ 6. 空数据占位：清掉近期运行（仅剩 45 天前）→ 趋势 0 运行 → 占位文案 ============
        keep_only_oldest(flow_id)
        today_date = datetime.now().date()
        page.click("button:has-text('自定义')")
        page.wait_for_selector("input[type=date]", timeout=5000)
        dts = page.locator("input[type=date]")
        dts.nth(0).fill((today_date - timedelta(days=89)).isoformat())
        dts.nth(1).fill(today_date.isoformat())
        page.click("button:has-text('应用')")
        page.wait_for_timeout(1500)
        check("F6 切 90 天窗口 → 请求 days=90", any("days=90" in u for u in overview_reqs[-2:]), "; ".join(overview_reqs[-2:]))
        # 总运行次数统计卡 = 1（仅剩 45 天前那条，在 90 天窗口内 → 页面正常渲染）
        page.wait_for_timeout(1000)
        val_el = page.locator("div:text-is('总运行次数')").first.locator("xpath=following-sibling::div[1]")
        check("F6 90 天统计卡 = 1", int(val_el.inner_text().replace(",", "").replace(" ", "")) == 1, val_el.inner_text())
        # 手动「刷新」→ 趋势卡片同步拉取最新（0 运行 → 占位文案而非空白）
        page.click("button:has-text('刷新')")
        page.wait_for_selector("text=该窗口内还没有运行记录", timeout=10000)
        check("趋势 7 天空数据 → 占位文案而非空白", True)
        check("空数据时不显示窗口合计", page.locator('[data-testid="trend-card"]').inner_text().find("窗口合计") == -1)
        page.click('[data-testid="trend-card"] button:has-text("近 30 天")')
        page.wait_for_timeout(1200)
        check("30 天同样占位（45 天前不在 30 天窗口）", page.locator('[data-testid="trend-card"]').get_by_text("该窗口内还没有运行记录").count() > 0)

        # ============ 6. 收尾 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 清理 ============
    cleanup_runs(flow_id)
    if flow_id:
        code, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("清理临时流程", code in (200, 204), f"code={code}")

    print(f"\n===== J4 趋势冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
