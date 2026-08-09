#!/usr/bin/env python3
"""Run 14 E2E 冒烟：D4 审计日志 逐项验证

覆盖：登录/登出/登录失败留痕 → 数据源（密码不落库）→ 流程 建/改/发/删 →
API Key（明文不落库）→ 定时任务（参数值不落库）→ 用户管理 → 管理员筛选/
分页 → 普通用户 403 → 前端审计日志页渲染 + 筛选。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"

from playwright.sync_api import sync_playwright

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def api_status(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> int:
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def audit(token: str, **params) -> dict:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    return api(f"/api/admin/audit-logs?{qs}" if qs else "/api/admin/audit-logs", token=token)


def main():
    # ---------- 前置：登录 + 专用测试资源 ----------
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e14_{int(time.time())}.db")
    open(tmp_db, "w").close()

    ds = api("/api/datasources", "POST", {
        "name": "E2E14 审计库", "db_type": "sqlite", "options": {"path": tmp_db},
        "password": "ds-e2e14-S3cret"}, token=token)
    DS_ID = ds["id"]

    flow_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": DS_ID, "sql": "SELECT 1 AS id, 'a' AS name", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    flow = api("/api/flows", "POST", {"name": "E2E14 审计流程", "dsl": flow_dsl}, token=token)
    FLOW_ID = flow["id"]
    api(f"/api/flows/{FLOW_ID}", "PUT", {"name": "E2E14 审计流程v2", "dsl": flow_dsl}, token=token)
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)
    key = api("/api/apikeys", "POST", {"name": "E2E14 Key", "flow_id": FLOW_ID, "rate_limit_per_minute": 60}, token=token)
    KEY_ID = key["id"]
    KEY_RAW = key["key"]
    api(f"/api/apikeys/{KEY_ID}?enabled=false", "PATCH", token=token)
    sched = api("/api/schedules", "POST", {
        "name": "E2E14 定时", "flow_id": FLOW_ID, "version": "v1", "cron": "0 9 * * *",
        "params": {"secret": "sched-e2e14-S3cret"}, "enabled": True}, token=token)
    SID = sched["id"]
    api(f"/api/schedules/{SID}", "PATCH", {"enabled": False}, token=token)
    # 幂等：用户名带时间戳，避免重复运行 409（用户不可删除，只能禁用）
    alice_name = f"alice14-{int(time.time())}"
    alice = api("/api/users", "POST", {"username": alice_name, "password": "alice-pass-1", "is_admin": False}, token=token)
    ALICE_ID = alice["id"]
    api(f"/api/users/{ALICE_ID}", "PATCH", {"password": "alice-pass-2", "is_active": False}, token=token)

    try:
        # ============ 1. 登录 / 登出 / 登录失败 ============
        logs = audit(token, resource="auth")["items"]
        check("登录成功留痕", any(i["action"] == "login" and i["username"] == "admin" for i in logs))
        api_status("/api/auth/login", "POST", {"username": "admin", "password": "wrong-e2e14-pw"})
        api_status("/api/auth/login", "POST", {"username": "ghost14", "password": "nope-nope"})
        logs = audit(token, action="login_failed")["items"]
        check("登录失败留痕（错误密码）", any(i["detail"].get("username") == "admin" and i["detail"].get("reason") == "bad_credentials" for i in logs))
        ghost = [i for i in logs if i["detail"].get("username") == "ghost14"]
        check("不存在的用户登录失败留痕且 user_id 为空", len(ghost) == 1 and ghost[0]["user_id"] is None)
        api_status("/api/auth/logout", "POST", token=token)
        logs = audit(token, action="logout")["items"]
        check("登出留痕", len(logs) >= 1 and logs[0]["username"] == "admin")
        blob = json.dumps(logs, ensure_ascii=False)
        check("登录失败日志不含密码明文", "wrong-e2e14-pw" not in blob and "nope-nope" not in blob)

        # ============ 2. 数据源 ============
        logs = audit(token, resource="datasource")["items"]
        check("数据源创建留痕", logs[0]["action"] == "create" and logs[0]["detail"]["name"] == "E2E14 审计库")
        check("数据源审计不含密码", "ds-e2e14-S3cret" not in json.dumps(logs, ensure_ascii=False))

        # ============ 3. 流程 建/改/发 ============
        logs = audit(token, resource="flow")["items"]
        actions = {i["action"] for i in logs}
        check("流程创建留痕", "create" in actions)
        check("流程编辑留痕（新名）", any(i["action"] == "update" and i["detail"]["name"] == "E2E14 审计流程v2" for i in logs))
        check("流程发布留痕（v1）", any(i["action"] == "publish" and i["detail"]["version"] == "v1" for i in logs))

        # ============ 4. API Key ============
        logs = audit(token, resource="api_key")["items"]
        check("API Key 创建/禁用留痕", [i["action"] for i in logs] == ["disable", "create"])
        check("API Key 明文不落审计", KEY_RAW not in json.dumps(logs, ensure_ascii=False))

        # ============ 5. 定时任务 ============
        logs = audit(token, resource="schedule")["items"]
        sched_create = next(i for i in logs if i["action"] == "create")
        sched_update = next(i for i in logs if i["action"] == "update")
        check("定时任务创建留痕（含 cron）", sched_create["detail"]["cron"] == "0 9 * * *")
        check("定时任务参数值不落审计", "sched-e2e14-S3cret" not in json.dumps(logs, ensure_ascii=False))
        check("定时任务变更留痕（字段名）", sched_update["detail"]["changed"] == ["enabled"])

        # ============ 6. 用户管理 ============
        logs = audit(token, resource="user")["items"]
        user_create = next(i for i in logs if i["action"] == "create")
        user_update = next(i for i in logs if i["action"] == "update")
        check("用户创建留痕", user_create["detail"]["username"] == alice_name)
        check("用户变更留痕（字段名）", user_update["detail"]["changed"] == ["password", "is_active"])
        blob = json.dumps(logs, ensure_ascii=False)
        check("用户密码不落审计", "alice-pass-1" not in blob and "alice-pass-2" not in blob)

        # ============ 7. 管理员筛选 / 分页 / 权限 ============
        p = audit(token, action="publish", resource="flow")
        check("按操作+资源筛选", len(p["items"]) == 1 and p["items"][0]["detail"]["version"] == "v1")
        p1 = audit(token, page=1, page_size=2)
        p2 = audit(token, page=2, page_size=2)
        check("分页返回 total", p1["total"] == p2["total"] and len(p1["items"]) == 2)
        check("分页不重叠且倒序", not ({i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]})
              and p1["items"][0]["id"] > p1["items"][1]["id"])

        check("禁用用户登录被拒（403）",
              api_status("/api/auth/login", "POST", {"username": alice_name, "password": "alice-pass-2"}) == 403)
        # 改回启用再登录
        api(f"/api/users/{ALICE_ID}", "PATCH", {"is_active": True}, token=token)
        t2 = api("/api/auth/login", "POST", {"username": alice_name, "password": "alice-pass-2"})["access_token"]
        check("普通用户访问审计接口 → 403", api_status("/api/admin/audit-logs", token=t2) == 403)
        check("未登录访问审计接口 → 401", api_status("/api/admin/audit-logs") == 401)
        # alice 登录后才有自己的留痕，此时按用户名筛选
        by_user = audit(token, user=alice_name)["items"]
        check("按用户名筛选", by_user and all(i["username"] == alice_name for i in by_user))

        # ============ 8. 删除留痕 ============
        api_status(f"/api/apikeys/{KEY_ID}", "DELETE", token=token)
        api_status(f"/api/schedules/{SID}", "DELETE", token=token)
        api_status(f"/api/datasources/{DS_ID}", "DELETE", token=token)
        api_status(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
        logs = audit(token, action="delete")["items"]
        check("删除全部留痕", {i["resource_type"] for i in logs} == {"api_key", "schedule", "datasource", "flow"})

        # ============ 9. 前端审计日志页 ============
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(BASE + "/#/login", wait_until="networkidle")
            page.fill('input[type="text"], input:not([type="password"])', "admin")
            page.fill('input[type="password"]', "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            check("管理员登录成功进入首页", True)
            # 管理员导航出现「审计日志」
            nav = page.text_content("header")
            check("管理员导航含「审计日志」入口", nav is not None and "审计日志" in nav)
            page.click("header >> text=审计日志")
            page.wait_for_selector("table.tbl tbody tr", timeout=10000)
            check("审计日志页表格渲染", True)
            row_count = page.locator("table.tbl tbody tr").count()
            check("表格有日志行", row_count >= 1)
            # 筛选：按操作「发布」筛选
            page.select_option("select.input >> nth=0", "publish")
            page.click("button:has-text('查询')")
            page.wait_for_timeout(800)
            rows = page.locator("table.tbl tbody tr")
            check("筛选后表格仍渲染", rows.count() >= 1)
            first_row = rows.first.text_content() or ""
            check("筛选结果含「发布」徽标", "发布" in first_row)
            # 详情列有内容
            check("详情列渲染字段", "name=" in first_row)
            # 普通用户看不到导航入口
            page.goto(BASE + "/#/login", wait_until="networkidle")
            page.fill('input[type="text"], input:not([type="password"])', alice_name)
            page.fill('input[type="password"]', "alice-pass-2")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            nav2 = page.text_content("header") or ""
            check("普通用户导航无「审计日志」入口", "审计日志" not in nav2)
            browser.close()
    finally:
        pass  # 测试库随临时 DB 清理，无需额外回收

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
