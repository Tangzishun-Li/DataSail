#!/usr/bin/env python3
"""Run26-E E2E 冒烟：调度表单参数 JSON 即时校验（输入即报错 + 禁用保存）。

覆盖（验收标准逐条）：
1) 新建弹窗默认 `{}` → 绿 ✓「参数合法」+ 保存可用；
2) 输入 `{bad` → 红字错误（含具体 JSON 报错如 Unexpected token）+ 保存禁用；
3) 改 `{"a":1}` → 绿 ✓ + 保存恢复可用；
4) 数组 `[1,2]` / 标量 `"str"` → 红字「必须是 JSON 对象」+ 保存禁用（同 parseParams 口径）；
5) 清空 → 合法（无红字、无 ✓，保存可用）；
6) 保存流程仍正常（parseParams 兜底保留）：填完整表单创建成功，新行出现在列表；
7) 编辑已有调度：params 预填后立即校验 → ✓（初始状态正确，无需再动输入框）；
8) 全程 0 JS error；结束清理隔离库种子数据 + 审计行。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run26e_schedule_params_json.py [base_url] [api_url] [meta_db]
前置: 独立库后端 + 前端（vite preview，/api 代理到后端）已启动。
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run26e.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "scripts", "docs", "screenshots", "run26e-params-json")

PASSWORD = "admin123"
SEED_FLOW = "冒烟参数流程"
SEED_SCHED = "冒烟参数调度"
NEW_SCHED = "冒烟参数新建"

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
    """直连隔离库删种子数据（FK 安全顺序：定时 → 流程 → 审计）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute("DELETE FROM flow_schedules WHERE name IN (?, ?)", (SEED_SCHED, NEW_SCHED))
        conn.execute("DELETE FROM flows WHERE name = ?", (SEED_FLOW,))
        conn.execute(
            "DELETE FROM audit_logs WHERE (resource_type = 'flow' AND resource_id NOT IN (SELECT id FROM flows))"
            " OR (resource_type = 'schedule' AND resource_id NOT IN (SELECT id FROM flow_schedules))"
        )
        conn.commit()
    finally:
        conn.close()


def seed(token: str) -> dict:
    """API 造数：流程（空白带开始节点）→ 发布 v1 → 带参数的调度（停用，避免调度器介入）。"""
    ids: dict = {}
    dsl = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}
    st, body = api("/api/flows", "POST", {"name": SEED_FLOW, "dsl": dsl}, token)
    check("造数：创建流程", st == 201, f"status={st}")
    ids["flow"] = body["id"]
    st, body = api(f"/api/flows/{ids['flow']}/publish", "POST", {}, token)
    check("造数：发布流程", st == 200 and bool(body.get("version") or body.get("current_version")), f"status={st} body={body}")
    ids["version"] = body.get("version") or "v1"
    st, body = api(
        "/api/schedules", "POST",
        {"name": SEED_SCHED, "flow_id": ids["flow"], "version": ids["version"], "cron": "0 9 * * *",
         "params": {"k": 1, "note": "编辑预填冒烟"}, "enabled": False},
        token,
    )
    check("造数：创建带参数调度", st == 201, f"status={st} body={body}")
    ids["sched"] = body["id"]
    return ids


