#!/usr/bin/env python3
"""Run24-B E2E 冒烟：通知中心按类型筛选（全部 / 未读 / 定时任务失败 / 运行失败 / API Key 预警）

覆盖：
1) 预置 9 条三类通知（每类 3 条：1 未读 + 2 已读；Key 预警全已读）直写元数据库；
2) 开抽屉默认「全部」tab：9 条条目，列表请求不带 kind/unread_only；
3) 五档 tab 依次切换：各类型 tab 只显示该类型子集（请求带 kind=…）、未读 tab
   只显示未读（unread_only=1）、类型 tab 显示该类型未读角标（后端 unread-count?kind=）；
4) 分页重置：补种 55 条定时失败 → 类型 tab 首屏 50 + 加载更早 → 翻页 58 条 →
   切走再切回回到首屏 50（游标分页重置）；
5) SSE 类型匹配插入：定时失败 tab 上触发运行失败（kind 不匹配 → 不插入）、
   触发定时任务失败（匹配 → 顶部即时插入）；切到运行失败 tab 重新拉取可见新通知；
6) 类型 tab 内点「标为已读」→ 条目保留但转已读、该类型角标减一；
7) API 侧复核：kind 筛选 + kind&unread_only 叠加 + 非法 kind 400；
8) 全程 0 JS error；结束清理（删冒烟通知 + SSE 资源）。

用法:
  python3 scripts/e2e_run24b_notif_kind.py [base_url] [api_url] [meta_db]
前置: 后端（DATASAIL_DATABASE_URL=该 meta_db，独立端口）+ 前端 dev server
      （--host 127.0.0.1，VITE_PROXY_TARGET 指向该后端）已启动。
注意: 请使用本次运行前刚启动的后端——SSE 环形缓冲会向新页面回放最近事件，
      若复用旧后端，上一次运行的 notification.created 会作为「幽灵通知」
      被前端即时插入（计数虚增）。重启后端即清空缓冲。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5300"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8050"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run24b.db"

TITLE_PREFIX = "Run24B冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "") -> tuple[int, Any]:
    """返回 (status, json)。HTTPError 空响应体（连接中断）时 body 为 None。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=90) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        body = e.read()
        if not body:
            print(f"  WARN api({path}) HTTP {e.code} 空响应体（连接被服务端中断？）")
            return e.code, None
        return e.code, json.loads(body)


def api_login() -> str:
    """登录拿 token；对本地偶发连接中断做一次重试（服务端登录接口本身稳定）。"""
    for attempt in (1, 2):
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        if st == 200 and isinstance(login, dict) and login.get("access_token"):
            return login["access_token"]
        print(f"  WARN 登录失败 attempt={attempt} st={st} body={str(login)[:100]}")
        time.sleep(2)
    raise SystemExit(f"登录接口异常: st={st} body={login}")


