#!/usr/bin/env python3
"""UI-B2 E2E 冒烟：试运行参数 JSON 实时校验 + 「去开始节点添加参数」入口

覆盖：
1) 无开始节点参数的流程 → 试运行参数栏为裸 JSON 输入框；
2) 输入非法 JSON → 立即红框 + ✕ + 错误信息（不用等点试运行）；
3) 输入合法 JSON → 立即绿勾；
4) 画布无「开始」节点时点「去开始节点添加参数」→ 提示先添加（flash 消息）；
5) 画布有「开始」节点（未声明参数）时点该入口 → 定位 start 节点 + 展开属性面板
   （出现参数声明编辑器）；
6) 全程 0 JS 错误。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run_b2.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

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


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 专用测试流程 A：无开始节点（只有 sql_source → output）
    dsl_no_start = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": None, "sql": "SELECT 1 AS id", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    f1 = api("/api/flows", "POST", {"name": "E2E B2 无开始节点", "dsl": dsl_no_start}, token=token)
    F1 = f1["id"]

    # 专用测试流程 B：有开始节点但未声明参数
    dsl_with_start = {
        "nodes": [
            {"id": "s1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "s1", "target": "n2"}],
    }
    f2 = api("/api/flows", "POST", {"name": "E2E B2 有开始节点", "dsl": dsl_with_start}, token=token)
    F2 = f2["id"]

    created = [F1, F2]
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("text=新建流程", timeout=10000)

            # ============ 流程 A：无开始节点 ============
            page.goto(f"{BASE}/#/flows/{F1}")
            page.wait_for_selector("text=参数", timeout=10000)
            page.wait_for_timeout(800)  # 等 DSL 加载
            # P2：参数栏默认折叠，先点功能区「参数」按钮展开
            page.click("button:has-text('参数'):not([disabled])")
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_timeout(300)

            json_input = page.locator("input[placeholder='{\"status\": \"PAID\", \"page\": 1}']")
            check("无开始节点时显示裸 JSON 输入框", json_input.count() == 1)

            # 实时校验：非法 JSON → 红框 + ✕ + 错误信息立即出现
            json_input.fill('{"status": "PAID", "page": }')
            page.wait_for_timeout(300)
            err_border = page.locator("input[placeholder='{\"status\": \"PAID\", \"page\": 1}']").evaluate(
                "el => getComputedStyle(el).borderColor")
            # rgb(239, 68, 68) 即 #ef4444 红
            is_red = "239, 68, 68" in err_border or "rgb(239" in err_border
            check("非法 JSON 输入框立即变红框", is_red, err_border)
            check("非法 JSON 显示错误信息", page.locator("text=JSON 错误").count() > 0)
            check("非法 JSON 显示 ✕ 标记", page.locator("text=✕").count() > 0)

            # 实时校验：合法 JSON → 绿勾
            json_input.fill('{"status": "PAID", "page": 1}')
            page.wait_for_timeout(300)
            check("合法 JSON 显示绿勾 ✓", page.locator("text=✓").count() > 0)
            check("合法 JSON 后错误信息消失", page.locator("text=JSON 错误").count() == 0)

            # 入口：无开始节点 → 点击提示先添加（flash 消息）
            page.locator("text=去开始节点添加参数").click()
            page.wait_for_timeout(300)
            check("无开始节点时点击入口提示先添加", page.locator("text=画布中还没有「开始」节点").count() > 0)

            # ============ 流程 B：有开始节点（未声明参数） ============
            page.goto(f"{BASE}/#/flows/{F2}")
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_timeout(800)

            json_input2 = page.locator("input[placeholder='{\"status\": \"PAID\", \"page\": 1}']")
            check("有开始节点但未声明参数时仍显示 JSON 输入框", json_input2.count() == 1)

            # 入口：有开始节点 → 点击定位 start 节点并展开属性面板
            page.locator("text=去开始节点添加参数").click()
            page.wait_for_timeout(900)  # 等 setCenter 动画
            check("属性面板出现「开始」节点参数声明编辑器",
                  page.locator("text=声明此流程对外开放的请求参数").count() > 0)
            # 画布中 start 节点处于选中态（react-flow 的 selected 高亮）
            sel = page.locator(".react-flow__node.selected").count()
            check("画布 start 节点被选中高亮", sel >= 1, f"selected nodes={sel}")

            # ============ 0 JS 错误 ============
            real_errors = [e for e in js_errors if "favicon" not in e.lower()]
            check("全程无 JS 错误", len(real_errors) == 0 and len(page_errors) == 0,
                  "; ".join((real_errors + page_errors)[:3]))

            browser.close()
    finally:
        # 清理：删除测试流程
        for fid in created:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n===== B2 冒烟：{len(passed)} 通过, {len(failed)} 失败 =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
