#!/usr/bin/env python3
"""Run 19 K2 E2E 冒烟：试运行失败一键归因（AI 分析闭环）。

环境：mock OpenAI 兼容 LLM（固定返回 analysis+suggestions JSON）+ 本分支后端/前端。

覆盖：
- 失败试运行（SQL 引用不存在表）→ 画布失败节点出现「AI 分析」按钮 → 点击 → 弹窗
  渲染 原因分析 + 修复建议列表（编号、可复制按钮）；
- 调用记录 → 失败行 → 运行详情抽屉错误区「AI 分析」按钮 → 点击 → 弹窗渲染；
- ai_status enabled=true（入口不隐藏）；全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run_k2_ai_explain.py
      （需先启动 mock LLM + 后端 + 前端，见 run_k2_smoke.sh）
"""
import json
import os
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 多 worker 并发回归时机器负载高，e2e_common.api 固定 timeout=10 会误超时
# （登录 bcrypt 都可能 >10s）→ 在脚本内把 urlopen 超时统一放宽到 60s
import urllib.request as _ur

_orig_urlopen = _ur.urlopen


def _slow_urlopen(req, data=None, timeout=10, *a, **k):
    return _orig_urlopen(req, data, timeout=60, *a, **k)


_ur.urlopen = _slow_urlopen

from playwright.sync_api import sync_playwright

from e2e_common import BASE, API, check, api as _api, summary


def api(path, method="GET", body=None, token=None):
    return _api(path, method, body, token)[1]


MOCK_ANALYSIS = "mock 分析：SQL 引用了不存在的表 missing_table，导致查询节点执行失败。"
MOCK_SUGGESTIONS = ["建议1：核对表名是否拼写正确（当前表不存在）", "建议2：先 SELECT name FROM sqlite_master 查看实际表"]


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    assert token, "登录失败"

    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_k2_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api(
        "/api/datasources", "POST",
        {"name": "K2 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token,
    )["id"]

    # 失败流程：SQL 引用不存在的表 → 试运行在 n2 报错
    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": ds_id, "sql": "SELECT * FROM missing_table", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    FLOW_ID = api("/api/flows", "POST",
                  {"name": "E2E K2 AI 分析", "description": "K2 冒烟", "dsl": bad_dsl}, token=token)["id"]
    created_ids = [FLOW_ID]

    # 前置：ai_status 应 enabled=true（mock Key 已配），入口不隐藏
    st = api("/api/ai/status", token=token)
    check("ai_status enabled=true（mock Key 生效）", st.get("enabled") is True, str(st))

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            # 多 worker 并发回归负载高：页面加载/模块转换可能超过默认 30s
            ctx.set_default_timeout(120000)
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=20000)
            page.wait_for_timeout(800)

            # ============ 1. 失败试运行 → 失败节点「AI 分析」按钮 ============
            page.locator("button:has-text('试运行')").first.click()
            # 等失败节点着色（红色状态点 + 失败角标）
            page.wait_for_selector(".react-flow__node [data-testid='node-ai-explain']", timeout=15000)
            check("失败节点旁出现「AI 分析」按钮", True)
            node_btn = page.locator("[data-testid='node-ai-explain']").first
            check("按钮文案为 AI 分析", "AI 分析" in node_btn.inner_text())

            # ============ 2. 节点入口 → 弹窗渲染 analysis + suggestions ============
            node_btn.click()
            # AI 弹窗可能叠在其他弹窗上：按标题精确定位（避免 [role=dialog] 撞多个）
            page.wait_for_selector("text=原因分析", timeout=15000)
            dialog = page.get_by_role("dialog", name="AI 分析")
            check("AI 弹窗出现", dialog.count() > 0)
            check("弹窗标题带节点 id", dialog.locator("text=AI 分析 · 节点").count() > 0)
            check("原因分析内容渲染（mock 文案）", "missing_table" in dialog.inner_text())
            check("修复建议列表渲染", dialog.locator("text=修复建议").count() > 0)
            items = dialog.locator("ol li")
            check(f"建议条数 = {len(MOCK_SUGGESTIONS)}", items.count() == len(MOCK_SUGGESTIONS), f"count={items.count()}")
            check("建议内容渲染", "核对表名" in dialog.inner_text() and "sqlite_master" in dialog.inner_text())
            check("复制按钮存在（可复制）", dialog.get_by_role("button", name="复制").count() > 0)
            # 关闭弹窗
            dialog.get_by_role("button", name="关闭", exact=True).click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)
            check("节点入口弹窗可关闭", True)

            # ============ 3. 调用记录 → 失败行详情抽屉「AI 分析」入口 ============
            page.get_by_role("button", name="调用记录").click()
            page.wait_for_selector("text=最近 50 次", timeout=8000)
            # 失败行（状态=失败）——runs 异步加载，先等行出现再断言
            page.wait_for_selector("tr:has-text('失败')", timeout=10000)
            row = page.locator("tr", has_text="失败").first
            check("失败运行行存在", row.count() > 0)
            row.click()
            page.wait_for_selector("[data-testid='run-detail-error']", timeout=8000)
            check("详情抽屉错误区出现", True)
            drawer_btn = page.locator("[data-testid='run-error-ai-explain']")
            check("抽屉错误区「AI 分析」按钮存在", drawer_btn.count() > 0)
            drawer_btn.click()
            page.wait_for_selector("text=原因分析", timeout=15000)
            dlg2 = page.get_by_role("dialog", name="AI 分析")
            check("抽屉入口弹窗渲染分析", "missing_table" in dlg2.inner_text())
            check("抽屉入口弹窗渲染建议", dlg2.locator("text=修复建议").count() > 0 and dlg2.locator("ol li").count() == len(MOCK_SUGGESTIONS))
            dlg2.get_by_role("button", name="关闭", exact=True).click()
            # 只等 AI 弹窗消失（调用记录弹窗仍开着，不能等全部 dialog detach）
            page.get_by_role("dialog", name="AI 分析").wait_for(state="detached", timeout=5000)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
        try:
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        except Exception:
            pass
        try:
            os.remove(tmp_db)
        except OSError:
            pass

    sys.exit(summary("Run 19 K2 AI 分析 E2E"))


# ---------- mock OpenAI 兼容 LLM（本脚本内起线程服务，随进程退出） ----------

class _MockLLMHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        # 校验载荷形状（断言后端按 OpenAI 兼容格式调用）
        assert body.get("model"), "mock: missing model"
        assert body.get("messages"), "mock: missing messages"
        content = json.dumps(
            {"analysis": MOCK_ANALYSIS, "suggestions": MOCK_SUGGESTIONS}, ensure_ascii=False
        )
        resp = json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, *args):
        pass


def start_mock_llm(port=17998):
    srv = ThreadingHTTPServer(("127.0.0.1", port), _MockLLMHandler)
    import threading

    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


if __name__ == "__main__":
    # 由 run_k2_smoke.sh 传入 BASE/API（默认指向 5203/8033）
    start_mock_llm()
    time.sleep(0.3)
    main()
