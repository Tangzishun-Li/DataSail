#!/usr/bin/env python3
"""Run 20 E2E 冒烟：S2 运行详情抽屉（单次调用请求/响应/耗时，监控增强）

覆盖：
1) 预置流程 + 发布 + 开放调用（含敏感参数 password/user_token）→ 监控页「最近运行」出现该流程；
2) 点击行 → 右侧详情抽屉：脱敏参数 JSON（敏感键 ******）、普通键原文、响应预览表格、
   耗时/状态徽标；敏感值（hunter2）绝不出现；
3) Esc 与遮罩点击均可关闭抽屉；
4) 历史数据（直接 SQLite 插入无快照字段的旧记录）→ 抽屉显示「该版本未记录详情」空态；
5) 无参试运行行 → 抽屉显示「无参数」+ 来源徽标「试运行」；
6) 流程编辑页「调用记录」弹窗行点击同样打开抽屉；
7) 全程 0 JS 错误；结束清理：删除临时流程/Key/数据源/运行记录。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_s2.py [base_url] [api_url] [meta_db]
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5191"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8025"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/s2_smoke.db"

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
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def seed():
    """数据源 + 主流程（城市过滤查询）+ 常量流程；发布 + Key。返回 (token, flow_id, flow_name, const_flow_id, api_key)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"S2冒烟-{stamp}"
    const_name = f"S2常量-{stamp}"
    # 清理旧残留（前缀匹配，覆盖此前崩溃运行留下的孤儿）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith(("S2冒烟-", "S2常量-")):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "S2冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("S2冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    # 演示数据源
    db_path = os.path.join("/tmp", f"datasail_e2e_s2_{stamp}.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS orders (city TEXT, amount REAL);"
        " DELETE FROM orders;"
        " INSERT INTO orders VALUES ('east', 100), ('east', 200), ('west', 50);"
    )
    conn.commit()
    conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "S2冒烟库", "db_type": "sqlite", "options": {"path": db_path}}, token)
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
    _, k = api("/api/apikeys", "POST", {"name": "S2冒烟Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
    # 常量流程（无参运行 → 抽屉参数区「无参数」+ 来源徽标「试运行」）
    const_dsl = {
        "nodes": [
            {"id": "c1", "type": "constant", "label": "常量", "config": {"rows": [{"a": 1}, {"a": 2}]}},
            {"id": "c2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "c2"}],
    }
    _, cf = api("/api/flows", "POST", {"name": const_name, "description": "", "dsl": const_dsl}, token)
    const_flow_id = cf["id"]
    return token, flow_id, flow_name, const_flow_id, const_name, k["key"]


def insert_old_run(flow_id: int) -> int:
    """直接 SQLite 插入一条「快照功能上线前」的旧运行记录（无 request_params_masked/output_preview），返回其 id。"""
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count, params_keys, error, cancel_requested, created_at)"
            " VALUES (?, 'v1', 'open', 'ok', 12, 1, ?, '', 0, datetime('now'))",
            (flow_id, json.dumps(["city"])),
        )
        conn.commit()
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def main():
    token, flow_id, flow_name, const_flow_id, const_name, api_key = seed()
    check("预置流程并发布 v1", bool(flow_id), f"flow_id={flow_id}")

    # 3 次开放调用：最后 1 次带敏感参数（password / user_token）
    st, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "east"}, key=api_key)
    check("开放调用 city=east", st == 200, f"status={st}")
    st, _ = api(f"/api/open/{flow_id}/v1", "POST", {"city": "west"}, key=api_key)
    check("开放调用 city=west", st == 200, f"status={st}")
    st, _ = api(
        f"/api/open/{flow_id}/v1",
        "POST",
        {"city": "east", "password": "hunter2", "user_token": "tok-abc-123"},
        key=api_key,
    )
    check("开放调用（敏感参数）", st == 200, f"status={st}")
    st, _ = api(f"/api/flows/{const_flow_id}/debug-run", "POST", {"params": {}}, token=token)
    check("常量流程无参试运行", st == 200, f"status={st}")

    # 快照详情 API 校验（敏感值不落快照）
    _, runs = api("/api/runs?limit=20", token=token)
    mine = [x for x in runs["items"] if x["flow_id"] == flow_id]
    sensitive_id = max(x["id"] for x in mine)
    detail = api(f"/api/runs/{sensitive_id}", token=token)[1]
    check(
        "详情 API：敏感键脱敏、普通键原文",
        detail["request_params_masked"]["password"] == "******"
        and detail["request_params_masked"]["user_token"] == "******"
        and detail["request_params_masked"]["city"] == "east"
        and detail["has_detail"] is True,
        str(detail["request_params_masked"]),
    )
    check("详情 API：输出预览 total=2", detail["output_preview"]["total"] == 2 and len(detail["output_preview"]["records"]) == 2)

    # 旧数据（无快照字段）→ has_detail=false
    old_id = insert_old_run(flow_id)
    old_detail = api(f"/api/runs/{old_id}", token=token)[1]
    check(
        "旧数据：has_detail=false 且快照字段为 null",
        old_detail["has_detail"] is False and old_detail["request_params_masked"] is None and old_detail["output_preview"] is None,
    )

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # 登录
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(1200)
        check("登录成功", "/flows" in page.url or "流程" in page.content())

        # ===== 监控页：最近运行 → 点行 → 详情抽屉 =====
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector("h1:has-text('运行监控')", timeout=10000)
        page.wait_for_selector("[data-testid='recent-runs']", timeout=10000)
        page.wait_for_timeout(1000)
        recent = page.locator("[data-testid='recent-runs']")
        check("最近运行卡片出现", recent.is_visible())
        check("最近运行含该流程名", flow_name in recent.inner_text())

        rows = recent.locator("tbody tr")
        n = rows.count()
        check("最近运行列表有行", n >= 4, f"rows={n}")
        # 找该流程的行（flow_name 单元格）：旧记录在最前（id 最大），敏感调用紧随其后
        flow_rows = [i for i in range(n) if rows.nth(i).inner_text().find(flow_name) >= 0]
        check("找到该流程的运行行", len(flow_rows) >= 2, f"idx={flow_rows}")
        old_row_idx, sens_row_idx = flow_rows[0], flow_rows[1]

        # 旧数据行 → 「该版本未记录详情」
        rows.nth(old_row_idx).click()
        drawer = page.locator("[data-testid='run-detail-drawer']")
        drawer.wait_for(state="visible", timeout=8000)
        drawer.get_by_text("该版本未记录详情", exact=False).wait_for(state="visible", timeout=8000)
        check("旧数据行点击打开抽屉", drawer.is_visible())
        check("旧数据空态：该版本未记录详情", "该版本未记录详情" in drawer.inner_text())
        page.keyboard.press("Escape")
        drawer.wait_for(state="hidden", timeout=5000)
        page.wait_for_timeout(400)
        check("Esc 关闭抽屉", drawer.count() == 0)

        # 敏感调用行 → 脱敏参数 / 响应预览 / 耗时 / 状态
        rows.nth(sens_row_idx).click()
        drawer.wait_for(state="visible", timeout=8000)
        drawer.get_by_text("******", exact=False).wait_for(state="visible", timeout=8000)
        dtext = drawer.inner_text()
        check("敏感行点击打开抽屉", drawer.is_visible())
        check("敏感键显示 ******", "******" in dtext)
        check("敏感值 hunter2 不出现", "hunter2" not in dtext and "tok-abc-123" not in dtext)
        check("普通键原文 city=east", "east" in dtext)
        check("响应预览表格渲染", "响应预览" in dtext and "amount" in dtext and "100" in dtext)
        check("耗时/状态徽标", "耗时：" in dtext and "成功" in dtext)
        page.screenshot(path="/tmp/s2-drawer.png", full_page=False)

        # 遮罩点击关闭
        page.mouse.click(60, 450)
        drawer.wait_for(state="hidden", timeout=5000)
        page.wait_for_timeout(400)
        check("遮罩点击关闭抽屉", drawer.count() == 0)

        # 无参试运行行 → 「无参数」 + 来源徽标「试运行」
        const_rows = [i for i in range(n) if rows.nth(i).inner_text().find(const_name) >= 0]
        if const_rows:
            rows.nth(const_rows[0]).click()
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("无参数", exact=False).wait_for(state="visible", timeout=8000)
            dtext3 = drawer.inner_text()
            check("无参运行抽屉：无参数 + 试运行徽标", "无参数" in dtext3 and "试运行" in dtext3, dtext3[:120].replace("\n", " "))
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(400)
        else:
            check("无参运行抽屉：无参数 + 试运行徽标", False, "未找到常量流程行")

        # ===== 流程编辑页「调用记录」弹窗 → 点行 → 抽屉 =====
        page.goto(BASE + f"/#/flows/{flow_id}")
        page.wait_for_timeout(1800)
        page.click("text=调用记录")
        page.wait_for_selector("text=最近 50 次", timeout=10000)
        page.wait_for_timeout(800)
        modal_rows = page.locator(".ds-modal-in tbody tr")
        m = modal_rows.count()
        check("调用记录弹窗有行", m >= 2, f"rows={m}")
        modal_rows.nth(1).click()  # 旧记录之上的一条 = 敏感调用
        drawer.wait_for(state="visible", timeout=8000)
        drawer.get_by_text("******", exact=False).wait_for(state="visible", timeout=8000)
        dtext2 = drawer.inner_text()
        check("调用记录行点击打开抽屉", drawer.is_visible())
        check("抽屉内敏感键 ****** 且无原文", "******" in dtext2 and "hunter2" not in dtext2)
        page.keyboard.press("Escape")
        drawer.wait_for(state="hidden", timeout=5000)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:300])
        browser.close()

    # 清理：删 Key / 流程 / 运行记录 / 数据源
    _, keys = api("/api/apikeys", token=token)
    for k in keys:
        if k["name"].startswith("S2冒烟"):
            api(f"/api/apikeys/{k['id']}", "DELETE", token=token)
    for fid in (flow_id, const_flow_id):
        api(f"/api/flows/{fid}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "S2冒烟库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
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

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
