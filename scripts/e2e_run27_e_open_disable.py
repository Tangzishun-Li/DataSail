#!/usr/bin/env python3
"""Run27-E E2E 冒烟：开放端口「下架/恢复」全链路（API 生命周期治理）。

覆盖（验收标准逐条）：
1) 发布 → 横幅「已发布 v1」+ 「下架开放端口」按钮；
2) 下架（确认弹窗）→ 横幅变灰「已下架」+ 「恢复开放」按钮；外部 API 调用 409（明确「已下架」信息）；
3) 版本历史弹窗对已下架端口给出提示（所有版本 URL 均停用）；
4) 调试台对已下架端口给出提示（试运行本身不受影响）；
5) 恢复开放 → 横幅回绿「已发布 v1」；外部 API 调用 200（原 URL 无需重新发布）；
6) 全程 0 JS error；结束清理隔离库种子数据 + 审计行。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run27_e_open_disable.py [base_url] [api_url] [meta_db]
前置: 独立库后端 + 前端（vite preview，/api 代理到后端）已启动。
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run27e.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "scripts", "docs", "screenshots", "run27e-open-disable")

PASSWORD = "admin123"
SEED_FLOW = "冒烟下架流程"
EXT_DB = os.path.join(tempfile.gettempdir(), "datasail_run27e_ext.db")

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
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
    """直连隔离库删种子数据（FK 安全顺序：运行 → Key → 版本 → 流程 → 审计）。"""
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM flow_runs WHERE flow_id IN (SELECT id FROM flows WHERE name = ?)", (SEED_FLOW,))
            conn.execute("DELETE FROM api_keys WHERE flow_id IN (SELECT id FROM flows WHERE name = ?)", (SEED_FLOW,))
            conn.execute("DELETE FROM flow_versions WHERE flow_id IN (SELECT id FROM flows WHERE name = ?)", (SEED_FLOW,))
            conn.execute("DELETE FROM flows WHERE name = ?", (SEED_FLOW,))
            conn.execute(
                "DELETE FROM audit_logs WHERE (resource_type = 'flow' AND resource_id NOT IN (SELECT id FROM flows))"
            )
            conn.commit()
        finally:
            conn.close()
    if os.path.exists(EXT_DB):
        os.remove(EXT_DB)


def seed(token: str) -> dict:
    """API 造数：外部 SQLite 库 + 数据源 + 流程（无参查询）+ 发布 v1 + API Key。"""
    ids: dict = {}
    # 外部库（引擎执行目标）
    conn = sqlite3.connect(EXT_DB)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 'Shanghai');
        """
    )
    conn.commit()
    conn.close()

    st, body = api("/api/datasources", "POST", {"name": "冒烟库", "db_type": "sqlite", "options": {"path": EXT_DB}}, {"Authorization": f"Bearer {token}"})
    check("造数：创建数据源", st == 201, f"status={st}")
    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {"datasource_id": body["id"], "sql": "SELECT name, city FROM customers", "params": {}},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": [{"field": "name"}, {"field": "city"}]}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    st, body = api("/api/flows", "POST", {"name": SEED_FLOW, "description": "", "dsl": dsl}, {"Authorization": f"Bearer {token}"})
    check("造数：创建流程", st == 201, f"status={st}")
    ids["flow"] = body["id"]
    st, body = api(f"/api/flows/{ids['flow']}/publish", "POST", {}, {"Authorization": f"Bearer {token}"})
    check("造数：发布 v1", st == 200 and body.get("version") == "v1", f"status={st} body={body}")
    ids["version"] = "v1"
    st, body = api(
        "/api/apikeys", "POST",
        {"name": "冒烟Key", "flow_id": ids["flow"], "rate_limit_per_minute": 600},
        {"Authorization": f"Bearer {token}"},
    )
    check("造数：创建 API Key", st == 201, f"status={st}")
    ids["key"] = body["key"]
    return ids


