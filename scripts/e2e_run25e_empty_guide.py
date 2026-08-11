#!/usr/bin/env python3
"""Run25-E E2E 冒烟：5 页列表空状态引导式升级（分诊 UI D4）。

覆盖（验收标准逐条）：
1) 空库下 5 页空状态均有一键开始动作（引导按钮）：
   - 流程 #/flows：`还没有流程` + 「从模板新建」（打开模板库弹窗）+「新建流程」（打开新建弹窗）
   - 数据源 #/datasources：`还没有数据源` + 「新增数据源」（打开新增弹窗）
   - API Key #/apikeys：`还没有 API Key` + 「去发布流程」（跳转 #/flows）
   - 定时任务 #/schedules：`还没有定时任务` + 「新建定时任务」（打开创建弹窗）+「去发布流程」（无已发布流程时出现）
   - 用户 #/users：`暂无用户` + 「去创建用户」（滚动聚焦创建表单用户名输入框）
2) 按钮点击正确打开对应弹窗 / 跳转（每条断言弹窗 aria-label 或跳转 URL）；
3) 无空状态时无回归：API 造数（数据源/流程+发布/Key/定时/用户）后逐页复访，
   空态卡片消失、种子数据可见、定时任务页「去发布流程」随已发布流程出现而隐藏；
4) 全程 0 JS error；结束清理隔离库种子数据 + 审计行。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25e_empty_guide.py [base_url] [api_url] [meta_db]
前置: 本分支后端(5300) + 前端(8050) 已启动（独立库 /tmp/datasail_run25e.db）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run25e.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "scripts", "docs", "screenshots", "run25e-empty-guide")

PASSWORD = "admin123"
# 种子数据（回归段造数）
SEED_DS = "冒烟数据源"
SEED_FLOW = "冒烟流程"
SEED_KEY = "冒烟Key"
SEED_SCHED = "冒烟定时"
SEED_USER = "冒烟用户"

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
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


def db_clean():
    """直连隔离库删种子数据（FK 安全顺序：定时 → Key → 流程 → 数据源 → 用户 → 审计）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute("DELETE FROM flow_schedules WHERE name = ?", (SEED_SCHED,))
        conn.execute("DELETE FROM api_keys WHERE name = ?", (SEED_KEY,))
        conn.execute("DELETE FROM flows WHERE name = ?", (SEED_FLOW,))
        conn.execute("DELETE FROM datasources WHERE name = ?", (SEED_DS,))
        conn.execute("DELETE FROM users WHERE username = ?", (SEED_USER,))
        conn.execute(
            "DELETE FROM audit_logs WHERE (resource_type = 'datasource' AND resource_id NOT IN (SELECT id FROM datasources))"
            " OR (resource_type = 'flow' AND resource_id NOT IN (SELECT id FROM flows))"
            " OR (resource_type = 'api_key' AND resource_id NOT IN (SELECT id FROM api_keys))"
            " OR (resource_type = 'schedule' AND resource_id NOT IN (SELECT id FROM flow_schedules))"
            " OR (resource_type = 'user' AND resource_id NOT IN (SELECT id FROM users))"
        )
        conn.commit()
    finally:
        conn.close()


def seed(token: str) -> dict:
    """API 造数：数据源 / 流程（空白带开始节点）→ 发布 → Key / 定时（停用，避免调度器介入）/ 用户。返回各 id。"""
    ids: dict = {}
    st, body = api(
        "/api/datasources", "POST",
        {"name": SEED_DS, "db_type": "sqlite", "host": "", "port": 0, "database": "", "username": "", "password": "", "options": {}, "tags": []},
        token,
    )
    check("造数：创建数据源", st == 201, f"status={st}")
    ids["ds"] = body["id"]
    dsl = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}
    st, body = api("/api/flows", "POST", {"name": SEED_FLOW, "dsl": dsl}, token)
    check("造数：创建流程", st == 201, f"status={st}")
    ids["flow"] = body["id"]
    st, body = api(f"/api/flows/{ids['flow']}/publish", "POST", {}, token)
    check("造数：发布流程", st == 200 and bool(body.get("version") or body.get("current_version")), f"status={st} body={body}")
    st, body = api("/api/apikeys", "POST", {"name": SEED_KEY, "flow_id": ids["flow"]}, token)
    check("造数：创建 API Key", st == 201, f"status={st}")
    ids["key"] = body["id"]
    st, body = api(
        "/api/schedules", "POST",
        {"name": SEED_SCHED, "flow_id": ids["flow"], "version": body.get("version") or "v1", "cron": "0 9 * * *", "enabled": False},
        token,
    )
    check("造数：创建定时任务", st == 201, f"status={st} body={body}")
    ids["sched"] = body["id"]
    st, body = api("/api/users", "POST", {"username": SEED_USER, "password": "pass1234", "is_admin": False}, token)
    check("造数：创建用户", st == 201, f"status={st}")
    ids["user"] = body["id"]
    return ids


