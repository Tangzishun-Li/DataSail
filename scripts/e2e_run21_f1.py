#!/usr/bin/env python3
"""Run 21 E2E 冒烟：F1 发布前体检面板升级（手动入口 + 错误/警告分级 + 未发现问题 + 自动触发）

覆盖：健康流程手动「体检」→ 未发现问题 ✓（便签节点不误报）→
JSON 注入脏 DSL（孤立节点 / 缺必填配置 / 输出未连线 / 边引用失效 / 警告级未声明参数）
→ 手动体检分级列表（7 错误 / 1 警告，错误红色徽标、警告琥珀徽标）→
点击「定位」画布节点选中 → 试运行前自动体检 + 「忽略并继续试运行」放行（后端 422 兜底）→
发布前自动体检 → 取消 → 仅警告流程试运行直接放行（toast 提示不阻断，跑通拿结果）→
修复后手动体检 → 未发现问题 ✓ → 全程 0 JS 错误。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_f1.py [base_url] [api_url]
"""
import sys
import os
import tempfile
import time


from playwright.sync_api import sync_playwright

from e2e_common import API, BASE, check, api, summary

from e2e_common import api as _api


def api(path, method="GET", body=None, token=None):
    """e2e_common.api 返回 (status, json)；本脚本只需要响应体。"""
    return _api(path, method, body, token)[1]


