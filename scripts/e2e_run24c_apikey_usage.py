#!/usr/bin/env python3
"""Run24-C API Key 调用量统计 E2E 冒烟（次数/成功率徽章/近 7 天趋势图）

覆盖（对照验收清单）：
1) API 造数：流程发布 + 3 个 Key（A 有调用 / B 有调用 / C 零调用）；
2) 真实调用开放端口（Key A ×2 ok、Key B ×1 ok）+ 直接插库补历史运行
   （Key A：今天+2ok、1天前 1ok+1error、2天前 1限流、4天前 1ok、10天前 2ok、
    40天前 1ok[窗口外仅计首次调用]；Key B：3天前 1error、5天前 1ok、20天前 1error）；
3) API 校验 GET /api/apikeys/usage：Key A total=10 success=8 failed=1 rate_limited=1、
   7 天数组 [0,0,1,0,1,2,4]、首次调用≈40 天前；Key B total=4 success=2 failed=2；
   Key C 全 0；?days=0 → 400；
4) UI：Key A 行「10 次」+ 成功率 80% 徽章(badge-amber)；Key B「4 次」+ 成功率 50%
   徽章(badge-red)；Key C「0 次」无徽章；点击 A 的调用量 → 展开行出现 7 根柱的
   SVG 迷你图 + 成功 8/失败 1/限流 1 + 首次调用；再点收起；
5) 「最近使用」排序开关与统计列共存（点击切换 aria-pressed 不破坏列表）；
6) 全程 0 JS error；结束清理 Key/流程/数据源/临时库。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24c_apikey_usage.py [base_url] [api_url]
前置: 后端(隔离库) + 前端已启动（见 run_e2e_run24c_smoke.sh）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5303"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8053"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run24c.db"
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
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def insert_run(api_key_id: int | None, status: str, days_ago: int):
    """直接插一条 Key 归属的 flow_runs（UTC naive，busy_timeout 防后端写锁）。"""
    conn = sqlite3.connect(META_DB, timeout=20)
    conn.execute("PRAGMA busy_timeout=15000")
    ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn.execute(
        "INSERT INTO flow_runs (flow_id, version, api_key_id, schedule_id, source, status,"
        " cancel_requested, duration_ms, error, row_count, params_keys, params, output,"
        " node_outputs, node_durations, result_snapshot, request_params_masked,"
        " output_preview, created_at)"
        " VALUES (NULL, 'v1', ?, NULL, 'open', ?, 0, 0, '', 0, '[]', NULL, NULL, NULL, NULL, NULL,"
        " NULL, NULL, ?)",
        (api_key_id, status, ts),
    )
    conn.commit()
    conn.close()


def main():
    stamp = str(int(time.time()))
    names = {"A": f"Run24C用量A{stamp}", "B": f"Run24C用量B{stamp}", "C": f"Run24C零调用C{stamp}"}
    ids: dict[str, int] = {}
    ext_db = f"/tmp/datasail_run24c_ext_{stamp}.db"
    ds_id = flow_id = None

    # ============ 0. API 造数：登录 + 外部库 + 数据源 + 流程 + 发布 ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("API：admin 登录", bool(token))

    conn = sqlite3.connect(ext_db)
    conn.executescript(
        "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
        "INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');"
        "INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');"
    )
    conn.commit()
    conn.close()

    _, ds = api("/api/datasources", "POST", {"name": f"Run24C源{stamp}", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds_id = ds.get("id")
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户",
             "config": {"datasource_id": ds_id, "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                        "params": {"city": "input.city"}}},
            {"id": "n2", "type": "output", "label": "输出",
             "config": {"mapping": {"count": {"type": "count", "node": "n1"}}}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": f"Run24C流程{stamp}", "dsl": dsl}, token=token)
    flow_id = f.get("id")
    st_pub, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check("造数：数据源+流程+发布 v1", bool(ds_id) and bool(flow_id) and st_pub == 200, f"ds={ds_id} flow={flow_id} pub={st_pub}")
    if not (ds_id and flow_id and st_pub == 200):
        print("  终止：造数失败")
        sys.exit(1)

    # 三个 Key（默认限流 60/min，A/B 用于真实调用，C 保持零调用）
    raw: dict[str, str] = {}
    for t in ("A", "B", "C"):
        code, r = api("/api/apikeys", "POST", {"name": names[t]}, token=token)
        check(f"API：创建 Key「{t}」", code in (200, 201), f"code={code}")
        ids[t] = r.get("id")
        raw[t] = r.get("key", "")
    if not all(ids.values()):
        print("  终止：Key 创建失败")
        sys.exit(1)

    # ============ 1. 真实调用开放端口 + 直接插库补历史 ============
    for city in ("Beijing", "Beijing"):
        code, body = api(f"/api/open/{flow_id}/v1", "POST", {"city": city}, token=raw["A"])
        check("Key A 真实调用开放端口 200", code == 200, f"status={code}")
    code, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "Shanghai"}, token=raw["B"])
    check("Key B 真实调用开放端口 200", code == 200, f"status={code}")

    # Key A 历史：今天+2ok / 1天前 1ok+1error / 2天前 1限流 / 4天前 1ok / 10天前 2ok / 40天前 1ok(窗口外)
    insert_run(ids["A"], "ok", 0)
    insert_run(ids["A"], "ok", 0)
    insert_run(ids["A"], "ok", 1)
    insert_run(ids["A"], "error", 1)
    insert_run(ids["A"], "rate_limited", 2)
    insert_run(ids["A"], "ok", 4)
    insert_run(ids["A"], "ok", 10)
    insert_run(ids["A"], "ok", 10)
    insert_run(ids["A"], "ok", 40)
    # Key B 历史：3天前 1error / 5天前 1ok / 20天前 1error
    insert_run(ids["B"], "error", 3)
    insert_run(ids["B"], "ok", 5)
    insert_run(ids["B"], "error", 20)
    check("造数：直插 flow_runs 完成", True)

    # ============ 2. API 校验 usage 聚合 ============
    code, usage = api("/api/apikeys/usage", token=token)
    check("API：GET /api/apikeys/usage 200", code == 200, f"code={code}")
    by_key = {u["api_key_id"]: u for u in usage}

    a = by_key.get(ids["A"])
    check("API：Key A total=10", a and a["total"] == 10, f"total={a and a['total']}")
    check("API：Key A success=8 failed=1 rate_limited=1", a and a["success"] == 8 and a["failed"] == 1 and a["rate_limited"] == 1,
          f"s={a and a['success']} f={a and a['failed']} r={a and a['rate_limited']}")
    if a:
        daily = [d["total"] for d in a["daily"]]
        check("API：Key A 近 7 天数组 [0,0,1,0,1,2,4]", daily == [0, 0, 1, 0, 1, 2, 4], str(daily))
        check("API：Key A daily 7 项且日期连续", len(a["daily"]) == 7 and all(a["daily"][i]["date"] < a["daily"][i + 1]["date"] for i in range(6)))
        if a["first_used_at"]:
            first_dt = datetime.fromisoformat(a["first_used_at"])
            age = datetime.now(timezone.utc).replace(tzinfo=None) - first_dt.replace(tzinfo=None)
            check("API：Key A 首次调用 ≈ 40 天前（窗口外也计入）", timedelta(days=39) < age < timedelta(days=41), f"age={age.days}d")

    b = by_key.get(ids["B"])
    check("API：Key B total=4 success=2 failed=2 rate_limited=0", b and b["total"] == 4 and b["success"] == 2 and b["failed"] == 2 and b["rate_limited"] == 0,
          f"t={b and b['total']} s={b and b['success']} f={b and b['failed']} r={b and b['rate_limited']}")
    if b:
        check("API：Key B 近 7 天数组 [0,1,0,1,0,0,1]", [d["total"] for d in b["daily"]] == [0, 1, 0, 1, 0, 0, 1])

    c = by_key.get(ids["C"])
    check("API：Key C 零调用全 0", c and c["total"] == 0 and c["success"] == 0 and c["failed"] == 0 and c["rate_limited"] == 0 and c["first_used_at"] is None,
          f"t={c and c['total']}")
    code400, _ = api("/api/apikeys/usage?days=0", token=token)
    check("API：?days=0 → 400", code400 == 400, f"code={code400}")

    # ============ 3. UI：统计列 / 徽章颜色 / 展开 7 天图 ============
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("h1:has-text('API Key')", timeout=10000)
        page.wait_for_selector("[data-testid=apikey-count]", timeout=10000)
        # 等 usage 请求落地（独立于列表加载）
        page.wait_for_selector(f"[data-testid=apikey-usage-{ids['A']}]", timeout=10000)

        # 调用量单元格
        cell_a = page.locator(f"[data-testid=apikey-usage-{ids['A']}]")
        check("UI：Key A 显示「10 次」", "10 次" in cell_a.inner_text(), cell_a.inner_text().replace("\n", " "))
        badge_a = page.locator(f"[data-testid=apikey-rate-{ids['A']}]")
        cls_a = badge_a.get_attribute("class") or ""
        check("UI：Key A 成功率 80% → badge-amber", "badge-amber" in cls_a and "成功率 80%" in badge_a.inner_text(), f"cls={cls_a} text={badge_a.inner_text()}")

        cell_b = page.locator(f"[data-testid=apikey-usage-{ids['B']}]")
        check("UI：Key B 显示「4 次」", "4 次" in cell_b.inner_text(), cell_b.inner_text().replace("\n", " "))
        badge_b = page.locator(f"[data-testid=apikey-rate-{ids['B']}]")
        cls_b = badge_b.get_attribute("class") or ""
        check("UI：Key B 成功率 50% → badge-red", "badge-red" in cls_b and "成功率 50%" in badge_b.inner_text(), f"cls={cls_b} text={badge_b.inner_text()}")

        # Key C 零调用：无按钮、显示「0 次」
        check("UI：Key C 无统计按钮", page.locator(f"[data-testid=apikey-usage-{ids['C']}]").count() == 0)
        row_c = page.locator(f"table.tbl tbody tr", has_text=names["C"]).first
        check("UI：Key C 行显示「0 次」", "0 次" in row_c.inner_text(), row_c.inner_text().replace("\n", " | ")[:80])

        # 展开 Key A 的 7 天趋势
        cell_a.click()
        page.wait_for_selector(f"[data-testid=apikey-usage-row-{ids['A']}]", timeout=10000)
        panel = page.locator(f"[data-testid=apikey-usage-row-{ids['A']}]")
        ptext = panel.inner_text()
        check("UI：展开行出现（成功 8/失败 1/限流 1/共 10 次）",
              "成功" in ptext and "8" in ptext and "失败" in ptext and "1" in ptext and "限流" in ptext and "10" in ptext, ptext.replace("\n", " | ")[:100])
        check("UI：展开行含首次调用时间", "首次调用" in ptext, ptext.replace("\n", " ")[:60])
        spark = page.locator(f"[data-testid=apikey-trend-{ids['A']}]")
        check("UI：SVG 迷你柱状图渲染（7 根柱）", spark.count() == 1 and spark.locator("rect").count() == 7,
              f"rect={spark.locator('rect').count() if spark.count() else 0}")
        check("UI：展开后 aria-expanded=true", cell_a.get_attribute("aria-expanded") == "true")
        cell_a.click()
        page.wait_for_selector(f"[data-testid=apikey-usage-row-{ids['A']}]", state="detached", timeout=10000)
        check("UI：再点收起", page.locator(f"[data-testid=apikey-usage-row-{ids['A']}]").count() == 0)

        # 最近使用排序开关共存
        sort_btn = page.locator("th button[aria-pressed]")
        check("UI：「最近使用」排序开关仍存在", sort_btn.count() == 1)
        sort_btn.click()
        page.wait_for_timeout(300)
        check("UI：排序开关切换正常", sort_btn.get_attribute("aria-pressed") == "true")
        sort_btn.click()

        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 4. 清理 ============
    for t in ("A", "B", "C"):
        code, _ = api(f"/api/apikeys/{ids[t]}", "DELETE", token=token)
        check(f"清理 Key「{t}」", code in (200, 204), f"code={code}")
    if flow_id:
        code, _ = api(f"/api/flows/{flow_id}", "DELETE", token=token)
        check("清理临时流程", code in (200, 204), f"code={code}")
    if ds_id:
        code, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        check("清理临时数据源", code in (200, 204), f"code={code}")
    if os.path.exists(ext_db):
        os.remove(ext_db)

    print(f"\n===== Run24-C API Key 调用量统计冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