def seed_notifications(meta_db: str) -> int:
    """直写 9 条冒烟通知：三类各 3 条（1 未读 + 2 已读；Key 预警全已读）。返回行数。"""
    conn = sqlite3.connect(meta_db, timeout=10)
    try:
        conn.execute("DELETE FROM notifications WHERE title LIKE ?", ("%Run24B冒烟%",))
        admin_id = conn.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        rows = [
            # (kind, title, read_at, created_at_offset_minutes)
            ("schedule_failed", "Run24B冒烟-定时-未读", None, 1),
            ("schedule_failed", "Run24B冒烟-定时-已读1", now - timedelta(minutes=10), 30),
            ("schedule_failed", "Run24B冒烟-定时-已读2", now - timedelta(minutes=10), 31),
            ("run_failed", "Run24B冒烟-运行-未读", None, 2),
            ("run_failed", "Run24B冒烟-运行-已读1", now - timedelta(minutes=10), 32),
            ("run_failed", "Run24B冒烟-运行-已读2", now - timedelta(minutes=10), 33),
            ("key_expiring", "Run24B冒烟-Key-已读1", now - timedelta(minutes=10), 40),
            ("key_expiring", "Run24B冒烟-Key-已读2", now - timedelta(minutes=10), 41),
            ("key_expiring", "Run24B冒烟-Key-已读3", now - timedelta(minutes=10), 42),
        ]
        for kind, title, read_at, off in rows:
            conn.execute(
                "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (admin_id, kind, title, "Run24-B 冒烟数据", None, None,
                 read_at.strftime("%Y-%m-%d %H:%M:%S.%f") if read_at else None,
                 (now - timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S.%f")),
            )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def seed_more_schedule_failed(meta_db: str, n: int) -> None:
    """补种 n 条已读的定时失败（分页测试用）。"""
    conn = sqlite3.connect(meta_db, timeout=10)
    try:
        admin_id = conn.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for i in range(1, n + 1):
            conn.execute(
                "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (admin_id, "schedule_failed", f"Run24B冒烟-分页-{i:02d}", "Run24-B 分页数据", None, None,
                 (now - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                 (now - timedelta(minutes=60 + i)).strftime("%Y-%m-%d %H:%M:%S.%f")),
            )
        conn.commit()
    finally:
        conn.close()


def cleanup_notifications(meta_db: str) -> int:
    conn = sqlite3.connect(meta_db, timeout=10)
    try:
        cur = conn.execute("DELETE FROM notifications WHERE title LIKE ?", ("%Run24B冒烟%",))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def failing_dsl() -> dict:
    """必败 DSL：sql_source 未配置数据源 → 执行即失败。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    n_seeded = seed_notifications(META_DB)
    check(f"预置 9 条三类通知直写元库（{n_seeded} 条）", n_seeded == 9, f"n={n_seeded}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        notif_reqs: list[str] = []  # 列表请求 URL（排除 unread-count）

        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("request", lambda r: notif_reqs.append(r.url)
                if "/api/notifications" in r.url and "unread-count" not in r.url else None)

        # 登录
        page.goto(BASE + "/#/login", timeout=120000)
        page.wait_for_selector("input[type=password]", timeout=60000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_function("location.hash === '#/dashboard'", timeout=240000)
        page.wait_for_timeout(800)

        # 铃铛红点 = 2（定时-未读 + 运行-未读）
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-badge]')?.textContent === '2'",
            timeout=15000,
        )
        check("铃铛未读红点 = 2", True)

        # ---- Phase A：五档 tab 与角标 ----
        notif_reqs.clear()  # 开抽屉前清空：抽屉打开的列表请求即「全部」tab 首请求
        page.click("[data-testid=notification-bell]")
        page.wait_for_selector("[data-testid=notification-drawer]", timeout=15000)
        check("抽屉出现五档 tab（全部/未读/定时任务失败/运行失败/API Key 预警）",
              page.locator("[data-testid=notification-tab-all]").count() == 1
              and page.locator("[data-testid=notification-tab-unread]").count() == 1
              and page.locator("[data-testid=notification-tab-schedule_failed]").count() == 1
              and page.locator("[data-testid=notification-tab-run_failed]").count() == 1
              and page.locator("[data-testid=notification-tab-key_expiring]").count() == 1)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 9", timeout=15000)
        check("默认「全部」tab 显示 9 条", True)
        check("「全部」tab 列表请求不带 kind/unread_only",
              bool(notif_reqs) and all("kind=" not in u and "unread_only" not in u for u in notif_reqs),
              notif_reqs[-1] if notif_reqs else "no req")

        # 未读 tab：2 条 + unread_only=1 + 徽标 2
        notif_reqs.clear()
        page.click("[data-testid=notification-tab-unread]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 2", timeout=15000)
        check("「未读」tab 仅显示 2 条", True)
        check("「未读」tab 列表请求带 unread_only=1", bool(notif_reqs) and "unread_only=1" in notif_reqs[-1],
              notif_reqs[-1] if notif_reqs else "no req")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-unread-badge]')?.textContent === '2'",
            timeout=10000,
        )
        check("未读 tab 徽标 = 2", True)

        # 定时任务失败 tab：3 条 + kind=schedule_failed + 角标 1 + 已读/未读混合
        notif_reqs.clear()
        page.click("[data-testid=notification-tab-schedule_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=15000)
        check("「定时任务失败」tab 仅显示 3 条", True)
        check("「定时任务失败」tab 请求带 kind=schedule_failed",
              bool(notif_reqs) and "kind=schedule_failed" in notif_reqs[-1] and "unread_only" not in notif_reqs[-1],
              notif_reqs[-1] if notif_reqs else "no req")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-schedule_failed-badge]')?.textContent === '1'",
            timeout=10000,
        )
        check("定时任务失败 tab 角标 = 1", True)
        titles = page.locator("[data-testid=notification-item]").all_inner_texts()
        check("类型 tab 内容全为该类型（标题含「定时」）", all("定时" in t for t in titles), str(titles)[:80])
        check("类型 tab 已读/未读混合（1 未读 + 2 已读）",
              page.locator("[data-testid=notification-item][data-read=false]").count() == 1
              and page.locator("[data-testid=notification-item][data-read=true]").count() == 2)

        # 运行失败 tab：3 条 + kind=run_failed + 角标 1
        notif_reqs.clear()
        page.click("[data-testid=notification-tab-run_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=15000)
        check("「运行失败」tab 仅显示 3 条", True)
        check("「运行失败」tab 请求带 kind=run_failed",
              bool(notif_reqs) and "kind=run_failed" in notif_reqs[-1], notif_reqs[-1] if notif_reqs else "no req")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-run_failed-badge]')?.textContent === '1'",
            timeout=10000,
        )
        check("运行失败 tab 角标 = 1", True)

        # API Key 预警 tab：3 条 + kind=key_expiring + 无角标（0 未读）
        notif_reqs.clear()
        page.click("[data-testid=notification-tab-key_expiring]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=15000)
        check("「API Key 预警」tab 仅显示 3 条", True)
        check("「API Key 预警」tab 请求带 kind=key_expiring",
              bool(notif_reqs) and "kind=key_expiring" in notif_reqs[-1],
              notif_reqs[-1] if notif_reqs else "no req")
        page.wait_for_timeout(500)
        check("Key 预警 tab 无角标（0 未读）",
              page.locator("[data-testid=notification-tab-key_expiring-badge]").count() == 0)

        # API 侧复核：kind 筛选 + 叠加 + 非法 400
        token = api_login()
        _, only_rf = api("/api/notifications?kind=run_failed", token=token)
        check("API 复核：kind=run_failed 仅 3 条", len(only_rf["items"]) == 3)
        _, stack = api("/api/notifications?kind=run_failed&unread_only=1", token=token)
        check("API 复核：kind+unread 叠加 = 1 条（未读且该类型）", len(stack["items"]) == 1)
        st_bad, _ = api("/api/notifications?kind=bogus", token=token)
        st_bad2, _ = api("/api/notifications/unread-count?kind=bogus", token=token)
        check("API 复核：非法 kind → 400（列表/未读数）", st_bad == 400 and st_bad2 == 400,
              f"{st_bad}/{st_bad2}")
        _, cnt_sf = api("/api/notifications/unread-count?kind=schedule_failed", token=token)
        check("API 复核：未读数按类型计数（schedule_failed=1）", cnt_sf["count"] == 1)

        # ---- Phase B：分页重置（补种 55 条定时失败 → 该类共 58 条）----
        seed_more_schedule_failed(META_DB, 55)
        check("补种 55 条已读定时失败（该类共 58 条）", True)
        notif_reqs.clear()
        page.click("[data-testid=notification-tab-schedule_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 50", timeout=15000)
        check("类型 tab 首屏 50 条（58 条中最新一页）", True)
        check("「加载更早」按钮出现",
              page.locator("[data-testid=notification-load-more]").count() == 1)
        page.click("[data-testid=notification-load-more]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 58", timeout=15000)
        check("加载更早后 58 条 + 已显示全部",
              page.locator("[data-testid=notification-item]").count() == 58
              and page.locator("[data-testid=notification-end]").count() == 1)
        # 切走再切回 → 回到首屏 50（游标分页重置）
        page.click("[data-testid=notification-tab-run_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=15000)
        page.click("[data-testid=notification-tab-schedule_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 50", timeout=15000)
        check("切走再切回类型 tab → 回到首屏 50 条（分页重置）", True)
        check("重置后「加载更早」再次出现",
              page.locator("[data-testid=notification-load-more]").count() == 1)

        # ---- Phase C：SSE 类型匹配插入（当前在定时失败 tab，50 条）----
        stamp = str(int(time.time()))
        # 资源 A：必败流程 + 定时任务（无重试）→ 触发 schedule_failed
        flow_a_name = f"Run24B冒烟-SSE流程A-{stamp}"
        _, f = api("/api/flows", "POST", {"name": flow_a_name, "description": "", "dsl": failing_dsl()}, token)
        flow_a = f["id"]
        api(f"/api/flows/{flow_a}/publish", "POST", token=token)
        sched_name = f"Run24B冒烟-SSE任务A-{stamp}"
        _, sched = api("/api/schedules", "POST", {
            "name": sched_name, "flow_id": flow_a, "version": "v1", "cron": "0 9 * * *",
            "params": {}, "enabled": True, "max_retries": 0}, token)
        schedule_a = sched["id"]
        check("预置必败流程A + 定时任务A（无重试）", schedule_a > 0)

        # 先触发「不匹配」：开放端口失败（run_failed）→ 定时失败 tab 不插入
        flow_b_name = f"Run24B冒烟-SSE流程B-{stamp}"
        _, f2 = api("/api/flows", "POST", {"name": flow_b_name, "description": "", "dsl": failing_dsl()}, token)
        flow_b = f2["id"]
        api(f"/api/flows/{flow_b}/publish", "POST", token=token)
        _, key = api("/api/apikeys", "POST",
                     {"name": f"Run24B冒烟-Key-{stamp}", "flow_id": flow_b, "rate_limit_per_minute": 60}, token)
        raw_key = key["key"]
        st_open, _ = api(f"/api/open/{flow_b}/v1", "POST", {"city": "Beijing"}, token=raw_key)
        check("触发开放端口运行失败（run_failed）", st_open == 400, f"st={st_open}")
        # 角标更新证明 SSE 已到达（run_failed 角标 1→2）
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-run_failed-badge]')?.textContent === '2'",
            timeout=20000,
        )
        check("SSE 到达：运行失败角标 1→2", True)
        page.wait_for_timeout(800)
        check("kind 不匹配 → 定时失败 tab 不插入（仍 50 条）",
              page.locator("[data-testid=notification-item]").count() == 50,
              f"n={page.locator('[data-testid=notification-item]').count()}")

        # 再触发「匹配」：定时任务失败 → 定时失败 tab 顶部即时插入
        st_run, rr = api(f"/api/schedules/{schedule_a}/run", "POST", token=token)
        check("触发定时任务运行失败（ok=false）", st_run == 200 and rr.get("ok") is False,
              str(rr.get("error", ""))[:60])
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 51",
            timeout=20000)
        check("SSE 匹配：定时失败 tab 顶部即时插入 1 条（51 条，未刷新）", True)
        first_item = page.locator("[data-testid=notification-item]").first
        check("插入条目标题为「定时任务…执行失败」", "执行失败" in first_item.inner_text(),
              first_item.inner_text()[:60])
        check("插入条目为未读样式（data-read=false）",
              first_item.get_attribute("data-read") == "false")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-schedule_failed-badge]')?.textContent === '2'",
            timeout=10000,
        )
        check("SSE 后定时失败角标 1→2", True)
        # 铃铛：2 预置未读 + 开放失败 + 定时失败 = 4
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-badge]')?.textContent === '4'",
            timeout=10000,
        )
        check("铃铛红点 2→4", True)

        # 切到运行失败 tab：重新拉取 → 4 条（3 预置 + 1 新开放失败），角标 2
        page.click("[data-testid=notification-tab-run_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 4", timeout=15000)
        first_item = page.locator("[data-testid=notification-item]").first
        check("切「运行失败」tab 重新拉取显示 4 条", True)
        check("最新一条为「开放端口运行失败」", "开放端口运行失败" in first_item.inner_text(),
              first_item.inner_text()[:60])

        # 未读 tab：4 条（2 预置未读 + 2 SSE 新通知）
        page.click("[data-testid=notification-tab-unread]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 4", timeout=15000)
        check("「未读」tab 共 4 条（2 预置 + 2 SSE）", True)
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-unread-badge]')?.textContent === '4'",
            timeout=10000,
        )
        check("未读 tab 徽标 = 4", True)

        # ---- Phase D：类型 tab 内标为已读（条目保留、角标减一）----
        page.click("[data-testid=notification-tab-run_failed]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 4", timeout=15000)
        first_item = page.locator("[data-testid=notification-item]").first
        check("已读前首条为未读（data-read=false）", first_item.get_attribute("data-read") == "false")
        page.click("[data-testid=notification-mark-read]")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-run_failed-badge]')?.textContent === '1'",
            timeout=10000,
        )
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-badge]')?.textContent === '3'",
            timeout=10000,
        )
        check("类型 tab 内标为已读 → 条目保留且转已读（仍 4 条）",
              page.locator("[data-testid=notification-item]").count() == 4
              and page.locator("[data-testid=notification-item]").first.get_attribute("data-read") == "true")
        check("运行失败角标 2→1、铃铛红点 3", True)

        # SSE 资源清理：删任务 + 删流程（软删 → permanent 级联清运行）
        api(f"/api/schedules/{schedule_a}", "DELETE", token=token)
        api(f"/api/flows/{flow_a}", "DELETE", token=token)
        api(f"/api/flows/{flow_a}/permanent", "DELETE", token=token)
        api(f"/api/flows/{flow_b}", "DELETE", token=token)
        api(f"/api/flows/{flow_b}/permanent", "DELETE", token=token)
        check("SSE 资源清理：定时任务 + 两个流程已删除", True)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0,
              str(js_errors + page_errors)[:200])
        browser.close()

    # 清理：删除冒烟通知（9 直写 + 55 分页 + 2 SSE = 66）
    removed = cleanup_notifications(META_DB)
    check("清理：冒烟通知已删除（9 + 55 + 2 = 66）", removed == 66, f"removed={removed}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
