#!/usr/bin/env python3
"""Run20-F E2E 冒烟：监控页运行历史表头排序（时间/流程/耗时/行数）

前置：后端（隔离库） + 前端已启动，用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_f1_sort.py [base_url] [api_url] [meta_db]

覆盖（验收标准逐条）：
1) 造数：2 个流程（AAA/BBB 排序冒烟）+ 直插 22 条今日运行记录
   （duration_ms / row_count / created_at 全唯一 → 作为排序指纹）；
2) 默认时间倒序（首行=最晚记录）；点「耗时」两次（升→降）首行 50 ms → 300.00 s；
   点「流程」按名称升序（AAA 在前）；点「行数」升序首行 1；
3) 翻页后排序保持（第 2 页首行=第 21 小耗时）；改变排序 / 时间范围回第 1 页；
4) debug-run 触发 SSE 自动刷新：共 23 条仍保持排序与页码；
5) 排序指示 aria-label 可断言；0 JS 错误；结束清理（删流程级联删运行）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5297"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8033"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_sort20.db"

PREFIX = "排序冒烟"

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
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def fmtms(ms: int) -> str:
    """与前端 fmtMs 一致（1000ms 起显示秒，两位小数）"""
    return f"{ms / 1000:.2f} s" if ms >= 1000 else f"{ms} ms"


def seed_runs(flow_a: int, flow_b: int) -> dict:
    """直插 22 条运行记录：duration/row_count/created_at 全唯一。
    slot=0 最早 … slot=21 最晚（各 +30min）。返回期望值指纹表。"""
    a_dur = [300000, 180000, 90000, 45000, 20000, 7000, 2500, 1000, 500, 150, 100, 50]
    b_dur = [120000, 60000, 30000, 10000, 5000, 1500, 750, 400, 250, 80]
    specs: list[tuple[int, int, int, int]] = []  # (flow_id, duration_ms, row_count, slot)
    for i, d in enumerate(a_dur):
        specs.append((flow_a, d, i + 1, i))
    for i, d in enumerate(b_dur):
        specs.append((flow_b, d, 13 + i, 12 + i))

    # 本地今天零点 → UTC naive（parseServerTime 按 UTC 解析，> 前端 windowStartMs 才可见）
    local_midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    base = local_midnight.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(minutes=30)

    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        rows = []
        for flow_id, dur, rc, slot in specs:
            created = (base + timedelta(minutes=30 * slot)).strftime("%Y-%m-%d %H:%M:%S.%f")
            rows.append((flow_id, "v1", None, "open", "ok", dur, "", 0, rc, "[]", None, created))
        conn.executemany(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, "
            "cancel_requested, row_count, params_keys, node_outputs, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        # 关键：失败路径也必须释放连接——遗留的打开事务会持有 SQLite 写锁，
        # 导致随后 finally 里的流程删除 API 全部「database is locked」（本卡踩过）。
        conn.close()

    all_dur = sorted(a_dur + b_dur)
    return {
        "time_desc_first": fmtms(b_dur[9]),  # 最晚 slot=21 → 80 ms
        "time_asc_first": fmtms(a_dur[0]),  # 最早 slot=0 → 300.00 s
        "dur_asc_first": fmtms(50),
        "dur_desc_first": fmtms(300000),
        "dur_asc_page2_first": fmtms(all_dur[20]),  # 第 21 小 → 180.00 s
    }


def main():
    stamp = str(int(time.time()))
    name_a = f"AAA{PREFIX}-阿尔法{stamp[-4:]}"
    name_b = f"BBB{PREFIX}-贝塔{stamp[-4:]}"
    flow_a = flow_b = None
    token = ""

    try:
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        check("admin 登录", bool(token))

        # 清理历史残留（上次中断的运行），保证只看到本次造的记录
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if PREFIX in f["name"]:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)

        dsl = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        _, fa = api("/api/flows", "POST", {"name": name_a, "description": "", "dsl": dsl}, token)
        _, fb = api("/api/flows", "POST", {"name": name_b, "description": "", "dsl": dsl}, token)
        flow_a, flow_b = fa["id"], fb["id"]
        check("预置 2 个排序冒烟流程", bool(flow_a and flow_b), f"{name_a} / {name_b}")

        exp = seed_runs(flow_a, flow_b)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录 → 监控页
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=15000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_timeout(1500)
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("text=运行历史", timeout=15000)
            rows = page.locator("table.tbl tbody tr")
            rows.first.wait_for(timeout=15000)
            page.wait_for_function(
                "document.querySelector('table.tbl tbody')?.children.length >= 20",
                timeout=15000,
            )
            page.get_by_text("第 1 / 2 页", exact=False).wait_for(timeout=10000)

            th_btn = lambda label: page.locator(f'table.tbl thead button[aria-label^="{label}"]')
            indicator = lambda label: page.locator(
                f'table.tbl thead span[aria-label="排序指示：{label}"]'
            )
            first_row_dur = lambda: rows.first.locator("td").nth(5).inner_text()
            first_row_flow = lambda: rows.first.locator("td").nth(1).inner_text()
            first_row_rows = lambda: rows.first.locator("td").nth(6).inner_text()

            # 1) 表头四列可排序按钮 + 默认时间降序指示
            for label in ("按时间排序", "按流程排序", "按耗时排序", "按行数排序"):
                check(f"表头可排序按钮 {label}", th_btn(label).count() == 1)
            check("默认指示 时间降序", indicator("按时间降序").count() == 1)
            check("默认时间倒序首行=最晚记录", first_row_dur() == exp["time_desc_first"], first_row_dur())

            # 2) 点「耗时」两次：升 → 降，首行 50 ms → 300.00 s
            th_btn("按耗时排序").click()
            page.wait_for_timeout(400)
            check("耗时升序指示", indicator("按耗时升序").count() == 1)
            check("耗时升序首行=50 ms", first_row_dur() == exp["dur_asc_first"], first_row_dur())
            th_btn("按耗时排序").click()
            page.wait_for_timeout(400)
            check("耗时降序指示", indicator("按耗时降序").count() == 1)
            check("耗时降序首行=300.00 s", first_row_dur() == exp["dur_desc_first"], first_row_dur())

            # 3) 点「流程」按名称升序（AAA 在前）；点「行数」升序首行 1
            th_btn("按流程排序").click()
            page.wait_for_timeout(400)
            check("流程升序指示", indicator("按流程升序").count() == 1)
            check("流程升序首行=AAA 流程", name_a in first_row_flow(), first_row_flow())
            th_btn("按行数排序").click()
            page.wait_for_timeout(400)
            check("行数升序首行=1", first_row_rows() == "1", first_row_rows())

            # 4) 翻页后排序保持（回到耗时升序 → 第 2 页首行=第 21 小耗时）
            th_btn("按耗时排序").click()
            page.wait_for_timeout(400)
            check("排序/筛选联动回第 1 页", page.get_by_text("第 1 / 2 页", exact=False).count() == 1)
            page.click("text=下一页 ›")
            page.wait_for_timeout(500)
            check("翻页后页码=2", page.get_by_text("第 2 / 2 页", exact=False).count() == 1)
            check("翻页后排序保持(指示)", indicator("按耗时升序").count() == 1)
            check("翻页后首行=第21小耗时", first_row_dur() == exp["dur_asc_page2_first"], first_row_dur())

            # 5) 改变排序回第 1 页；改变时间范围回第 1 页
            th_btn("按流程排序").click()
            page.wait_for_timeout(400)
            check("第 2 页改排序回第 1 页", page.get_by_text("第 1 / 2 页", exact=False).count() == 1)
            page.click("text=下一页 ›")
            page.wait_for_timeout(400)
            rh_head = page.locator("div.page-head")
            rh_head.get_by_text("近 30 天", exact=True).click()
            page.wait_for_timeout(800)
            check("改时间范围回第 1 页", page.get_by_text("第 1 / 2 页", exact=False).count() == 1)
            rh_head.get_by_text("近 7 天", exact=True).click()
            page.wait_for_timeout(800)

            # 6) SSE 自动刷新：debug-run 触发刷新后共 23 条，排序与页码保持
            # （先切到行数再切回流程，保证无论此前状态如何，最终都是「流程升序+第 1 页」）
            th_btn("按行数排序").click()
            page.wait_for_timeout(300)
            th_btn("按流程排序").click()
            page.wait_for_timeout(400)
            st, _ = api(f"/api/flows/{flow_a}/debug-run", "POST", {"params": {}}, token)
            check("debug-run 触发", st in (200, 409), f"http {st}")
            try:
                page.get_by_text("共 23 条，", exact=False).wait_for(timeout=20000)
                page.wait_for_timeout(600)
                ok_refresh = True
            except Exception:
                ok_refresh = False
            check("SSE 刷新后共 23 条", ok_refresh)
            check("刷新后排序保持(流程升序)", indicator("按流程升序").count() == 1)
            check("刷新后页码保持第 1 页", page.get_by_text("第 1 / 2 页", exact=False).count() == 1)

            # 7) 时间升序（当前流程升序 → 点时间=降序 → 再点=升序；首行=最早记录）
            th_btn("按时间排序").click()
            page.wait_for_timeout(300)
            th_btn("按时间排序").click()
            page.wait_for_timeout(400)
            check("时间升序指示", indicator("按时间升序").count() == 1)
            check("时间升序首行=最早记录", first_row_dur() == exp["time_asc_first"], first_row_dur())

            # 8) 回归 sanity：操作按钮 / 导出按钮仍在
            check("首行操作区有删除按钮", rows.first.locator("button:has-text('删除')").count() == 1)
            check("导出 CSV 按钮仍在", page.get_by_role("button", name="导出 CSV").count() == 1)

            check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:300])

    finally:
        # 清理：删除流程（级联删运行记录）
        if flow_a:
            api(f"/api/flows/{flow_a}", "DELETE", token=token)
        if flow_b:
            api(f"/api/flows/{flow_b}", "DELETE", token=token)
        _, flows = api("/api/flows", token=token)
        leftover = [f["name"] for f in flows if PREFIX in f["name"]]
        check("结束清理（无残留冒烟流程）", len(leftover) == 0, str(leftover))

    print(f"\n通过 {len(passed)} 项，失败 {len(failed)} 项")
    for n in failed:
        print("  FAILED: " + n)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
