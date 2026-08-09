#!/usr/bin/env python3
"""Run 17 F6 E2E 冒烟：监控页时间范围切换（近 7 / 近 30 / 自定义）

覆盖：
1) 后端 days 白名单：1/7/14/30/90 → 200；45/31 → 422（真实服务校验）；
2) 监控页默认近 7 天 → 切近 30 天 → 请求参数与统计卡数字随窗口变化；
3) 自定义：日期输入出现 → 14 天区间应用 → days=14 请求 + 统计口径变化；
4) 非法输入前端提示：45 天（白名单外）/ 101 天（超 90 上限）/ 结束早于开始；
5) /monitor?flow_id=N 高亮跳转：切窗口后 banner 与高亮仍保留，清除聚焦后消失；
6) 全程 0 JS error；结束清理（删除临时流程与其运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_f6.py [base_url] [api_url] [meta_db]
前置: 本分支后端(:8001) + 前端(:5174) 已启动。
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
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_f6.db"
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
    """直插 7 条运行：0 天前×2、1/8/15/29/45 天前各 1 → 7天窗口=3、14=4、30=6、90=7。

    与 test_stats.py 同口径：先取上海当前时间再回退 days_ago 并锚定上海正午，
    保证落桶日期 = 上海自然日的「N 天前」。
    """
    sh_now = datetime.now(timezone.utc).astimezone(SHANGHAI)
    rows = []
    for days_ago in (0, 0, 1, 8, 15, 29, 45):
        noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
        created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None)
        rows.append((flow_id, "v1", None, "open", "ok", 100, "", 1, "[]", None, created.strftime("%Y-%m-%d %H:%M:%S.%f")))
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.executemany(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, row_count, params_keys, node_outputs, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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


def read_stat_card(page, label: str) -> int:
    """读统计卡数值（useCountUp 动画 700ms，先等数字稳定）。"""
    page.wait_for_timeout(1200)
    el = page.locator(f"div:text-is('{label}')").first
    val = el.locator("xpath=following-sibling::div[1]").inner_text()
    return int(val.replace(",", "").replace(" ", ""))


def main():
    stamp = str(int(time.time()))
    flow_name = f"F6冒烟-{stamp}"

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

    # 后端白名单校验（真实服务）
    st45, _ = api(f"/api/stats/overview?days=45", token=token)
    st31, _ = api(f"/api/stats/overview?days=31", token=token)
    st14, _ = api(f"/api/stats/overview?days=14", token=token)
    check("后端 days=45 → 422（白名单外）", st45 == 422, f"status={st45}")
    check("后端 days=31 → 422（白名单外）", st31 == 422, f"status={st31}")
    check("后端 days=14 → 200（白名单内）", st14 == 200, f"status={st14}")

    st7, d7 = api("/api/stats/overview?days=7", token=token)
    st30, d30 = api("/api/stats/overview?days=30", token=token)
    st90, d90 = api("/api/stats/overview?days=90", token=token)
    check("口径正确：7天=3 条", d7["summary"]["runs"] == 3, f"runs={d7['summary']['runs']}")
    check("口径正确：30天=6 条", d30["summary"]["runs"] == 6, f"runs={d30['summary']['runs']}")
    check("口径正确：90天=7 条", d90["summary"]["runs"] == 7, f"runs={d90['summary']['runs']}")
    check("daily 序列长度=days", len(d7["daily"]) == 7 and len(d30["daily"]) == 30 and len(d90["daily"]) == 90)
    check("窗口起点正确（7天=今天-6）", d7["window_start"] == (datetime.now(SHANGHAI).date() - timedelta(days=6)).isoformat(), d7["window_start"])

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        overview_reqs: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("request", lambda r: overview_reqs.append(r.url) if "/api/stats/overview" in r.url else None)

        # ============ 1. 登录 + 进入监控页（默认近 7 天） ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("div:text-is('总运行次数')", timeout=10000)
        check("监控页加载完成（统计卡出现）", True)

        # 默认请求 days=7
        time.sleep(0.5)
        check("默认请求 stats/overview?days=7", any("days=7" in u for u in overview_reqs), "; ".join(overview_reqs[-3:]))
        v7 = read_stat_card(page, "总运行次数")
        check("近 7 天统计卡 = 3", v7 == 3, f"v={v7}")

        # ============ 2. 切近 30 天 ============
        page.click("button:has-text('近 30 天')")
        page.wait_for_timeout(1500)
        check("切换后请求 days=30", any("days=30" in u for u in overview_reqs[-3:]), "; ".join(overview_reqs[-3:]))
        v30 = read_stat_card(page, "总运行次数")
        check("近 30 天统计卡 = 6", v30 == 6, f"v={v30}")
        check("运行历史副标题对齐 30 天", page.locator("text=与上方统计窗口（30 天）对齐").count() > 0)

        # ============ 3. 自定义：14 天区间 ============
        page.click("button:has-text('自定义')")
        page.wait_for_selector("input[type=date]", timeout=5000)
        check("自定义模式出现两个日期输入", page.locator("input[type=date]").count() == 2)

        today = datetime.now().date()
        start14 = (today - timedelta(days=13)).isoformat()
        end = today.isoformat()
        dts = page.locator("input[type=date]")
        dts.nth(0).fill(start14)
        dts.nth(1).fill(end)
        page.click("button:has-text('应用')")
        page.wait_for_timeout(1500)
        check("应用后请求 days=14", any("days=14" in u for u in overview_reqs[-3:]), "; ".join(overview_reqs[-3:]))
        v14 = read_stat_card(page, "总运行次数")
        check("自定义 14 天统计卡 = 4", v14 == 4, f"v={v14}")
        check("运行历史副标题对齐 14 天", page.locator("text=与上方统计窗口（14 天）对齐").count() > 0)

        # ============ 4. 非法输入前端提示（不发请求） ============
        n_reqs = len(overview_reqs)
        # 4.1 白名单外：45 天
        start45 = (today - timedelta(days=44)).isoformat()
        dts.nth(0).fill(start45)
        page.click("button:has-text('应用')")
        page.wait_for_selector("text=仅支持 1 / 7 / 14 / 30 / 90", timeout=5000)
        check("45 天 → 前端提示仅支持白名单", True)
        # 4.2 超上限：101 天
        start101 = (today - timedelta(days=100)).isoformat()
        dts.nth(0).fill(start101)
        page.click("button:has-text('应用')")
        page.wait_for_selector("text=最多 90 天", timeout=5000)
        check("101 天 → 前端提示最多 90 天", True)
        # 4.3 结束早于开始
        dts.nth(0).fill(today.isoformat())
        dts.nth(1).fill((today - timedelta(days=1)).isoformat())
        page.click("button:has-text('应用')")
        page.wait_for_selector("text=结束日期不能早于开始日期", timeout=5000)
        check("结束早于开始 → 前端提示", True)
        time.sleep(0.5)
        check("非法输入均未发请求（窗口保持 14 天）", len(overview_reqs) == n_reqs, f"reqs={len(overview_reqs)}")
        v_after = read_stat_card(page, "总运行次数")
        check("非法输入后统计卡仍为 4", v_after == 4, f"v={v_after}")

        # ============ 5. flow_id 高亮跳转与窗口切换共存 ============
        page.goto(BASE + f"/#/monitor?flow_id={flow_id}")
        page.wait_for_selector(f"text=正在查看流程 #{flow_id} 的运行趋势", timeout=10000)
        check("flow_id 跳转 banner 出现", True)
        page.wait_for_selector("div:text-is('总运行次数')", timeout=10000)
        # Top 流程行高亮（flow 在 7 天窗口 top：3 条运行）
        hl = page.locator(f"div:has-text('{flow_name}')").first
        check("Top 流程含目标流程", flow_name in page.locator("body").inner_text())
        # 切窗口：高亮保留
        page.click("button:has-text('近 30 天')")
        page.wait_for_timeout(1500)
        check("切 30 天后 banner 仍保留", page.locator(f"text=正在查看流程 #{flow_id} 的运行趋势").count() > 0)
        check("切 30 天后请求 days=30", any("days=30" in u for u in overview_reqs[-3:]))
        # 清除聚焦
        page.click("button:has-text('清除聚焦')")
        page.wait_for_timeout(500)
        check("清除聚焦后 banner 消失", page.locator(f"text=正在查看流程 #{flow_id} 的运行趋势").count() == 0)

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

    print(f"\n===== F6 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