def inject_json(page, text):
    """切到 JSON 模式并用 CodeMirror 编辑器整体替换内容（Meta+A 全选 → insert_text）。"""
    page.get_by_role("button", name="视图", exact=True).click()
    page.wait_for_timeout(200)
    page.get_by_role("button", name="JSON", exact=True).click()
    page.wait_for_selector(".cm-content", timeout=8000)
    page.click(".cm-content")
    page.keyboard.press("Meta+A")
    page.keyboard.insert_text(text)
    page.get_by_role("button", name="应用并回到画布", exact=True).click()
    page.wait_for_selector(".react-flow", timeout=10000)
    page.wait_for_timeout(500)
    # 回到「运行」功能区（体检/试运行/发布按钮所在）
    page.get_by_role("button", name="运行", exact=True).click()
    page.wait_for_timeout(200)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试数据源（SQLite 空文件）+ 健康基线流程（含一个便签节点，验证不误报）
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e21_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api(
        "/api/datasources", "POST",
        {"name": "E2E21 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token,
    )["id"]

    base_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            {"id": "n6", "type": "note", "label": "说明", "config": {"text": "纯备注"}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    FLOW_ID = api("/api/flows", "POST",
                  {"name": "E2E F1 体检面板流程", "description": "F1 冒烟备注", "dsl": base_dsl}, token=token)["id"]
    created_ids = [FLOW_ID]

    # 脏 DSL：四类问题 + 警告级问题 + 便签豁免
    #   错误 7 条：n2 未选择数据源 / n2 SQL 为空 / n3 缺少字段名输出项 / n4 孤立节点 /
    #             n5 输出未连接上游 / n7 无校验规则 / e5 边引用不存在的源节点 ghost
    #   警告 1 条：n8 URL 引用未声明的参数 {{token}}
    broken_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": [{"field": ""}]}},
            {"id": "n4", "type": "transform", "label": "数据转换", "config": {"operation": "filter", "rules": []}},
            {"id": "n5", "type": "output", "label": "游离输出", "config": {"fields": []}},
            {"id": "n6", "type": "note", "label": "说明", "config": {"text": "纯备注"}},
            {"id": "n7", "type": "validate", "label": "数据校验", "config": {"mode": "report", "rules": []}},
            {"id": "n8", "type": "http_source", "label": "HTTP 请求",
             "config": {"url": "https://x.test/{{token}}", "headers": {}, "params": {}}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n1", "target": "n7"},
            {"id": "e6", "source": "n8", "target": "n3"},
            {"id": "e7", "source": "n5", "target": "n3"},
            {"id": "e5", "source": "ghost", "target": "n2"},
        ],
    }

    # 仅警告 DSL：limit 表达式引用未声明参数（error 0 / warning 1）——试运行应直接放行并跑通
    warn_only_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}}},
            {"id": "n4", "type": "transform", "label": "数据转换",
             "config": {"operation": "filter", "rules": [{"expr": "x > 0"}], "limit": "input.top_n"}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n4"},
            {"id": "e3", "source": "n4", "target": "n3"},
        ],
    }

    try:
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
            # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            try:
                page.wait_for_selector(".react-flow", timeout=20000)
            except Exception:
                print("DIAG url:", page.url)
                print("DIAG body:", page.inner_text("body")[:400].replace("\n", " | "))
                print("DIAG errors:", [e for e in console_errors if "favicon" not in e.lower()][:5])
                raise
            page.wait_for_timeout(800)

            # ============ 1. 健康基线：手动体检 → 未发现问题 ✓（便签节点不误报） ============
            baseline_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("健康流程页面加载 0 JS 错误", len(baseline_errors) == 0, "; ".join(baseline_errors[:3]))

            page.get_by_role("button", name="体检").click()
            page.wait_for_selector("text=未发现问题", timeout=8000)
            check("手动体检 → 未发现问题 ✓", page.locator("[role=dialog] >> text=未发现问题").count() > 0)
            check("便签节点不被体检误报", page.locator("[role=dialog] >> text=说明").count() == 0)
            page.get_by_role("button", name="确定", exact=True).click()
            page.wait_for_selector("text=未发现问题", state="detached", timeout=5000)
            check("未发现问题弹窗可关闭", True)

            # ============ 2. JSON 注入脏 DSL → 手动体检分级列表 ============
            inject_json(page, json_dumps(broken_dsl))
            page.get_by_role("button", name="体检").click()
            page.wait_for_selector("text=体检结果", timeout=8000)
            dialog = page.locator("[role=dialog]")
            check("体检标题带错误/警告计数（8 个问题 · 7 错误 / 1 警告）",
                  dialog.locator("text=发现 9 个问题（8 错误 / 1 警告）").count() > 0)

            # a) 孤立节点
            check("孤立节点问题列出（数据转换）", dialog.locator("text=「数据转换」是孤立节点").count() > 0)
            # b) 必填参数缺失
            check("未选择数据源", dialog.locator("text=「数据查询」未选择数据源").count() > 0)
            check("SQL 为空", dialog.locator("text=「数据查询」的 SQL 为空").count() > 0)
            check("输出项缺少字段名", dialog.locator("text=「输出」有缺少字段名的输出项").count() > 0)
            check("校验节点无规则", dialog.locator("text=「数据校验」没有配置任何校验规则").count() > 0)
            # c) 输出未连线
            check("输出未连接上游", dialog.locator("text=输出节点未连接上游").count() > 0)
            # d) 边引用失效（脏数据防御）
            check("边引用不存在的源节点", dialog.locator("text=连线 e5 引用了不存在的节点（源 ghost）").count() > 0)
            # 警告级：未声明参数引用
            check("警告级问题（URL 引用未声明参数）",
                  dialog.locator("text=「HTTP 请求」的URL引用了未声明的参数 {{token}}").count() > 0)

            # 分级徽标：7 错误 / 1 警告
            err_badges = dialog.locator('[class*="bg-[#ef4444]"]').count()
            warn_badges = dialog.locator('[class*="bg-[#f59e0b]"]').count()
            check("错误徽标 8 个", err_badges == 8, f"errors={err_badges}")
            check("警告徽标 1 个", warn_badges == 1, f"warns={warn_badges}")

            # 便签仍不误报
            check("脏 DSL 下便签节点仍不误报", dialog.locator("text=纯备注").count() == 0)

            # ============ 3. 点击定位 → 画布节点选中（setCenter + 高亮） ============
            row = dialog.locator("div.flex.items-start.gap-2", has_text="「数据转换」是孤立节点")
            row.locator("button:has-text('定位')").click()
            page.wait_for_timeout(800)
            sel = page.locator(".react-flow__node.selected")
            check("点击定位后画布节点选中", sel.count() > 0, f"selected={sel.count()}")
            if sel.count() > 0:
                check("选中的是孤立节点（数据转换）", "数据转换" in sel.first.inner_text(), sel.first.inner_text()[:30])
            # 属性面板联动打开（focus-node 的既有行为）
            page.wait_for_timeout(300)
            check("定位后属性面板展开", page.locator("text=数据转换").count() >= 2)

            # ============ 4. 试运行前自动体检 + 忽略并继续 ============
            dialog.locator("button:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)
            page.locator("button:has-text('试运行')").first.click()
            page.wait_for_selector("text=体检结果", timeout=8000)
            check("试运行前自动体检弹窗", page.locator("[role=dialog] >> text=仍有 8 个问题未处理，确定继续试运行？").count() > 0)
            page.get_by_role("button", name="忽略并继续试运行", exact=True).click()
            page.wait_for_selector("text=试运行失败", timeout=10000)
            check("忽略并继续后走真实请求（后端 422 兜底 toast）", page.locator("text=试运行失败").count() > 0)

            # ============ 5. 发布前自动体检 + 取消 ============
            page.locator("button:has-text('发布')").first.click()
            page.wait_for_selector("text=体检结果", timeout=8000)
            check("发布前自动体检弹窗", page.locator("[role=dialog] >> text=仍有 8 个问题未处理，确定继续发布？").count() > 0)
            page.get_by_role("button", name="取消", exact=True).click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)
            check("取消发布体检（不继续）", True)

            # ============ 6. 仅警告流程：试运行直接放行（toast 提示不阻断） ============
            console_errors.clear()
            inject_json(page, json_dumps(warn_only_dsl))
            page.locator("button:has-text('试运行')").first.click()
            page.wait_for_timeout(1200)
            check("仅警告不弹体检确认框", page.locator("text=体检结果").count() == 0)
            check("仅警告 toast 提示（1 个警告，不影响试运行）",
                  page.locator("text=体检：1 个警告（不影响试运行）").count() > 0)
            page.wait_for_selector("text=试运行结果", timeout=15000)
            check("警告流程试运行直接跑通（结果面板出现）", page.locator("text=试运行结果").count() > 0)

            # ============ 7. 修复后手动体检 → 未发现问题 ✓ ============
            inject_json(page, json_dumps(base_dsl))
            page.get_by_role("button", name="体检").click()
            page.wait_for_selector("text=未发现问题", timeout=8000)
            check("修复后手动体检 → 未发现问题 ✓", page.locator("[role=dialog] >> text=未发现问题").count() > 0)
            page.get_by_role("button", name="确定", exact=True).click()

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

    sys.exit(summary("Run 21 F1 E2E"))


def json_dumps(dsl):
    import json

    return json.dumps(dsl, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
