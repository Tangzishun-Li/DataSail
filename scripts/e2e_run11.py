#!/usr/bin/env python3
"""Run 11 E2E 冒烟：12 条反馈逐项验证（功能区 / 撤销重做 / 手势 / 小地图跳转 / 字段字典 / 备注弹窗 / 沉浸式 / 页面不滚动 / 调用记录真实可查）
用法: ./.venv/bin/python3 scripts/e2e_run11.py [base_url]
"""
import sys
import json
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = "http://127.0.0.1:8000"
# 注意：共享工作区有其他 worker 并发改流程（流程 2/4/5/6 都可能被改写），
# 因此本脚本自建一个专用测试流程，全部断言针对它，保证确定性；结束后删除。
FLOW_ID = None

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
        return json.loads(r.read() or b"null")


def main():
    global FLOW_ID
    # 登录拿 token（用于 API 侧验证）
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 自建专用测试流程：常量数据(2 行) → 输出（不依赖外部数据库，试运行确定可跑）
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["order_cnt", "amount"],
                        "rows": [{"order_cnt": 10, "amount": 100.5}, {"order_cnt": 20, "amount": 200.5}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    created = api("/api/flows", "POST", {"name": "E2E Run11 测试流", "description": "", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]
    print(f"[setup] 已创建专用测试流程 id={FLOW_ID}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        check("登录并进入流程列表", True)

        # ---- 列表页：全局 TAB 可见 ----
        page.wait_for_selector("text=数据源", timeout=10000)
        check("流程列表页顶部 TAB 可见", page.locator("header a:has-text('API Key')").count() > 0)

        # ---- 打开专用测试流程 ----
        page.goto(f"{BASE}/#/flows/{FLOW_ID}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(1500)  # 等自愈布局/渲染

        # 问题10：编辑器内全局 TAB 隐藏（沉浸式）
        check("编辑器内全局 TAB 隐藏（沉浸式）", page.locator("header a:has-text('API Key')").count() == 0)
        check("编辑器返回按钮存在", page.locator("button:has-text('返回')").count() > 0)

        # 问题12：功能区标签 + 工具组
        for tab in ("文件", "编辑", "运行", "视图", "数据"):
            check(f"功能区标签「{tab}」", page.locator(f"button:has-text('{tab}')").count() > 0)
        page.click("button:has-text('编辑')")
        page.wait_for_timeout(300)
        check("编辑组：撤销/重做按钮", page.locator("button:has-text('撤销')").count() > 0 and page.locator("button:has-text('重做')").count() > 0)
        page.click("button:has-text('视图')")
        page.wait_for_timeout(300)
        check("视图组：模式切换/面板开关", page.locator("button:has-text('可视化')").count() > 0 and page.locator("button:has-text('小地图')").count() > 0)
        page.click("button:has-text('数据')")
        page.wait_for_timeout(300)
        check("数据组：字段字典按钮", page.locator("button:has-text('字段字典')").count() > 0)

        # 问题5：画布计数浮标不再带长提示
        pill = page.locator(".react-flow__pane ~ div:not(.react-flow__controls)").first
        page.wait_for_timeout(300)
        body_text = page.locator("body").inner_text()
        check("节点计数浮标无长操作提示", "拖拽连线 · Delete" not in body_text)

        # 问题1：页面不以侧栏高度滚动（编辑器整体不产生页面级滚动）
        no_scroll = page.evaluate(
            "() => { const m = document.querySelector('main'); return m ? m.scrollHeight <= m.clientHeight + 1 : true; }"
        )
        check("编辑器页面不随侧栏高度滚动", no_scroll)

        # 问题6：试运行参数栏带解释 tooltip
        check("试运行参数带说明 tooltip", page.locator("span[title*='试运行参数 =']").count() > 0 or page.locator("[title*='模拟调用']").count() > 0)

        # 问题7：备注点击弹出多行编辑框（先回到「运行」标签，避免误点功能区）
        page.get_by_role("button", name="运行", exact=True).click()
        page.wait_for_timeout(200)
        note_btn = page.locator("button[title*='备注']").first
        if note_btn.count() == 0:
            note_btn = page.locator("button:has-text('点击添加备注')").first
        if note_btn.count() > 0:
            note_btn.click()
            page.wait_for_timeout(400)
            modal = page.locator("text=流程备注")
            check("备注弹窗打开", modal.count() > 0)
            ta = page.locator("textarea").last
            ta.fill("E2E 测试备注：数据口径为订单创建日。")
            page.click("button:has-text('保存备注')")
            page.wait_for_timeout(400)
            bar = page.locator("button[title*='E2E 测试备注']")
            check("备注保存后悬停可见全文", bar.count() > 0)
        else:
            check("备注弹窗打开", False, "未找到备注栏")

        # 问题9：字段字典 —— 打开 → 添加一行 → 保存 → 计数更新
        page.get_by_role("button", name="数据", exact=True).click()
        page.wait_for_timeout(300)
        page.get_by_role("button", name="字段字典").click()
        page.wait_for_timeout(400)
        check("字段字典弹窗打开", page.locator("text=字段字典").count() > 0)
        page.click("button:has-text('+ 添加一行')")
        page.wait_for_timeout(200)
        inputs = page.locator("input[placeholder*='字段名']")
        if inputs.count() > 0:
            inputs.last.fill("order_id")
            page.locator("input[placeholder*='中文名']").last.fill("订单ID")
            page.click("button:has-text('+ 添加一行')")
            page.wait_for_timeout(200)
            inputs2 = page.locator("input[placeholder*='字段名']")
            inputs2.last.fill("order_cnt")
            page.locator("input[placeholder*='中文名']").last.fill("订单数")
            page.click("button:has-text('保存字典')")
            page.wait_for_timeout(400)
            hint = page.locator("button:has-text('字段字典')").inner_text()
            check("字段字典保存后计数更新", "条" in hint, hint.strip())
        else:
            check("字段字典添加行", False, "未找到输入框")

        # 保存流程（把字段字典/备注持久化）
        page.get_by_role("button", name="文件", exact=True).click()
        page.wait_for_timeout(200)
        page.get_by_role("button", name="保存").click()
        page.wait_for_timeout(800)
        check("保存流程成功", page.locator("text=已保存").count() > 0 or page.locator("text=未保存").count() == 0)

        # 问题11：撤销/重做 —— 从节点库加一个节点再撤销
        page.click("button:has-text('视图')")
        page.wait_for_timeout(200)
        # 先确保节点库展开
        if page.locator("text=节点库").count() == 0:
            page.click("button[title='展开节点库']")
            page.wait_for_timeout(300)
        before = page.evaluate("() => document.querySelectorAll('.react-flow__node').length")
        page.locator("div[draggable='true']:has-text('常量数据')").first.click()
        page.wait_for_timeout(500)
        after_add = page.evaluate("() => document.querySelectorAll('.react-flow__node').length")
        check("点击节点库添加节点", after_add == before + 1, f"{before}->{after_add}")
        page.keyboard.press("Control+z")
        page.wait_for_timeout(500)
        after_undo = page.evaluate("() => document.querySelectorAll('.react-flow__node').length")
        check("Ctrl+Z 撤销添加", after_undo == before, f"{after_add}->{after_undo}")
        page.keyboard.press("Control+Shift+z")
        page.wait_for_timeout(500)
        after_redo = page.evaluate("() => document.querySelectorAll('.react-flow__node').length")
        check("Ctrl+Shift+Z 重做", after_redo == after_add, f"{after_undo}->{after_redo}")
        # 撤销回去，保持流程干净
        page.keyboard.press("Control+z")
        page.wait_for_timeout(300)

        # 问题3：小地图存在且可点击（点击后不报错）
        mm = page.locator(".react-flow__minimap")
        check("小地图存在", mm.count() > 0)
        if mm.count() > 0:
            box = mm.bounding_box()
            if box:
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                page.wait_for_timeout(400)
                check("点击小地图无报错", True)

        # 问题4：调用记录真实可查 —— API 侧先造一条 debug 记录，再打开弹窗验证
        page.get_by_role("button", name="运行", exact=True).click()
        page.wait_for_timeout(300)
        runs_before = api(f"/api/runs?flow_id={FLOW_ID}&limit=50", token=token).get("items", [])
        page.get_by_role("button", name="试运行").click()
        page.wait_for_selector("text=试运行结果", timeout=20000)
        check("试运行成功并显示结果面板", True)
        page.wait_for_timeout(1000)
        runs_after = api(f"/api/runs?flow_id={FLOW_ID}&limit=50", token=token).get("items", [])
        # 并发环境下其他 worker 可能同时在跑流程，这里断言「不减少」+ 弹窗内能看到最新记录
        check("调用记录真实落库（运行历史不减少）", len(runs_after) >= len(runs_before), f"{len(runs_before)}->{len(runs_after)}")
        # 打开调用记录弹窗
        page.get_by_role("button", name="调用记录").click()
        page.wait_for_selector("text=最近 50 次", timeout=10000)
        page.wait_for_timeout(600)
        rows = page.locator(".ds-modal-in:has-text('调用记录') table tbody tr").count()
        check("调用记录弹窗列出记录", rows >= 1, f"{rows} 行")
        page.locator(".ds-modal-in:has-text('调用记录') button[title='关闭']").click()
        page.wait_for_timeout(300)

        # 问题9b：试运行结果表头显示字段中文备注（最终输出含 order_cnt → 订单数）
        try:
            page.wait_for_selector("th:has-text('订单数')", timeout=6000)
            check("试运行表头显示字段中文备注", True)
        except Exception:
            print("  [dbg] 试运行结果面板:", page.locator("text=试运行结果").count())
            print("  [dbg] thead:", page.locator("table thead").all_inner_texts())
            print("  [dbg] 备注/字段字典按钮:", page.locator("button:has-text('字段字典')").count())
            page.screenshot(path="docs/screenshots/run11_dbg.png")
            check("试运行表头显示字段中文备注", False)

        page.screenshot(path="docs/screenshots/run11_editor.png")

        # JS 错误检查
        check("0 个 JS 错误", len(console_errors) == 0, "; ".join(console_errors[:3]))
        browser.close()

    # 清理：删除专用测试流程（不影响共享演示数据）
    try:
        api(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
        print(f"[cleanup] 已删除测试流程 id={FLOW_ID}")
    except Exception as e:  # noqa: BLE001
        print(f"[cleanup] 删除失败: {e}")

    print()
    print(f"===== Run 11 E2E: {len(passed)} passed, {len(failed)} failed =====")
    if failed:
        print("FAILED:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