def main():
    token = ""
    # 先清残留（幂等），再 API 登录拿 token
    db_clean()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
    assert login.get("access_token"), f"API 登录失败: {login}"
    token = login["access_token"]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(PASSWORD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            os.makedirs(SHOTS, exist_ok=True)

            def dialog(aria: str):
                return page.locator(f'[role="dialog"][aria-label="{aria}"]')

            def expect_empty(testid: str):
                el = page.locator(f'[data-testid="{testid}"]')
                el.wait_for(state="visible", timeout=30000)
                return el

            # ===== 1) 流程页空态：引导按钮 + 模板库弹窗 + 新建弹窗 =====
            page.goto(BASE + "/#/flows")
            empty = expect_empty("flows-empty")
            txt = empty.inner_text()
            check("流程空态：文案含引导描述", "还没有流程" in txt and "发布后即可开放为 API 端口" in txt)
            page.screenshot(path=os.path.join(SHOTS, "1-flows-empty.png"))
            page.locator('[data-testid="btn-create-from-template"]').click()
            dialog("从模板新建流程").wait_for(state="visible", timeout=10000)
            check("流程空态：「从模板新建」打开模板库弹窗", True, "dialog=从模板新建流程")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            check("模板库弹窗可关闭", dialog("从模板新建流程").count() == 0)
            page.locator('[data-testid="btn-create-flow"]').click()
            dialog("新建流程").wait_for(state="visible", timeout=10000)
            check("流程空态：「新建流程」打开新建弹窗", True, "dialog=新建流程")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # ===== 2) 数据源页空态：新增数据源弹窗 =====
            page.goto(BASE + "/#/datasources")
            empty = expect_empty("ds-empty")
            txt = empty.inner_text()
            check("数据源空态：文案含引导描述", "还没有数据源" in txt and "MySQL / PostgreSQL / SQLite" in txt)
            page.screenshot(path=os.path.join(SHOTS, "2-ds-empty.png"))
            page.locator('[data-testid="btn-create-ds"]').click()
            dialog("新增数据源").wait_for(state="visible", timeout=10000)
            check("数据源空态：「新增数据源」打开新增弹窗", True, "dialog=新增数据源")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # ===== 3) API Key 页空态：去发布流程 → 跳转流程列表 =====
            page.goto(BASE + "/#/apikeys")
            empty = expect_empty("apikey-empty")
            txt = empty.inner_text()
            check("API Key 空态：文案含引导描述", "还没有 API Key" in txt and "先发布一个流程" in txt)
            page.screenshot(path=os.path.join(SHOTS, "3-apikey-empty.png"))
            page.locator('[data-testid="btn-go-flows"]').click()
            page.wait_for_url("**/#/flows", timeout=10000)
            check("API Key 空态：「去发布流程」跳转流程列表", True, "url=#/flows")
            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(600)

            # ===== 4) 定时任务页空态：新建弹窗 + 无已发布流程时出现「去发布流程」 =====
            page.goto(BASE + "/#/schedules")
            empty = expect_empty("schedule-empty")
            txt = empty.inner_text()
            check("定时任务空态：文案含引导描述", "还没有定时任务" in txt and "cron 周期自动跑起来" in txt)
            go_publish = page.locator('[data-testid="btn-go-publish"]')
            check("定时任务空态：无已发布流程时出现「去发布流程」", go_publish.is_visible())
            page.screenshot(path=os.path.join(SHOTS, "4-schedule-empty.png"))
            page.locator('[data-testid="btn-create-schedule"]').click()
            dialog("创建定时任务").wait_for(state="visible", timeout=10000)
            check("定时任务空态：「新建定时任务」打开创建弹窗", True, "dialog=创建定时任务")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            go_publish.click()
            page.wait_for_url("**/#/flows", timeout=10000)
            check("定时任务空态：「去发布流程」跳转流程列表", True, "url=#/flows")

            # ===== 5) 用户页空态：去创建用户 → 聚焦创建表单 =====
            # 注意：默认 admin 启动时自动种入且无删除用户 API，真实列表永不为空——空态只可能出现在
            # 数据库被整体清空的极端情形。此处用 Playwright 路由桩把 /api/users 应答为 []，
            # 仅验证前端空态渲染与按钮动作（UI 层逻辑），后端与其余请求不受影响。
            page.route(
                "**/api/users",
                lambda route: route.fulfill(status=200, content_type="application/json", body="[]"),
            )
            page.goto(BASE + "/#/users")
            empty = expect_empty("users-empty")
            txt = empty.inner_text()
            check("用户空态：文案含引导描述", "暂无用户" in txt and "分配角色" in txt)
            page.screenshot(path=os.path.join(SHOTS, "5-users-empty.png"))
            page.locator('[data-testid="btn-create-user"]').click()
            page.wait_for_timeout(600)
            focused_ph = page.evaluate("document.activeElement ? document.activeElement.placeholder || '' : ''")
            check("用户空态：「去创建用户」聚焦用户名输入框", focused_ph == "用户名（必填）", f"placeholder={focused_ph!r}")
            page.unroute("**/api/users")

            # ===== 6) 无空状态回归：造数后逐页复访 =====
            ids = seed(token)
            page.goto(BASE + "/#/flows")
            page.wait_for_timeout(1200)
            check("回归：流程页空态消失", page.locator('[data-testid="flows-empty"]').count() == 0)
            check("回归：流程卡片可见", page.get_by_text(SEED_FLOW, exact=True).first.is_visible())
            page.screenshot(path=os.path.join(SHOTS, "6-flows-seeded.png"))

            page.goto(BASE + "/#/datasources")
            page.wait_for_timeout(1200)
            check("回归：数据源页空态消失", page.locator('[data-testid="ds-empty"]').count() == 0)
            check("回归：数据源卡片可见", page.get_by_text(SEED_DS, exact=True).first.is_visible())

            page.goto(BASE + "/#/apikeys")
            page.wait_for_timeout(1200)
            check("回归：API Key 页空态消失", page.locator('[data-testid="apikey-empty"]').count() == 0)
            check("回归：Key 行可见", page.get_by_text(SEED_KEY, exact=True).first.is_visible())

            page.goto(BASE + "/#/schedules")
            page.wait_for_timeout(1200)
            check("回归：定时任务页空态消失", page.locator('[data-testid="schedule-empty"]').count() == 0)
            check("回归：定时任务行可见", page.get_by_text(SEED_SCHED, exact=True).first.is_visible())
            check("回归：有已发布流程后「去发布流程」隐藏", page.locator('[data-testid="btn-go-publish"]').count() == 0)

            page.goto(BASE + "/#/users")
            page.wait_for_timeout(1200)
            check("回归：用户页空态消失", page.locator('[data-testid="users-empty"]').count() == 0)
            check("回归：用户行可见", page.get_by_text(SEED_USER, exact=True).first.is_visible())

            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={len(js_errors)} pageerror={len(page_errors)}")
            for e in (js_errors + page_errors)[:5]:
                print("    JS ERROR:", e[:200])

            # 清理
            db_clean()
            browser.close()
    finally:
        pass

    print(f"\n结果: {len(passed)} 通过 / {len(failed)} 失败")
    for f in failed:
        print("  FAILED:", f)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
