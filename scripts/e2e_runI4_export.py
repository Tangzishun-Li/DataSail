#!/usr/bin/env python3
"""I4 E2E 冒烟：运行详情抽屉导出（Run37-E 起为「导出结果」格式下拉 CSV/Excel/JSON）

覆盖：
1) 预置流程 + 试运行（2 行结果，含中文）→ 监控页打开运行详情抽屉 → 「导出结果」下拉出现三项；
2) 导出 CSV → 下载 run_{id}.csv：utf-8-sig BOM + 表头 + 数据行（中文原样）；成功 toast；
3) 导出 JSON → 下载 run_{id}.json：{records, meta} 结构，truncated=false；
4) 导出 Excel（xlsx）→ 若后端已支持 format=xlsx（Run37-A 合入）：下载 run_{id}.xlsx + PK 文件签名；
   若未支持（A 卡并行中）：断言前端正确报错 toast「导出失败」，标记 SKIP_A_DEP 由 INTEG 补测；
5) 直插一条超 1 万行快照的运行 → 导出 CSV 下载 + toast 提示「结果过大…仅导出前 100 行预览」；
6) 全程 0 JS error；结束清理（删临时流程 + 运行记录）。

用法:
  python3 scripts/e2e_runI4_export.py [base_url] [api_url] [meta_db]
前置: 本分支后端 + 前端 dev server（--host 127.0.0.1）已启动。
"""
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_i4_export.db"

passed: list[str] = []
failed: list[str] = []
skipped: list[str] = []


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


