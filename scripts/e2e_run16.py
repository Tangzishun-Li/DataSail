#!/usr/bin/env python3
"""Run 15 E2E 冒烟：C4 版本历史（预览旧 DSL + 一键回滚为新草稿）

覆盖：发布 v1/v2 → 版本历史弹窗列出各版本（时间）→ 点击版本预览 DSL →
一键「回滚为新版本」确认 → 草稿被替换（未保存徽标出现）→ 保存 → 再发布生成 v3 →
v1/v2 历史内容与 URL 不受影响 → 全程 0 JS 错误。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run15.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"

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
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 演示库 + 流程（v1 规则 amount>=500 → v2 改为 amount>=1000）
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e15_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E15 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    SQL = "SELECT id, name, amount, city FROM customers WHERE city = '{{city}}'"
    dsl_v1 = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "查客户",
             "config": {"datasource_id": ds_id, "sql": SQL, "params": {"city": "input.city"}}},
            {"id": "n3", "type": "transform", "label": "过滤",
             "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"},
                  {"id": "e2", "source": "n2", "target": "n3"},
                  {"id": "e3", "source": "n3", "target": "n4"}],
    }
    dsl_v2 = json.loads(json.dumps(dsl_v1))
    dsl_v2["nodes"][2]["config"]["rules"] = [{"expr": "amount >= 1000"}]

    FLOW_ID = api("/api/flows", "POST", {"name": "E2E C4 回滚冒烟", "description": "C4 冒烟备注", "dsl": dsl_v1}, token=token)["id"]
    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：发布 v1 → 修改 → v2 ============
        assert api(f"/api/flows/{FLOW_ID}/publish", "POST", {}, token=token)["version"] == "v1"
        api(f"/api/flows/{FLOW_ID}", "PUT", {"name": "E2E C4 回滚冒烟", "dsl": dsl_v2}, token=token)
        assert api(f"/api/flows/{FLOW_ID}/publish", "POST", {}, token=token)["version"] == "v2"

        versions = api(f"/api/flows/{FLOW_ID}/versions", token=token)
        check("版本列表 v1+v2", [v["version"] for v in versions] == ["v1", "v2"], str(versions))

        v1_dsl = api(f"/api/flows/{FLOW_ID}/versions/v1/dsl", token=token)
        check("v1 DSL 可读且为旧规则", v1_dsl["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        v2_dsl = api(f"/api/flows/{FLOW_ID}/versions/v2/dsl", token=token)
        check("v2 DSL 为新规则", v2_dsl["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 1000"}])

        try:
            api(f"/api/flows/{FLOW_ID}/versions/v99/dsl", token=token)
            check("不存在版本 → 404", False)
        except urllib.error.HTTPError as e:
            check("不存在版本 → 404", e.code == 404, str(e.code))

        # ============ 2. 前端：版本历史弹窗 + 预览 + 一键回滚 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 版本历史按钮（仅在 ≥2 版本时出现）
            btn = page.locator("button:has-text('版本历史')")
            check("头部出现「版本历史」按钮", btn.count() == 1)
            btn.click()
            page.wait_for_selector("text=DSL 预览", timeout=10000)

            # 列表含 v1 / v2（含时间），默认预览当前版本 v2
            rows = page.locator("div[title='点击预览该版本 DSL']")
            check("弹窗列出 2 个版本", rows.count() == 2, str(rows.count()))
            check("v2 标记为当前", page.locator("text=当前").count() >= 1)
            preview = page.locator("pre")
            check("默认预览 v2 DSL（amount >= 1000）", "amount >= 1000" in preview.inner_text())

            # 点击 v1 → 预览切换为旧 DSL
            rows.filter(has_text="v1").first.click()
            page.wait_for_timeout(600)
            preview_text = preview.inner_text()
            check("点击 v1 后预览旧 DSL", "amount >= 500" in preview_text and "amount >= 1000" not in preview_text)
            modal_text = page.locator(".ds-modal-in").inner_text()
            check("预览显示节点/连线统计", "4 节点 · 3 连线" in modal_text)

            # 一键回滚 → 确认弹窗 → 草稿被替换（出现「未保存」）
            page.click("button:has-text('回滚为新版本')")
            page.wait_for_selector("text=回滚为新版本？", timeout=5000)
            confirm_modal = page.locator(".ds-modal-in").filter(has_text="回滚为新版本？")
            confirm_modal.locator("button:has-text('回滚为新版本')").click()
            page.wait_for_selector("text=已回滚：v1 的 DSL 已复制为当前草稿", timeout=5000)
            check("回滚成功提示", True)
            check("草稿变脏（未保存徽标）", page.locator("text=未保存").count() >= 1)
            check("版本历史弹窗已关闭", page.locator("text=DSL 预览").count() == 0)

            # 保存 → 发布 → 生成 v3
            page.click("button:has-text('文件')")
            page.click("button:has-text('保存')")
            page.wait_for_selector("text=已保存", timeout=5000)
            page.click("button:has-text('运行')")
            page.click("button:has-text('发布')")
            page.wait_for_selector("text=已发布 v3", timeout=8000)
            check("回滚后发布生成 v3", True)

            # 版本历史重新打开：v1/v2/v3 都在，v1 内容不变
            page.click("button:has-text('版本历史')")
            page.wait_for_selector("text=DSL 预览", timeout=10000)
            rows = page.locator("div[title='点击预览该版本 DSL']")
            check("版本列表现在为 3 个", rows.count() == 3, str(rows.count()))
            rows.filter(has_text="v1").first.click()
            page.wait_for_timeout(600)
            check("v1 历史内容未被覆盖", "amount >= 500" in preview.inner_text())
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            check("全程无 JS 错误", len(console_errors) == 0, "; ".join(console_errors[:3]))

        # ============ 3. 落库核对：草稿 = v1 DSL，版本仍为 v1/v2/v3 ============
        current = api(f"/api/flows/{FLOW_ID}", token=token)
        current_dsl = api(f"/api/flows/{FLOW_ID}/dsl", token=token)
        check("落库草稿为回滚后的旧 DSL", current_dsl["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        check("当前版本为 v3", current["current_version"] == "v3", current["current_version"])
        versions = api(f"/api/flows/{FLOW_ID}/versions", token=token)
        check("历史版本 v1/v2/v3 完整", [v["version"] for v in versions] == ["v1", "v2", "v3"])
        v1_after = api(f"/api/flows/{FLOW_ID}/versions/v1/dsl", token=token)
        check("v1 历史内容不变", v1_after["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        v2_after = api(f"/api/flows/{FLOW_ID}/versions/v2/dsl", token=token)
        check("v2 历史内容不变", v2_after["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 1000"}])

    finally:
        # 清理：删除本次创建的流程（保留数据源无妨，但一并清理）
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
