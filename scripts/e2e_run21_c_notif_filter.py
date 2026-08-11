#!/usr/bin/env python3
"""Run21-C E2E 冒烟：通知中心「全部 / 未读」筛选 tab

覆盖：
1) 预置 3 条通知（2 已读 + 1 未读，直写元数据库 notifications 表）；
2) 开抽屉默认「全部」tab：3 条条目，列表请求不带 unread_only；
3) 切「未读」tab：仅 1 条（请求带 unread_only=1），tab 未读徽标 = 1，
   条目未读样式（data-read=false）；
4) 未读 tab 内点「标为已读」→ 条目即时移除 → 空态文案「没有未读通知」；
5) 回「全部」tab：3 条条目，其中 1 条已读（data-read=true）；
6) API 侧复核：unread_only=1 列表为空、unread-count=0；
7) 全程 0 JS error；结束清理（删除 3 条冒烟通知）。

用法:
  python3 scripts/e2e_run21_c_notif_filter.py [base_url] [api_url] [meta_db]
前置: 后端（DATASAIL_DATABASE_URL=该 meta_db，独立端口）+ 前端 dev server
      （--host 127.0.0.1，VITE_PROXY_TARGET 指向该后端）已启动。
注意: 请使用本次运行前刚启动的后端——SSE 环形缓冲会向新页面回放最近事件，
      若复用旧后端，上一次运行的 notification.created 会作为「幽灵通知」
      被前端即时插入（未读 tab 计数虚增）。重启后端即清空缓冲。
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

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5303"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8038"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run21c.db"

TITLE_PREFIX = "Run21C冒烟"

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
        with urllib.request.urlopen(req, data=data, timeout=90) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def seed_notifications(meta_db: str):
    """直写 3 条冒烟通知：2 已读 + 1 未读（新 → 旧：未读最新）。返回通知 id 列表。"""
    conn = sqlite3.connect(meta_db, timeout=10)
    try:
        conn.execute("DELETE FROM notifications WHERE title LIKE ?", ("%Run21C%",))
        admin_id = conn.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        rows = [
            # (title, read_at, created_at)
            (f"{TITLE_PREFIX}-未读", None, now - timedelta(minutes=1)),
            (f"{TITLE_PREFIX}-已读1", now - timedelta(minutes=10), now - timedelta(minutes=30)),
            (f"{TITLE_PREFIX}-已读2", now - timedelta(minutes=10), now - timedelta(minutes=31)),
        ]
        ids = []
        for title, read_at, created_at in rows:
            cur = conn.execute(
                "INSERT INTO notifications (user_id, kind, title, body, flow_id, schedule_id, read_at, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (admin_id, "run_failed", title, "Run21-C 冒烟数据", None, None,
                 read_at.strftime("%Y-%m-%d %H:%M:%S.%f") if read_at else None,
                 created_at.strftime("%Y-%m-%d %H:%M:%S.%f")),
            )
            ids.append(cur.lastrowid)
        conn.commit()
        return ids
    finally:
        conn.close()


def cleanup_notifications(meta_db: str):
    conn = sqlite3.connect(meta_db, timeout=10)
    try:
        cur = conn.execute("DELETE FROM notifications WHERE title LIKE ?", ("%Run21C%",))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    seed_notifications(META_DB)
    check("预置 3 条通知（2 已读 + 1 未读，直写元库）", True)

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

        # 铃铛红点 = 1（未读）
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-badge]')?.textContent === '1'",
            timeout=15000,
        )
        check("铃铛未读红点 = 1", True)

        # 开抽屉：默认「全部」tab → 3 条
        page.click("[data-testid=notification-bell]")
        page.wait_for_selector("[data-testid=notification-drawer]", timeout=15000)
        check("抽屉打开且出现「全部 / 未读」两个 tab",
              page.locator("[data-testid=notification-tab-all]").count() == 1
              and page.locator("[data-testid=notification-tab-unread]").count() == 1)
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=15000)
        check("默认「全部」tab 显示 3 条", True)
        check("「全部」tab 列表请求不带 unread_only",
              bool(notif_reqs) and all("unread_only" not in u for u in notif_reqs),
              notif_reqs[-1] if notif_reqs else "no req")

        # 切「未读」tab → 仅 1 条 + 请求带 unread_only=1 + 徽标 1
        page.click("[data-testid=notification-tab-unread]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 1", timeout=15000)
        check("切「未读」tab 仅显示 1 条", True)
        check("「未读」tab 列表请求带 unread_only=1",
              any("unread_only=1" in u for u in notif_reqs),
              notif_reqs[-1] if notif_reqs else "no req")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-unread-badge]')?.textContent === '1'",
            timeout=10000,
        )
        check("未读 tab 徽标 = 1", True)
        item = page.locator("[data-testid=notification-item]").first
        check("未读 tab 条目为未读样式（data-read=false）",
              item.get_attribute("data-read") == "false")
        check("未读 tab 条目标题正确", TITLE_PREFIX + "-未读" in item.inner_text())

        # 未读 tab 内点「标为已读」→ 条目即时移除 → 空态文案
        page.click("[data-testid=notification-mark-read]")
        page.wait_for_function(
            "() => document.body.innerText.includes('没有未读通知')", timeout=10000)
        check("标为已读后条目移除，空态显示「没有未读通知」", True)
        check("空态后列表条目数为 0",
              page.locator("[data-testid=notification-item]").count() == 0)

        # 回「全部」tab → 3 条，其中 1 条已读
        page.click("[data-testid=notification-tab-all]")
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 3", timeout=15000)
        check("回「全部」tab 重新显示 3 条", True)
        reads = page.locator("[data-testid=notification-item][data-read=true]")
        # 唯一未读已在前一步标为已读 → 3 条全部已读（2 条预置已读 + 1 条本次已读）
        check("「全部」tab 中 3 条均为已读（data-read=true）", reads.count() == 3, f"read={reads.count()}")

        # API 侧复核
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        _, unread = api("/api/notifications?unread_only=1", token=token)
        _, cnt = api("/api/notifications/unread-count", token=token)
        check("API 复核：unread_only=1 列表为空", unread["items"] == [])
        check("API 复核：unread-count = 0", cnt["count"] == 0)

        # ---- SSE 新通知即时插入（未读 tab）----
        # 预置必败流程（sql_source 数据源未配置）→ 发布 v1 → 建定时任务（无重试）
        stamp = str(int(time.time()))
        flow_name = f"Run21C-SSE流程-{stamp}"
        dsl = {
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
        _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
        flow_id = f["id"]
        api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        sched_name = f"Run21C-SSE任务-{stamp}"
        _, sched = api("/api/schedules", "POST", {
            "name": sched_name, "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *",
            "params": {}, "enabled": True, "max_retries": 0}, token)
        schedule_id = sched["id"]
        check("预置必败流程 + 定时任务（无重试）", isinstance(schedule_id, int) and schedule_id > 0)

        # 未读 tab 空态（当前 0 条未读）
        page.click("[data-testid=notification-tab-unread]")
        page.wait_for_function(
            "() => document.body.innerText.includes('没有未读通知')", timeout=10000)
        check("SSE 前未读 tab 为空态「没有未读通知」", True)

        # 触发运行失败 → 通知创建 + SSE 推送（前端不刷新页面）
        st, rr = api(f"/api/schedules/{schedule_id}/run", "POST", token=token)
        check("触发定时任务运行失败（ok=false）", st == 200 and rr.get("ok") is False,
              str(rr.get("error", ""))[:60])
        page.wait_for_function(
            "document.querySelectorAll('[data-testid=notification-item]').length === 1",
            timeout=20000)
        check("SSE 新通知到达：未读 tab 顶部即时插入 1 条（未刷新）", True)
        sse_item = page.locator("[data-testid=notification-item]").first
        check("插入条目标题为「定时任务…执行失败」",
              "执行失败" in sse_item.inner_text() and sched_name.split("-")[0] in sse_item.inner_text(),
              sse_item.inner_text()[:60])
        check("插入条目为未读样式（data-read=false）",
              sse_item.get_attribute("data-read") == "false")
        page.wait_for_function(
            "() => document.querySelector('[data-testid=notification-tab-unread-badge]')?.textContent === '1'",
            timeout=10000)
        check("SSE 后未读徽标更新为 1", True)

        # SSE 资源清理：删任务 + 删流程（软删 → permanent 级联清运行）
        api(f"/api/schedules/{schedule_id}", "DELETE", token=token)
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        check("SSE 资源清理：定时任务 + 流程已删除", True)

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0,
              str(js_errors + page_errors)[:200])
        browser.close()

    # 清理：删除冒烟通知（3 条直写 + 1 条 SSE 定时任务失败通知）
    removed = cleanup_notifications(META_DB)
    check("清理：冒烟通知已删除（3 直写 + 1 SSE）", removed == 4, f"removed={removed}")

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
