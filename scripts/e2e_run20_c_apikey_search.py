#!/usr/bin/env python3
"""Run20-C API Key 列表「名称搜索 + 状态筛选」E2E 冒烟

覆盖（对照验收清单）：
1) API 建 3 个 Key：名称含可区分子串（远/近/过），过期时间一远(+30d 有效)一近(+2d 即将过期)一已过(-1d)；
2) 搜索子串（近/过）仅剩 1 条；小写 run20c 命中全部（大小写不敏感）；
3) 点「已过期」chip 仅剩过期 Key；「即将过期」仅剩近 Key；「有效」仅剩远 Key；
4) 搜索 + 筛选叠加（AND）：搜「近」+已过期 → 空态「没有匹配的 Key」；搜「近」+即将过期 → 近 Key；
5) Esc / 清空按钮 / 再点已选 chip / 空态「清空筛选」均复原全量；
6) 结果计数 badge「N / M 个 Key」随筛选变化；顶部预警条统计（全局事实）不随筛选变化；
7) 全程 0 JS error；结束清理 3 个 Key。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_c_apikey_search.py [base_url] [api_url]
前置: 后端(隔离库) + 前端已启动（见 run_c2_apikey_search_smoke.sh）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5208"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8044"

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
    name_far = f"Run20C远{stamp}"   # +30d → ok（有效）
    name_near = f"Run20C近{stamp}"  # +2d → soon（即将过期）
    name_over = f"Run20C过{stamp}"  # -1d → expired（已过期）
    far_id = near_id = over_id = None

    # ============ 0. API 造数：登录 + 建 3 个 Key ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("API：admin 登录", bool(token))

    now = time.time()
    for n, delta, tag in (
        (name_far, 30 * 86400, "远"),
        (name_near, 2 * 86400, "近"),
        (name_over, -86400, "过"),
    ):
        code, r = api(
            "/api/apikeys", "POST",
            {"name": n, "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now + delta))},
            token=token,
        )
        check(f"API：创建「{tag}」Key", code in (200, 201), f"code={code}")
        if tag == "远":
            far_id = r.get("id")
        elif tag == "近":
            near_id = r.get("id")
        else:
            over_id = r.get("id")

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

        search = page.locator("[data-testid=apikey-search]")
        check("UI：搜索框存在（data-testid）", search.count() == 1)
        check("UI：placeholder 正确", search.first.get_attribute("placeholder") == "搜索 Key 名称")
        for v in ("all", "valid", "soon", "expired"):
            check(f"UI：chip「{v}」存在", page.locator(f"[data-testid=apikey-status-{v}]").count() == 1)
        check("UI：初始 badge 3 / 3 个 Key", badge() == "3 / 3 个 Key", badge())
        check("UI：初始 3 行全部可见",
              row(name_far).count() == 1 and row(name_near).count() == 1 and row(name_over).count() == 1)
        # 预警条统计（全局事实）基线
        banner_el = page.locator("text=请及时续期或清理")
        banner_text = banner_el.first.inner_text() if banner_el.count() else ""
        check("UI：预警条可见（1 即将过期 + 1 已过期）", "1 个 Key 即将到期" in banner_text and "1 个已过期" in banner_text,
              banner_text.replace("\n", " | ")[:60])

        # ============ 2. 名称搜索 ============
        search.fill("近")
        page.wait_for_timeout(300)
        check("UI：搜「近」badge 1 / 3", badge() == "1 / 3 个 Key", badge())
        check("UI：搜「近」仅近 Key 行可见", row(name_near).count() == 1)
        check("UI：搜「近」远/过 Key 行隐藏", row(name_far).count() == 0 and row(name_over).count() == 0)

        search.fill("run20c")  # 小写，验证大小写不敏感
        page.wait_for_timeout(300)
        check("UI：小写 run20c 命中全部（大小写不敏感）", badge() == "3 / 3 个 Key", badge())

        search.fill("过")
        page.wait_for_timeout(300)
        check("UI：搜「过」仅过 Key 行可见", row(name_over).count() == 1 and row(name_far).count() == 0)
        check("UI：搜「过」badge 1 / 3", badge() == "1 / 3 个 Key", badge())

        # Esc 清空复原
        search.press("Escape")
        page.wait_for_timeout(300)
        check("UI：Esc 清空输入", search.input_value() == "")
        check("UI：Esc 后全量恢复", badge() == "3 / 3 个 Key" and row(name_far).count() == 1)

        # 清空按钮（×）复原
        search.fill("近")
        page.wait_for_timeout(200)
        page.click("button[aria-label='清空搜索']")
        page.wait_for_timeout(300)
        check("UI：清空按钮后输入清空 + 全量恢复", search.input_value() == "" and badge() == "3 / 3 个 Key", badge())

        # ============ 3. 状态筛选 chip ============
        page.click("[data-testid=apikey-status-expired]")
        page.wait_for_timeout(300)
        check("UI：已过期 chip → 仅过 Key 行", row(name_over).count() == 1 and row(name_near).count() == 0)
        check("UI：已过期 badge 1 / 3", badge() == "1 / 3 个 Key", badge())
        check("UI：已过期 chip aria-pressed",
              page.locator("[data-testid=apikey-status-expired]").get_attribute("aria-pressed") == "true")

        page.click("[data-testid=apikey-status-expired]")  # 再点 → 复原全部
        page.wait_for_timeout(300)
        check("UI：再点已选 chip 复原全部", badge() == "3 / 3 个 Key", badge())

        page.click("[data-testid=apikey-status-soon]")
        page.wait_for_timeout(300)
        check("UI：即将过期 chip → 仅近 Key 行", row(name_near).count() == 1 and row(name_over).count() == 0)

        page.click("[data-testid=apikey-status-valid]")
        page.wait_for_timeout(300)
        check("UI：有效 chip → 仅远 Key 行（30d 未过期）", row(name_far).count() == 1 and row(name_near).count() == 0)

        # ============ 4. 搜索 + 筛选叠加（AND） ============
        search.fill("Run20C")  # 命中全部 3 个
        page.wait_for_timeout(300)
        check("UI：搜 Run20C + 有效 → 仅远 Key 行（AND）", row(name_far).count() == 1 and row(name_near).count() == 0)
        check("UI：搜 Run20C + 有效 badge 1 / 3", badge() == "1 / 3 个 Key", badge())

        search.fill("近")
        page.wait_for_timeout(200)
        page.click("[data-testid=apikey-status-expired]")
        page.wait_for_timeout(300)
        check("UI：搜「近」+ 已过期 → 空态「没有匹配的 Key」", page.locator("text=没有匹配的 Key").count() == 1)
        check("UI：空态下无数据行", page.locator("table.tbl tbody tr td[colspan]").count() == 1)
        check("UI：空态下 badge 0 / 3", badge() == "0 / 3 个 Key", badge())
        page.click("button:has-text('清空筛选')")
        page.wait_for_timeout(300)
        check("UI：空态「清空筛选」→ 全量恢复", search.input_value() == "" and badge() == "3 / 3 个 Key", badge())

        search.fill("近")
        page.wait_for_timeout(200)
        page.click("[data-testid=apikey-status-soon]")
        page.wait_for_timeout(300)
        check("UI：搜「近」+ 即将过期 → 近 Key 行（AND 命中）", row(name_near).count() == 1 and row(name_far).count() == 0)

        # ============ 5. 全局统计不随筛选变化 ============
        page.click("[data-testid=apikey-status-expired]")  # 近 + 已过期 → 空态
        page.wait_for_timeout(300)
        banner_now = banner_el.first.inner_text() if banner_el.count() else ""
        check("UI：预警条统计不随筛选变化（全局事实）", banner_now == banner_text,
              (banner_now or "∅")[:40] + " vs " + (banner_text or "∅")[:40])

        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    # ============ 清理：删 3 个 Key ============
    for kid, tag in ((far_id, "远"), (near_id, "近"), (over_id, "过")):
        if kid:
            code, _ = api(f"/api/apikeys/{kid}", "DELETE", token=token)
            check(f"清理 Key「{tag}」", code in (200, 204), f"code={code}")

    print(f"\n===== Run20-C API Key 搜索+筛选冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
