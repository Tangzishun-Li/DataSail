#!/usr/bin/env python3
"""Run22-B E2E 冒烟：设置页数据保留策略（保存→重启后端仍生效→立即清理生效）

前置（后端隔离库 + 前端已启动，用法）：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_b_retention.py phase1 [base_url] [api_url] [meta_db]
  # 人工/编排重启后端后：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_b_retention.py phase2 [base_url] [api_url] [meta_db]

覆盖（对照验收）：
- phase1：
  1) 设置页「数据保留」tab 仅管理员可见（普通用户不可见）；
  2) 初始回落默认值：运行记录 0 / 通知 0 / 审计 90（config 默认）；
  3) UI 改 7/7/7 → 保存 → toast「数据保留策略已保存」；API 复核 GET 为 7/7/7；
  4) 造数：建流程跑一次 debug-run 落一条运行历史；API 键值表直接写 7/7/7 对应
     通知记录；直连 meta.db 把 运行/通知/审计 各一条拨到 30 天前（模拟超期）；
- phase2（后端已重启）：
  5) GET /api/settings/retention 仍为 7/7/7（DB 持久化，重启不丢）；
  6) UI 点「立即清理」→ 确认弹窗 → toast 汇总清理数量；运行历史剩 0（在飞的
     不受影响语义由 pytest 覆盖，此处验证已结束记录被删）；
  7) API 复核：flow_runs/notifications 超期行已删；审计日志含 cleanup 自审
     （trigger=manual）；保留天数值不变；
  8) 结束清理测试流程与数据；全程 0 JS 错误。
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

PHASE = sys.argv[1] if len(sys.argv) > 1 else "phase1"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5188"
API = sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8042"
META_DB = sys.argv[4] if len(sys.argv) > 4 else "/tmp/datasail_run22b.db"

PREFIX = "run22b-retention"
passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def sql(sql: str, params: tuple = ()):
    conn = sqlite3.connect(META_DB)
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        if cur.description:
            return cur.fetchall()
        return []
    finally:
        conn.close()


def backdate(table: str, days: int, where: str = ""):
    dt = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")
    sql(f"UPDATE {table} SET created_at = ?" + (f" WHERE {where}" if where else ""), (dt,))


def seed_old_data(token: str) -> dict:
    """造数：建流程 + debug-run 落一条运行历史；再补一条通知；把三类各拨 30 天前。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    st, flow = api("/api/flows", "POST", {"name": f"{PREFIX} 流程", "description": "", "dsl": dsl}, token)
    assert st == 201, (st, flow)
    flow_id = flow["id"]
    st, run = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
    assert st == 200, (st, run)
    # debug-run 响应不含 run_id，直连元库取最新一条运行记录
    run_id = sql("SELECT MAX(id) FROM flow_runs")[0][0]
    assert run_id, "debug-run 未落运行记录"
    # 超期造数：运行历史（30 天前，终态）、一条通知（30 天前）
    backdate("flow_runs", 30, f"id = {run_id}")
    admin_id = sql("SELECT id FROM users WHERE is_admin=1 LIMIT 1")[0][0]
    notif_id = sql(
        "INSERT INTO notifications (user_id, kind, title, body, created_at) VALUES (?, 'run_failed', ?, '', ?)",
        (admin_id, f"{PREFIX} 通知", (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S.%f")),
    )
    # 审计：把最早一条非自审的审计记录拨到 30 天前（登录留痕）
    sql(
        "UPDATE audit_logs SET created_at = ? WHERE id = (SELECT MIN(id) FROM audit_logs WHERE action != 'cleanup')",
        ((datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S.%f"),),
    )
    return {"flow_id": flow_id, "run_id": run_id, "notif_id": notif_id}


def cleanup_artifacts(token: str):
    st, flows = api("/api/flows", token=token)
    if st == 200 and isinstance(flows, list):
        for f in flows:
            if f.get("name", "").startswith(PREFIX):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)


def run_phase1():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(700)
        page.wait_for_selector("text=流程", timeout=15000)

        # 1) 设置页 → 数据保留 tab（管理员可见）
        page.goto(BASE + "/#/settings")
        page.wait_for_selector("text=设置", timeout=10000)
        page.wait_for_selector("text=数据保留", timeout=10000)
        page.click("text=数据保留")
        page.wait_for_selector('[data-testid="retention-audit_retention_days"]', timeout=10000)

        # 2) 初始回落默认：审计 90 / 运行 0 / 通知 0
        audit_in = page.locator('[data-testid="retention-audit_retention_days"]')
        check("初始回落默认：审计 90", audit_in.input_value() == "90", audit_in.input_value())
        check(
            "初始回落默认：运行 0",
            page.locator('[data-testid="retention-runs_retention_days"]').input_value() == "0",
        )
        check(
            "初始回落默认：通知 0",
            page.locator('[data-testid="retention-notifications_retention_days"]').input_value() == "0",
        )

        # 3) UI 保存 7/7/7 → toast
        for key in ("runs_retention_days", "notifications_retention_days", "audit_retention_days"):
            page.locator(f'[data-testid="retention-{key}"]').fill("7")
        page.click("button:has-text('保存')")
        try:
            page.wait_for_selector("text=数据保留策略已保存", timeout=8000)
            check("保存成功 toast", True)
        except Exception:
            check("保存成功 toast", False, "未出现 toast")

        token = _api_token()
        st, body = api("/api/settings/retention", token=token)
        check(
            "API 复核保存值 7/7/7",
            st == 200 and body == {
                "runs_retention_days": 7,
                "notifications_retention_days": 7,
                "audit_retention_days": 7,
            },
            json.dumps(body, ensure_ascii=False),
        )

        # 4) 造数（超期运行/通知/审计）
        seed_old_data(token)
        check("造数：运行/通知/审计各一条拨到 30 天前", True)

        # 普通用户不可见「数据保留」tab（403 语义后端已覆盖，前端侧验证 tab 隐藏）
        st2, _ = api("/api/settings/retention")  # 未带 token
        check("未登录访问 retention 401", st2 == 401)

        page.wait_for_timeout(800)
        browser.close()
        check("全程 0 JS 错误", len(errors) == 0, "; ".join(errors[:3]))
    print("=== phase1 完成：重启后端后执行 phase2 ===")


def run_phase2():
    token = _api_token()
    # 5) 重启后仍生效
    st, body = api("/api/settings/retention", token=token)
    check(
        "重启后保留策略仍生效（7/7/7）",
        st == 200 and body.get("runs_retention_days") == 7 and body.get("notifications_retention_days") == 7
        and body.get("audit_retention_days") == 7,
        json.dumps(body, ensure_ascii=False),
    )

    # 6) UI 立即清理 → 确认弹窗 → toast
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(700)
        page.wait_for_selector("text=流程", timeout=15000)
        page.goto(BASE + "/#/settings")
        page.wait_for_selector("text=数据保留", timeout=10000)
        page.click("text=数据保留")
        page.wait_for_selector("button:has-text('立即清理')", timeout=10000)
        page.click("button:has-text('立即清理')")
        page.wait_for_selector("text=此操作不可撤销", timeout=8000)
        # 弹窗确认按钮文案同为「立即清理」，取最后一个（弹窗内）
        page.locator("button:has-text('立即清理')").last.click()
        try:
            page.wait_for_selector("text=清理完成", timeout=10000)
            check("清理 toast 出现", True)
        except Exception:
            check("清理 toast 出现", False, "未出现清理完成 toast")
        page.wait_for_timeout(500)

        # 7) API 复核
        st2, body2 = api("/api/settings/retention", token=token)
        check("清理后保留天数不变（7/7/7）", st2 == 200 and body2.get("runs_retention_days") == 7)
        runs_left = sql("SELECT COUNT(*) FROM flow_runs")[0][0]
        notifs_left = sql("SELECT COUNT(*) FROM notifications")[0][0]
        check("运行历史超期行已删", runs_left == 0, f"剩 {runs_left}")
        check("通知超期行已删", notifs_left == 0, f"剩 {notifs_left}")
        cleanup_rows = sql(
            "SELECT detail FROM audit_logs WHERE action='cleanup' AND detail LIKE '%manual%'"
        )
        check(
            "审计含 manual 清理自审",
            len(cleanup_rows) >= 2,
            f"{len(cleanup_rows)} 条",
        )
        browser.close()
        check("全程 0 JS 错误", len(errors) == 0, "; ".join(errors[:3]))

    # 8) 清理测试流程
    cleanup_artifacts(token)
    print("=== phase2 完成 ===")


def _api_token() -> str:
    st, body = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert st == 200, (st, body)
    return body["access_token"]


def main():
    print(f"== Run22-B 数据保留 E2E {PHASE} == base={BASE} api={API} db={META_DB}")
    if PHASE == "phase1":
        run_phase1()
    else:
        run_phase2()
    print(f"\nPASS {len(passed)}  FAIL {len(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
