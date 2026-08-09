#!/usr/bin/env python3
"""Run 14 E2E 冒烟：数据源编辑（PATCH + 编辑弹窗 + 引用流程提示）

覆盖：数据源卡片「编辑」按钮 → 弹窗预填表单（密码留空提示）→ 改名保存 →
保存后提示引用该数据源的流程 → 卡片展示更新 → 无 JS 错误。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"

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
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试数据源（PostgreSQL 类型，展示主机/端口/密码字段；不做真实连接）
    ds = api("/api/datasources", "POST",
             {"name": "E2E14 演示库", "db_type": "postgresql", "host": "10.0.0.9", "port": 5432,
              "database": "e2edb", "username": "e2euser", "password": "E2EPass!1", "options": {}}, token=token)
    DS_ID = ds["id"]

    # 引用该数据源的专用测试流程
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": DS_ID, "sql": "SELECT 1 AS id", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    created = api("/api/flows", "POST",
                  {"name": "E2E14 引用流程", "description": "", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]

    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：PATCH 密码留空 = 不变 ============
        r = api(f"/api/datasources/{DS_ID}", "PATCH", {"name": "E2E14 演示库-API改", "password": ""}, token=token)
        check("PATCH 改名成功且不回显密码", r["name"] == "E2E14 演示库-API改" and "password" not in r)
        # 改回原名，供 UI 阶段使用
        api(f"/api/datasources/{DS_ID}", "PATCH", {"name": "E2E14 演示库"}, token=token)

        refs = api(f"/api/datasources/{DS_ID}/flows", token=token)
        check("引用流程接口返回引用它的流程", [f["name"] for f in refs] == ["E2E14 引用流程"], str(refs))

        # ============ 2. UI：编辑弹窗 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 数据源页：卡片 + 编辑按钮
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=E2E14 演示库", timeout=10000)
            check("数据源卡片展示", page.locator("text=E2E14 演示库").count() >= 1)
            card = page.locator(".card", has_text="E2E14 演示库")
            check("卡片上有「编辑」按钮", card.locator("button:has-text('编辑')").count() == 1)
            check("卡片上有「测试连接」和「删除」", card.locator("button:has-text('测试连接')").count() == 1
                  and card.locator("button:has-text('删除')").count() == 1)

            # 打开编辑弹窗
            card.locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑数据源", timeout=8000)
            check("编辑弹窗标题含数据源名", page.locator("text=编辑数据源「E2E14 演示库」").count() >= 1)
            name_val = page.input_value('input[placeholder="名称（必填）"]')
            check("表单预填名称", name_val == "E2E14 演示库", name_val)
            host_val = page.input_value('input[placeholder="主机"]')
            check("表单预填主机/端口", host_val == "10.0.0.9"
                  and page.input_value('input[placeholder="端口"]') == "5432", host_val)
            check("编辑模式密码留空提示", page.locator('input[placeholder="密码（留空则保持原密码不变）"]').count() == 1)
            check("编辑模式有留空说明文案", page.locator("text=修改连接信息后").count() >= 1)

            # 改名保存 → 提示引用流程
            page.fill('input[placeholder="名称（必填）"]', "E2E14 演示库-改")
            page.click("button[type=submit]")
            page.wait_for_selector("text=已保存", timeout=8000)
            check("保存后提示引用该数据源的流程", page.locator("text=E2E14 引用流程").count() >= 1)
            check("提示文案含流程引用说明", page.locator("text=被 1 个流程引用").count() >= 1)

            # 弹窗关闭、卡片更新
            page.wait_for_selector("text=编辑数据源", state="detached", timeout=8000)
            check("保存后弹窗关闭", page.locator("text=编辑数据源").count() == 0)
            check("卡片展示更新后的名称", page.locator("text=E2E14 演示库-改").count() >= 1)

            # 再次打开编辑：新名称已生效
            page.locator(".card", has_text="E2E14 演示库-改").locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑数据源", timeout=8000)
            check("二次编辑预填新名称", page.input_value('input[placeholder="名称（必填）"]') == "E2E14 演示库-改")
            page.keyboard.press("Escape")
            page.wait_for_selector("text=编辑数据源", state="detached", timeout=8000)

            # 新增入口仍在
            check("「新增数据源」按钮可用", page.locator("button:has-text('新增数据源')").count() == 1)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        # 清理：删除测试流程 + 数据源
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
        try:
            api(f"/api/datasources/{DS_ID}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