def seed():
    """预置流程（常量节点 2 行中文数据）+ 试运行。返回 (token, flow_id, flow_name, run_id)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"I4导出冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("I4导出冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "常量",
                "config": {"rows": [{"id": 1, "name": "张三", "city": "杭州"}, {"id": 2, "name": "李四", "city": "上海"}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    st, dbg = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
    assert st == 200, dbg
    _, runs_resp = api("/api/runs?limit=5", token=token)
    run_id = next(r["id"] for r in runs_resp["items"] if r["flow_id"] == flow_id)
    return token, flow_id, flow_name, run_id


def count_runs(flow_id: int) -> int:
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        return conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
    finally:
        conn.close()


def backend_supports_xlsx() -> bool:
    """Run37-A 双路径探测：GET /api/runs/{id}/export?format=xlsx 是否可用（A 卡并行未合入时降级）。"""
    req = urllib.request.Request(API + "/api/runs/1/export?format=xlsx", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except urllib.error.HTTPError:
        return False
    except Exception:
        return False


def insert_big_run(flow_id: int):
    """直插一条超 1 万行快照的运行（complete=False，仅 100 行预览）。"""
    n = 10005
    snap = {
        "columns": ["id", "v"],
        "row_count": n,
        "complete": False,
        "rows": [{"id": i, "v": i * 2} for i in range(100)],
        "col_stats": {"id": {"hash": "abc", "min": 0, "max": n - 1}, "v": {"hash": "def", "min": 0, "max": (n - 1) * 2}},
    }
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, duration_ms, error, row_count, "
            "params_keys, result_snapshot, cancel_requested, created_at) VALUES (?, 'draft', NULL, 'debug', 'ok', 10, '', ?, '[]', ?, 0, datetime('now'))",
            (flow_id, n, json.dumps(snap, ensure_ascii=False)),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, flow_id, flow_name, run_id = seed()
    check("预置流程 + 试运行落库", isinstance(run_id, int) and run_id > 0, f"run_id={run_id}")
    big_run_id = insert_big_run(flow_id)
    check("直插超 1 万行快照运行", big_run_id is not None and big_run_id > 0, f"run_id={big_run_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(1200)

        # 监控页 → 顶部「最近运行」紧凑列表（点击行打开详情抽屉，含导出按钮）→ 打开本流程的小运行
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
        small_row = page.locator("tr", has_text=flow_name).filter(has_not_text="10005").first
        small_row.wait_for(timeout=10000)
        small_row.click()
        page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
        page.wait_for_selector("[data-testid=run-export-btn]", timeout=10000)

        def open_export_menu():
            page.click("[data-testid=run-export-btn]")
            page.wait_for_selector("[data-testid=run-export-csv]", timeout=5000)

        def click_export_item(item: str):
            open_export_menu()
            with page.expect_download(timeout=15000) as dl_info:
                page.click(f"[data-testid={item}]")
            return dl_info.value

        open_export_menu()
        check(
            "导出下拉三项齐全（CSV/Excel/JSON）",
            page.locator("[data-testid=run-export-csv]").is_visible()
            and page.locator("[data-testid=run-export-xlsx]").is_visible()
            and page.locator("[data-testid=run-export-json]").is_visible(),
        )
        page.keyboard.press("Escape")

        # 1. 导出 CSV
        dl = click_export_item("run-export-csv")
        check("CSV 文件名 run_{id}.csv", dl.suggested_filename == f"run_{run_id}.csv", dl.suggested_filename)
        raw = open(dl.path(), "rb").read()
        check("CSV 带 utf-8-sig BOM", raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8-sig")
        lines = [ln for ln in text.split("\r\n") if ln]
        check("CSV 表头 id,name,city", lines[0] == "id,name,city", lines[0])
        check("CSV 数据 2 行含中文", len(lines) == 3 and "张三" in lines[1] and "李四" in lines[2], str(lines[1:]))
        page.wait_for_selector("text=已导出 2 行 CSV", timeout=5000)
        check("导出成功 toast", True)

        # 2. 导出 JSON
        dl = click_export_item("run-export-json")
        check("JSON 文件名 run_{id}.json", dl.suggested_filename == f"run_{run_id}.json", dl.suggested_filename)
        body = json.load(open(dl.path(), encoding="utf-8"))
        check("JSON 结构 {records, meta}", set(body.keys()) == {"records", "meta"})
        check("JSON records 2 行", len(body["records"]) == 2 and body["records"][0]["name"] == "张三")
        check("JSON meta truncated=false", body["meta"]["truncated"] is False and body["meta"]["row_count"] == 2)

        # 3. 导出 Excel（xlsx）：Run37-A 合入后断言真实下载；未合入降级断言错误 toast，INTEG 补测
        if backend_supports_xlsx():
            dl = click_export_item("run-export-xlsx")
            check("xlsx 文件名 run_{id}.xlsx", dl.suggested_filename == f"run_{run_id}.xlsx", dl.suggested_filename)
            xraw = open(dl.path(), "rb").read(4)
            check("xlsx 文件签名 PK\x03\x04（zip/xlsx）", xraw == b"PK\x03\x04", xraw.hex())
            page.wait_for_selector("text=已导出 2 行 Excel", timeout=5000)
            check("xlsx 导出成功 toast", True)
        else:
            # A 卡并行未合入：前端应给出「导出失败」错误 toast（fetch 非 2xx 抛错），不白屏
            page.click("[data-testid=run-export-btn]")
            page.wait_for_selector("[data-testid=run-export-xlsx]", timeout=5000)
            page.click("[data-testid=run-export-xlsx]")
            page.wait_for_selector("text=导出失败", timeout=5000)
            check("xlsx 后端未合入：前端报错 toast「导出失败」", True)
            skipped.append("xlsx 真实下载（Run37-A 合入后 INTEG 补测）")
        # 菜单若仍展开，关掉避免遮挡后续点击
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass

        # 4. 截断场景：超 1 万行 → 关闭当前抽屉，打开大运行 → 导出 CSV + toast「仅导出预览」
        page.keyboard.press("Escape")
        page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=5000)
        big_row = page.locator("tr", has_text=flow_name).filter(has_text="10005").first
        big_row.wait_for(timeout=10000)
        big_row.click()
        page.wait_for_selector("[data-testid=run-export-btn]", timeout=10000)
        dl = click_export_item("run-export-csv")
        big_text = open(dl.path(), "rb").read().decode("utf-8-sig")
        big_lines = [ln for ln in big_text.split("\r\n") if ln]
        check("截断 CSV 仅 101 行（表头+100 预览）", len(big_lines) == 101, f"rows={len(big_lines)}")
        page.wait_for_selector("text=仅导出前 100 行预览", timeout=5000)
        check("截断提示 toast「仅导出前 100 行预览」", True)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])
        browser.close()

    # 清理
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    left = count_runs(flow_id)
    check("清理：流程删除后无残留运行记录", left == 0, f"left={left}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if skipped:
        print("跳过的项（依赖 Run37-A 后端合入，INTEG 补测）:", skipped)
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