def main():
    token = ""
    db_clean()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
    assert login.get("access_token"), f"API 登录失败: {login}"
    token = login["access_token"]
    # O4：新建库默认管理员 must_change_password=True（登录后强制跳改密页）。
    # 冒烟层统一先改密清标志（admin123→admin123，token 不吊销）；已清过则忽略 400。
    api("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": PASSWORD}, token)
    ids = seed(token)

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

            dlg_create = dialog("创建定时任务")
            dlg_edit = dialog(f"编辑定时任务「{SEED_SCHED}」")

            # ===== 1) 新建弹窗：默认 {} → 绿 ✓ + 保存可用 =====
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector(f"text={SEED_SCHED}", timeout=30000)
            page.locator("button:has-text('+ 新建定时任务')").click()
            dlg_create.wait_for(state="visible", timeout=10000)
            params_input = dlg_create.locator('[data-testid="params-input"]')
            params_input.wait_for(state="visible", timeout=10000)
            save_btn = dlg_create.locator("button.btn-dialog-primary")
            check("新建默认 {}：绿 ✓ 参数合法", dlg_create.locator('[data-testid="params-ok"]').is_visible())
            check("新建默认 {}：保存可用", save_btn.is_enabled())
            page.screenshot(path=os.path.join(SHOTS, "1-default-ok.png"))

            # ===== 2) 输入 `{bad` → 红字具体错误 + 保存禁用 =====
            params_input.fill("{bad")
            err = dlg_create.locator('[data-testid="params-error"]')
            err.wait_for(state="visible", timeout=5000)
            err_txt = err.inner_text()
            check("输入 {bad：红字错误出现", True, err_txt)
            # JSON.parse 报错文案随 JS 引擎而异（V8: "Unexpected token…" / "Expected property name…"），
            # 断言点应是「展示了具体解析错误」而非兜底文案
            check("输入 {bad：报具体 JSON 解析错误", any(k in err_txt for k in ("Unexpected", "Expected", "position")), err_txt)
            check("输入 {bad：保存禁用", save_btn.is_disabled())
            check("输入 {bad：输入框标红", "input-danger" in (params_input.get_attribute("class") or ""))
            page.screenshot(path=os.path.join(SHOTS, "2-invalid-red.png"))

            # ===== 3) 改 `{"a":1}` → 绿 ✓ + 保存可用 =====
            params_input.fill('{"a":1}')
            dlg_create.locator('[data-testid="params-ok"]').wait_for(state="visible", timeout=5000)
            check("改 {\"a\":1}：绿 ✓ 参数合法", True)
            check("改 {\"a\":1}：保存恢复可用", save_btn.is_enabled())
            check("改 {\"a\":1}：错误提示消失", dlg_create.locator('[data-testid="params-error"]').count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "3-valid-ok.png"))

            # ===== 4) 数组 / 标量 → 「必须是 JSON 对象」+ 保存禁用（同 parseParams 口径） =====
            params_input.fill("[1,2]")
            err.wait_for(state="visible", timeout=5000)
            check("数组 [1,2]：报「必须是 JSON 对象」", "必须是 JSON 对象" in err.inner_text(), err.inner_text())
            check("数组 [1,2]：保存禁用", save_btn.is_disabled())
            params_input.fill('"str"')
            err.wait_for(state="visible", timeout=5000)
            check("标量 \"str\"：报「必须是 JSON 对象」", "必须是 JSON 对象" in err.inner_text(), err.inner_text())
            check("标量 \"str\"：保存禁用", save_btn.is_disabled())

            # ===== 5) 清空 → 合法（无红字无 ✓，保存可用） =====
            params_input.fill("")
            page.wait_for_timeout(400)
            check("清空：无错误提示", dlg_create.locator('[data-testid="params-error"]').count() == 0)
            check("清空：无 ✓ 提示", dlg_create.locator('[data-testid="params-ok"]').count() == 0)
            check("清空：保存可用（视为合法）", save_btn.is_enabled())

            # ===== 6) 保存流程仍正常（parseParams 兜底保留）：填完整表单创建成功 =====
            params_input.fill('{"a":1}')
            dlg_create.locator('input[placeholder="如：每日订单汇总同步"]').fill(NEW_SCHED)
            dlg_create.locator('[data-testid="ds-select"]').first.click()
            dlg_create.locator(f'button:has-text("#{ids["flow"]} {SEED_FLOW}")').click()
            # 选流程后异步拉版本列表，等 v1 选项出现再选
            ver_opt = dlg_create.locator(f'button:has-text("{ids["version"]}")').first
            ver_opt.wait_for(state="visible", timeout=10000)
            ver_opt.click()
            page.wait_for_timeout(300)
            check("保存前：params 合法 → 创建按钮可用", save_btn.is_enabled())
            save_btn.click()
            page.wait_for_selector(f"text=已创建定时任务「{NEW_SCHED}」", timeout=10000)
            dlg_create.wait_for(state="hidden", timeout=10000)
            check("创建成功：toast + 弹窗关闭", True)
            page.wait_for_selector(f"text={NEW_SCHED}", timeout=10000)
            check("创建成功：新行出现在列表", True)
            page.screenshot(path=os.path.join(SHOTS, "4-created-in-list.png"))

            # ===== 7) 编辑已有调度：params 预填后立即校验 → ✓（初始状态正确） =====
            row = page.locator(f"tr:has-text('{SEED_SCHED}')").first
            row.locator("button:has-text('编辑')").click()
            dlg_edit.wait_for(state="visible", timeout=10000)
            edit_input = dlg_edit.locator('[data-testid="params-input"]')
            edit_input.wait_for(state="visible", timeout=10000)
            edit_save = dlg_edit.locator("button.btn-dialog-primary")
            prefilled = edit_input.input_value()
            check("编辑：params 预填为 pretty JSON", '"k": 1' in prefilled and '"note": "编辑预填冒烟"' in prefilled, prefilled.replace("\n", " "))
            check("编辑：预填后立即绿 ✓", dlg_edit.locator('[data-testid="params-ok"]').is_visible())
            check("编辑：预填后保存可用", edit_save.is_enabled())
            page.screenshot(path=os.path.join(SHOTS, "5-edit-prefilled-ok.png"))
            # 编辑态改坏 → 禁用；改回 → 恢复
            edit_input.fill("{broken")
            dlg_edit.locator('[data-testid="params-error"]').wait_for(state="visible", timeout=5000)
            check("编辑：改坏后红字 + 保存禁用", edit_save.is_disabled())
            edit_input.fill("{}")
            dlg_edit.locator('[data-testid="params-ok"]').wait_for(state="visible", timeout=5000)
            check("编辑：改回 {} 后 ✓ + 保存恢复", edit_save.is_enabled())
            dlg_edit.locator("button:has-text('取消')").click()
            dlg_edit.wait_for(state="hidden", timeout=10000)

            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={len(js_errors)} pageerror={len(page_errors)}")
            for e in (js_errors + page_errors)[:5]:
                print("    JS ERROR:", e[:200])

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
