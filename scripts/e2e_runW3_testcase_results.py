#!/usr/bin/env python3
"""W3 测试用例结果持久化冒烟：跑完结果落库，「上次结果」徽标关窗重开仍可见。

覆盖（验收标准）：
1) 建用例（从未跑过）→ 列表行显示灰色「从未跑过」徽标；
2) 点「运行」→ 通过 → 行内徽标即时变绿「通过」+ 相对时间（刚刚）；
3) 关弹窗重开 → 「上次结果」徽标仍在（持久化，非会话态）；
4) 后端 GET 列表带 last_pass=true / last_run_at（落库验证）；
5) run-all 一键回归后失败用例也写 False（后端核对）；
6) 全程 0 JS error；结束清理（删除冒烟流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runW3_testcase_results.py [base_url] [api_url]
前置: 本分支后端(8023) + 前端(5181) 已启动。
"""
import json
import os
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5181"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8023"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "w3-testcase-results")
PREFIX = "w3-"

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
    try:
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"null")


def cleanup(token: str):
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def seed(token: str) -> int:
    """建冒烟流程：常量 2 行 → 输出（试运行即有 2 行结果可存为期望）。"""
    dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    f = api("/api/flows", "POST", {"name": PREFIX + "回归冒烟", "dsl": dsl}, token=token)
    assert f.get("id"), f
    return f["id"]


def row_locator(page, case_name: str):
    """定位用例表格中指定名称的行。"""
    return page.locator("tr", has_text=case_name)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    flow_id = seed(token)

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
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            # ---------- 进入流程编辑器 ----------
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=新建流程", timeout=30000)
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=30000)
            page.locator("div[role=link]", has_text=PREFIX + "回归冒烟").first.click()
            page.wait_for_url(f"**/#/flows/{flow_id}", timeout=30000)
            page.wait_for_selector("text=测试用例", timeout=30000)

            # ---------- 1) 试运行 → 打开测试用例弹窗 → 保存用例 ----------
            page.click("button:has-text('试运行')")
            page.wait_for_timeout(1500)  # 试运行 + 输出面板渲染
            page.click("button:has-text('测试用例')")
            page.wait_for_selector("text=一键回归", timeout=30000)

            page.locator("input[placeholder*='用例名称']").fill("w3-基准用例")
            page.click("button:has-text('保存当前参数+输出')")
            page.wait_for_selector("tr:has-text('w3-基准用例')", timeout=30000)
            page.wait_for_timeout(400)

            # 从未跑过 → 灰色「从未跑过」徽标
            row = row_locator(page, "w3-基准用例")
            badge = row.locator("span.badge").first
            check("新用例显示灰色「从未跑过」徽标", badge.inner_text() == "从未跑过", badge.inner_text())
            page.screenshot(path=f"{SHOTS}/1_never_run_grey.png")

            # ---------- 2) 点「运行」→ 通过绿徽标 + 相对时间 ----------
            row.locator("button:has-text('运行')").click()
            page.wait_for_selector("tr:has-text('w3-基准用例') span.badge.badge-green", timeout=30000)
            badge = row.locator("span.badge.badge-green").first
            check("运行后徽标变绿「通过」", badge.inner_text() == "通过", badge.inner_text())
            rel = row.locator("span.text-\\[10px\\]").first.inner_text()
            check("行内显示相对时间（刚刚）", "刚刚" in rel, rel)
            page.screenshot(path=f"{SHOTS}/2_passed_green.png")

            # ---------- 3) 关弹窗重开 → 徽标仍在（持久化） ----------
            page.click("button[title=关闭]")
            page.wait_for_selector("text=一键回归", state="detached", timeout=30000)
            page.click("button:has-text('测试用例')")
            page.wait_for_selector("text=一键回归", timeout=30000)
            page.wait_for_selector("tr:has-text('w3-基准用例') span.badge.badge-green", timeout=30000)
            badge = row_locator(page, "w3-基准用例").locator("span.badge.badge-green").first
            check("关弹窗重开后「通过」徽标仍在", badge.inner_text() == "通过", badge.inner_text())

            # ---------- 4) 后端核对：last_pass / last_run_at 已落库 ----------
            cases = api(f"/api/flows/{flow_id}/testcases", token=token)
            c = next(x for x in cases if x["name"] == "w3-基准用例")
            check("列表接口带 last_pass=true", c.get("last_pass") is True, str(c.get("last_pass")))
            check("列表接口带 last_run_at 非空", bool(c.get("last_run_at")), str(c.get("last_run_at")))

            # ---------- 5) 再存一个永不运行的用例（灰态对照） + run-all 失败写 False ----------
            page.locator("input[placeholder*='用例名称']").fill("w3-坏期望")
            page.click("button:has-text('保存当前参数+输出')")
            page.wait_for_selector("tr:has-text('w3-坏期望')", timeout=30000)
            page.wait_for_timeout(400)
            # 通过 API 把期望改成 3 行（当前输出只有 2 行）→ run-all 时该用例必失败
            bad = next(x for x in api(f"/api/flows/{flow_id}/testcases", token=token) if x["name"] == "w3-坏期望")
            api(f"/api/testcases/{bad['id']}", "PATCH", {"expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3}}, token=token)
            page.click("button:has-text('一键回归')")
            page.wait_for_selector("tr:has-text('w3-坏期望') span.badge.badge-red", timeout=30000)
            check("run-all 后坏期望用例徽标变红「失败」", True)
            page.screenshot(path=f"{SHOTS}/3_after_run_all.png")

            cases = {x["name"]: x for x in api(f"/api/flows/{flow_id}/testcases", token=token)}
            check("run-all 失败用例也写 last_pass=false", cases["w3-坏期望"].get("last_pass") is False, str(cases["w3-坏期望"].get("last_pass")))
            check("run-all 通过用例写 last_pass=true", cases["w3-基准用例"].get("last_pass") is True)
            check("两个用例 last_run_at 均非空", bool(cases["w3-基准用例"].get("last_run_at")) and bool(cases["w3-坏期望"].get("last_run_at")))

            # ---------- 6) 0 JS error ----------
            check("0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        cleanup(token)

    print(f"\nW3 测试用例结果持久化冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