def main():
    db_clean()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
    assert login.get("access_token"), f"API 登录失败: {login}"
    token = login["access_token"]
    # O4：新建库默认管理员 must_change_password=True（登录后强制跳改密页）。
    # 冒烟层统一先改密清标志（admin123→admin123，token 不吊销）；已清过则忽略 400。
    api("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": PASSWORD}, {"Authorization": f"Bearer {token}"})
    ids = seed(token)
    open_url = f"/api/open/{ids['flow']}/v1"
    key_headers = {"Authorization": f"Bearer {ids['key']}"}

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

            # ===== 进入流程编辑器 =====
            page.goto(f"{BASE}/#/flows/{ids['flow']}")
            # 流程名在标题输入框里（非纯文本），等功能区就绪即编辑器加载完成
            page.wait_for_selector("button[title^='发布']", timeout=30000)
            check("编辑器加载：发布按钮就绪", True)

            # ===== 1) 发布 → 横幅「已发布 v1」+ 下架按钮 =====
            page.locator("button[title^='发布']").click()
            # JSX 把「已发布 {version}」拆成两个文本节点（'已发布 ' + 'v1'），Playwright text=
            # 匹配不到；用横幅按钮 + has-text（textContent 子串匹配）判断发布成功
            disable_btn = page.locator("button:has-text('下架开放端口')")
            disable_btn.wait_for(state="visible", timeout=30000)
            check("发布横幅：下架开放端口按钮可见", True)
            check("发布横幅：已发布徽标出现", page.locator(".badge-green:has-text('已发布')").count() >= 2,
                  f"badge-green={page.locator('.badge-green').count()}")
            page.screenshot(path=os.path.join(SHOTS, "1-published-banner.png"))

            # 下架前：外部调用 200
            st, body = api(open_url, "POST", {}, key_headers)
            check("下架前：API 调用 200", st == 200 and body["result"]["count"] == 2, f"status={st}")

            # ===== 2) 下架（确认弹窗）→ 横幅变灰「已下架」 =====
            disable_btn.click()
            dlg = page.locator('[role="dialog"]')
            dlg.wait_for(state="visible", timeout=10000)
            check("下架确认弹窗出现", "下架开放端口？" in dlg.inner_text())
            dlg.locator("button:has-text('下架')").click()
            page.wait_for_selector("text=已下架", timeout=15000)
            check("下架后横幅：灰色「已下架」徽标", True)
            restore_btn = page.locator("button:has-text('恢复开放')")
            restore_btn.wait_for(state="visible", timeout=10000)
            check("下架后横幅：恢复开放按钮可见", True)
            check("下架后横幅：提示 409", page.locator("div:has-text('外部调用返回 409')").count() > 0)
            page.screenshot(path=os.path.join(SHOTS, "2-disabled-banner.png"))

            # 下架后：外部调用 409 + 明确信息
            st, body = api(open_url, "POST", {}, key_headers)
            check("下架后：API 调用 409", st == 409, f"status={st} body={body}")
            check("下架后：409 信息含「已下架」", "已下架" in body.get("detail", ""), str(body)[:120])
            st, body = api(open_url + "?format=csv", "GET", None, key_headers)
            check("下架后：GET 路径同样 409", st == 409, f"status={st}")

            # ===== 3) 版本历史弹窗：对已下架端口提示 =====
            page.locator("button:has-text('版本历史')").click()
            page.wait_for_selector("div:has-text('开放端口已下架：所有已发布版本')", timeout=10000)
            check("版本历史：已下架提示可见", True)
            page.screenshot(path=os.path.join(SHOTS, "3-version-history-hint.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)

            # ===== 4) 调试台：试运行正常 + 已下架提示 =====
            page.locator("button[title^='试运行']").click()
            page.wait_for_selector("text=开放端口已下架", timeout=15000)
            check("调试台：已下架提示可见", True)
            page.wait_for_selector("text=共 2 行", timeout=15000)
            check("调试台：试运行不受下架影响（2 行结果）", True)
            page.screenshot(path=os.path.join(SHOTS, "4-debug-hint.png"))
            page.locator("button:has-text('关闭')").first.click()
            page.wait_for_timeout(500)

            # ===== 5) 恢复开放 → 横幅回绿 + API 200 =====
            restore_btn.click()
            page.wait_for_selector("button:has-text('下架开放端口')", timeout=15000)
            check("恢复后横幅：回到「已发布」徽标", page.locator(".badge-green:has-text('已发布')").count() >= 2,
                  f"badge-green={page.locator('.badge-green').count()}")
            check("恢复后横幅：已下架徽标消失", page.locator("text=已下架").count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "5-restored-banner.png"))

            st, body = api(open_url, "POST", {}, key_headers)
            check("恢复后：API 调用 200（原 URL 无需重新发布）", st == 200 and body["result"]["count"] == 2, f"status={st}")

            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={len(js_errors)} pageerror={len(page_errors)}")
            for e in (js_errors + page_errors)[:5]:
                print("    JS ERROR:", e[:200])

            browser.close()
    finally:
        db_clean()

    print(f"\n结果: {len(passed)} 通过 / {len(failed)} 失败")
    for f in failed:
        print("  FAILED:", f)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
