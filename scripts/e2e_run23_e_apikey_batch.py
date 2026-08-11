#!/usr/bin/env python3
"""Run23-E API Key 批量管理 E2E 冒烟

覆盖（对照验收清单）：
1) API 造数：4 个 Key（A/B/C/D），B 先单独禁用（验证批量启用能翻回）；
2) 勾选：点行复选框 → 工具条出现「已选 N 项」；全选本页 → 4 项 + 表头全选勾选态；
3) 批量禁用：4 个状态徽章全部变「禁用」+ API 复核 enabled=false + 工具条消失（选中清空）；
4) 搜索筛选叠加：搜「批量A」→ 1 / 4，全选只作用于筛选结果（已选 1 项）→ 批量启用 → A 徽章「启用」+ API 复核；
5) Esc 清空搜索 → 全量恢复；勾选 2 行 → 批量删除 → 确认弹窗（标题含数量）→ 确认后列表减为 2 / 4、行消失；
6) API 复核被删 Key 不存在；「取消选择」按钮清空工具条；
7) 全程 0 JS error；结束清理剩余 Key。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_e_apikey_batch.py [base_url] [api_url]
前置: 后端(隔离库) + 前端已启动（见 run_e2e_run23_e_smoke.sh）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5274"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8074"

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


def main():
    stamp = str(int(time.time()))
    names = {t: f"Run23E批量{t}{stamp}" for t in ("A", "B", "C", "D")}
    ids: dict[str, int] = {}

    # ============ 0. API 造数：登录 + 建 4 个 Key，B 先禁用 ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("API：admin 登录", bool(token))

    for t in ("A", "B", "C", "D"):
        code, r = api("/api/apikeys", "POST", {"name": names[t]}, token=token)
        check(f"API：创建 Key「{t}」", code in (200, 201), f"code={code}")
        ids[t] = r.get("id")
    code, _ = api(f"/api/apikeys/{ids['B']}?enabled=false", "PATCH", token=token)
    check("API：Key「B」先单独禁用", code == 200, f"code={code}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        def row(name: str):
            return page.locator("table.tbl tbody tr", has_text=name)

        def badge():
            return page.locator("[data-testid=apikey-count]").inner_text().strip()

        def toolbar():
            return page.locator("[data-testid=apikey-batch-toolbar]")

        def toolbar_text():
            return toolbar().inner_text().strip() if toolbar().count() else ""

        def status_badge(name: str):
            return row(name).locator("button.badge").inner_text().strip()

        def checked(testid: str):
            el = page.locator(f"[data-testid={testid}]")
            return el.get_attribute("aria-checked") == "true" if el.count() else None

        # ============ 1. 登录 → API Key 页 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/apikeys")
        page.wait_for_selector("h1:has-text('API Key')", timeout=10000)
        page.wait_for_selector("[data-testid=apikey-count]", timeout=10000)

        check("UI：初始 badge 4 / 4 个 Key", badge() == "4 / 4 个 Key", badge())
        check("UI：表头全选框存在", page.locator("[data-testid=apikey-check-all]").count() == 1)
        check("UI：初始全选未勾选", checked("apikey-check-all") is False)
        check("UI：空选择时无批量工具条", toolbar().count() == 0)

        # ============ 2. 勾选 / 全选 ============
        page.click(f"[data-testid=apikey-check-{ids['A']}]")
        page.wait_for_timeout(200)
        check("UI：勾选 A → 工具条出现", toolbar().count() == 1)
        check("UI：工具条「已选 1 项」", "已选" in toolbar_text() and "1" in toolbar_text(), toolbar_text())
        check("UI：A 行勾选态 true", checked(f"apikey-check-{ids['A']}") is True)
        check("UI：1/4 时全选仍未勾选", checked("apikey-check-all") is False)

        page.click("[data-testid=apikey-check-all]")
        page.wait_for_timeout(200)
        check("UI：全选 → 「已选 4 项」", "4" in toolbar_text(), toolbar_text())
        check("UI：全选后表头勾选态 true", checked("apikey-check-all") is True)

        # ============ 3. 批量禁用 ============
        page.click("[data-testid=btn-batch-disable]")
        page.wait_for_selector("[data-testid=apikey-batch-toolbar]", state="detached", timeout=10000)
        check("UI：批量禁用后工具条消失（选中清空）", toolbar().count() == 0)
        page.wait_for_timeout(400)
        for t in ("A", "B", "C", "D"):
            check(f"UI：批量禁用后「{t}」徽章=禁用", status_badge(names[t]) == "禁用", status_badge(names[t]))
        _, listed = api("/api/apikeys", token=token)
        disabled = {x["id"]: x for x in listed}
        check(
            "API：A/C/D enabled=false（B 原已禁用）",
            all(disabled[i]["enabled"] is False for i in (ids["A"], ids["C"], ids["D"])),
        )
        check("API：B 保持禁用", disabled[ids["B"]]["enabled"] is False)

        # ============ 4. 搜索 + 全选 + 批量启用（筛选叠加） ============
        page.locator("[data-testid=apikey-search]").fill("Run23E批量A")
        page.wait_for_timeout(300)
        check("UI：搜「批量A」badge 1 / 4", badge() == "1 / 4 个 Key", badge())
        page.click("[data-testid=apikey-check-all]")  # 全选只作用于筛选结果
        page.wait_for_timeout(200)
        check("UI：筛选下全选 → 已选 1 项", "1" in toolbar_text(), toolbar_text())
        page.click("[data-testid=btn-batch-enable]")
        page.wait_for_selector("[data-testid=apikey-batch-toolbar]", state="detached", timeout=10000)
        page.wait_for_timeout(400)
        check("UI：批量启用后 A 徽章=启用", status_badge(names["A"]) == "启用", status_badge(names["A"]))
        _, listed = api("/api/apikeys", token=token)
        enabled = {x["id"]: x for x in listed}
        check("API：A enabled=true", enabled[ids["A"]]["enabled"] is True)
        check("API：C/D 仍禁用（未被误操作）", enabled[ids["C"]]["enabled"] is False and enabled[ids["D"]]["enabled"] is False)

        # ============ 5. 清空搜索 + 批量删除（确认弹窗） ============
        page.locator("[data-testid=apikey-search]").press("Escape")
        page.wait_for_timeout(300)
        check("UI：Esc 清空搜索 → 全量 4 / 4", badge() == "4 / 4 个 Key", badge())

        page.click(f"[data-testid=apikey-check-{ids['C']}]")
        page.click(f"[data-testid=apikey-check-{ids['D']}]")
        page.wait_for_timeout(200)
        check("UI：勾选 C+D → 已选 2 项", "2" in toolbar_text(), toolbar_text())
        page.click("[data-testid=btn-batch-delete-open]")
        page.wait_for_selector("[role=dialog]", timeout=10000)
        dlg = page.locator("[role=dialog]")
        check("UI：确认弹窗标题含数量", "批量删除 2 个 Key" in dlg.inner_text(), dlg.inner_text().replace("\n", " | ")[:60])
        page.click("[role=dialog] button:has-text('批量删除')")
        page.wait_for_selector("[role=dialog]", state="detached", timeout=10000)
        page.wait_for_selector("[data-testid=apikey-batch-toolbar]", state="detached", timeout=10000)
        # 删除后列表刷新：总量 4 → 2（badge 以刷新完成的稳定态为准）
        page.wait_for_function(
            "() => document.querySelector('[data-testid=apikey-count]')?.textContent.trim() === '2 / 2 个 Key'",
            timeout=10000,
        )
        check("UI：批量删除后列表减少 4 → 2", badge() == "2 / 2 个 Key", badge())
        check("UI：C/D 行已消失", row(names["C"]).count() == 0 and row(names["D"]).count() == 0)
        _, listed = api("/api/apikeys", token=token)
        remain = [x["id"] for x in listed]
        check("API：列表只剩 A/B", sorted(remain) == sorted([ids["A"], ids["B"]]), str(remain))

        # ============ 6. 取消选择 ============
        page.click(f"[data-testid=apikey-check-{ids['A']}]")
        page.wait_for_timeout(200)
        check("UI：再勾选 A → 工具条出现", toolbar().count() == 1)
        page.click("button:has-text('取消选择')")
        page.wait_for_timeout(200)
        check("UI：取消选择 → 工具条消失", toolbar().count() == 0)
        check("UI：A 行勾选态复原 false", checked(f"apikey-check-{ids['A']}") is False)

        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 清理：删剩余 2 个 Key ============
    for t in ("A", "B"):
        code, _ = api(f"/api/apikeys/{ids[t]}", "DELETE", token=token)
        check(f"清理 Key「{t}」", code in (200, 204), f"code={code}")

    print(f"\n===== Run23-E API Key 批量管理冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
