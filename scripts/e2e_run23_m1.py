#!/usr/bin/env python3
"""AFFiNE-M1 列表行信息密度冒烟：双时间戳 + 首段摘要（扫描效率）。

覆盖（验收标准）：
1) 每张流程卡片行尾显示「创建 x · 更新 y」双时间戳（created_at/updated_at 后端透出）；
2) 有 description 的流程卡片直接显示描述文本；
3) 无 description 的流程按节点数自动摘要（「2 个节点」/「0 个节点」空流程数正确）；
4) 后端列表响应带 created_at + node_count（pytest 之外 API 层核对）；
5) 全程 0 JS error；结束清理（删除冒烟流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_m1.py [base_url] [api_url]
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
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "m1-flow-density")
PREFIX = "m1-"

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


def seed(token: str) -> dict:
    """建 3 条冒烟流程：带描述(2 节点) / 无描述(2 节点) / 无描述(0 节点)。"""
    flows = {}
    cases = [
        ("m1-带描述", "按日汇总销量", 2),
        ("m1-自动摘要", "", 2),
        ("m1-空流程", "", 0),
    ]
    for name, desc, n in cases:
        nodes = [
            {"id": f"n{i}", "type": "start" if i == 0 else "output", "label": "开始" if i == 0 else "输出",
             "config": {"params": []} if i == 0 else {"fields": []}}
            for i in range(n)
        ]
        f = api("/api/flows", "POST", {"name": name, "description": desc, "dsl": {"nodes": nodes, "edges": []}}, token=token)
        flows[name] = f
    return flows


def cleanup(token: str):
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def card_text(page, name: str) -> str:
    card = page.locator("div[role=link]", has_text=name).first
    return card.inner_text()


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    flows = seed(token)

    # ---------- 0) API 层：created_at / node_count 透出 ----------
    listed = {f["name"]: f for f in api("/api/flows", token=token)}
    for name, key in [("m1-带描述", "created_at"), ("m1-自动摘要", "created_at")]:
        check(f"列表带 {name} {key}", bool(listed.get(name, {}).get(key)), str(listed.get(name, {}).get(key)))
    check("列表带 node_count=2", listed["m1-自动摘要"].get("node_count") == 2, str(listed["m1-自动摘要"].get("node_count")))
    check("空流程 node_count=0", listed["m1-空流程"].get("node_count") == 0, str(listed["m1-空流程"].get("node_count")))
    check("创建/更新双时间均非空", bool(listed["m1-带描述"].get("created_at")) and bool(listed["m1-带描述"].get("updated_at")))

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
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=30000)
            page.wait_for_selector("text=新建流程", timeout=30000)
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=30000)
            page.wait_for_timeout(400)

            # ---------- 1) 每行双时间戳「创建 x · 更新 y」 ----------
            for name in ["m1-带描述", "m1-自动摘要", "m1-空流程"]:
                card = page.locator("div[role=link]", has_text=name).first
                footer = card.locator("span", has_text="创建").first.inner_text()
                ok = "创建 " in footer and "· 更新 " in footer
                check(f"{name} 行尾双时间戳", ok, footer)

            # ---------- 2) 摘要行：有描述直显 / 无描述自动摘要 / 空流程 0 个节点 ----------
            t1 = card_text(page, "m1-带描述")
            check("带描述卡片直显描述", "按日汇总销量" in t1, "按日汇总销量" if "按日汇总销量" in t1 else t1[:120])
            t2 = card_text(page, "m1-自动摘要")
            check("无描述卡片自动摘要「2 个节点」", "2 个节点" in t2, t2[:120])
            t3 = card_text(page, "m1-空流程")
            check("空流程摘要「0 个节点」（空流程数正确）", "0 个节点" in t3, t3[:120])
            check("空流程不含旧占位「暂无描述」", "暂无描述" not in t3, t3[:120])

            page.screenshot(path=f"{SHOTS}/1_dual_time_and_summary.png")
            check("截图：双时间+摘要", True)

            # ---------- 3) 归档筛选不回归（摘要行仍在） ----------
            page.click("button:has-text('归档')")
            page.wait_for_timeout(400)
            page.screenshot(path=f"{SHOTS}/2_archived_empty.png")
            page.click("button:has-text('全部')")
            page.wait_for_timeout(400)

            # ---------- 4) 0 JS error ----------
            check("0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        cleanup(token)

    print(f"\nAFFiNE-M1 列表信息密度冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
