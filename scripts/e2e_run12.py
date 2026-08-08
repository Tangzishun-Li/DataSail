#!/usr/bin/env python3
"""Run 12 E2E 冒烟：新功能逐项验证（新建带开始节点 / 模板创建 / 空画布引导 / 复制端口真实地址 /
运行前自动保存 / 试运行显示名+定位 / 浮点格式化 / 右键菜单 / 中文缩放控件 / 无水印 / 视口记忆）
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run12.py [base_url] [api_url]
"""
import sys
import json
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5176"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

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
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试数据源（SQLite 空文件）：debug-run 引擎要求至少一个数据源存在
    import os, tempfile
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e12_{int(time.time())}.db")
    open(tmp_db, "w").close()
    try:
        api("/api/datasources", "POST",
            {"name": "E2E12 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)
    except Exception as e:
        print("  [warn] 数据源创建失败:", e)

    # 专用测试流程：常量数据(2 行，含浮点噪声) → 输出（不依赖外部数据库，试运行确定可跑）
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["order_cnt", "amount"],
                        "rows": [{"order_cnt": 10, "amount": 100.5}, {"order_cnt": 20, "amount": 12779.609999999999}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    created = api("/api/flows", "POST", {"name": "E2E Run12 测试流", "description": "", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]

    # 空 DSL 流程（验证后端允许创建 + 空画布引导）
    empty = api("/api/flows", "POST", {"name": "E2E Run12 空流程", "description": "", "dsl": {"nodes": [], "edges": []}}, token=token)
    EMPTY_ID = empty["id"]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
            page = ctx.new_page()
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

            # ---- 1. 新建流程：空白模板自动带「开始」节点（主路径不再 422） ----
            page.click("button:has-text('新建流程')")
            page.fill("form input[placeholder*='流程名称']", "E2E 新建带开始节点")
            page.click("form button:has-text('创建并打开')")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            n_nodes = page.locator(".react-flow__node").count()
            check("新建流程自动带开始节点（主路径不再 422）", n_nodes == 1, f"nodes={n_nodes}")
            check("空画布无引导浮层（已有节点）", page.locator("text=从左侧节点库开始你的第一条数据流").count() == 0)

            # 返回列表
            page.click("button:has-text('返回')")
            page.wait_for_url("**/#/flows", timeout=10000)

            # ---- 2. 模板创建：查询 → 过滤 → 输出 ----
            page.click("button:has-text('新建流程')")
            page.fill("form input[placeholder*='流程名称']", "E2E 模板骨架")
            page.click("form .segmented:has-text('查询') , form button:has-text('查询 → 过滤 → 输出')")
            page.click("form button:has-text('创建并打开')")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            n_nodes = page.locator(".react-flow__node").count()
            check("模板创建：查询→过滤→输出 骨架 4 节点", n_nodes == 4, f"nodes={n_nodes}")
            page.click("button:has-text('返回')")
            page.wait_for_url("**/#/flows", timeout=10000)

            # ---- 3. 空画布引导 + 一键模板 ----
            page.goto(f"{BASE}/#/flows/{EMPTY_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1000)
            check("空画布引导浮层可见", page.locator("text=从左侧节点库开始你的第一条数据流").count() > 0)
            page.click("button:has-text('常量数据演示')")
            page.wait_for_timeout(1000)
            n_nodes = page.locator(".react-flow__node").count()
            check("空画布一键模板：常量→输出 2 节点", n_nodes == 2, f"nodes={n_nodes}")
            check("引导浮层已消失", page.locator("text=从左侧节点库开始你的第一条数据流").count() == 0)
            # 保存后再离开（避免未保存确认弹窗拦截后续导航）
            page.keyboard.press("ControlOrMeta+s")
            page.wait_for_timeout(1000)
            check("模板应用后保存成功（未保存标记消失）", page.locator("text=未保存").count() == 0)

            # ---- 4. 打开专用测试流程：试运行 + 显示名 + 定位 + 浮点格式化 ----
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1500)
            # 无水印
            check("React Flow 水印已隐藏", page.locator(".react-flow__attribution").count() == 0)
            # 中文缩放控件
            check("中文缩放控件（放大/缩小/适应画布）", page.locator("button[title*='放大']").count() > 0 and page.locator("button[title*='适应画布']").count() > 0)
            # 右键菜单：复制节点
            page.click(".react-flow__node >> nth=0", button="right")
            page.wait_for_timeout(300)
            check("节点右键菜单出现", page.locator("text=复制节点").count() > 0)
            page.click("text=复制节点")
            page.wait_for_timeout(500)
            n_nodes = page.locator(".react-flow__node").count()
            check("右键复制节点生效（2→3）", n_nodes == 3, f"nodes={n_nodes}")

            # 试运行（点击功能区「试运行」）——运行前自动保存
            page.click("button:has-text('试运行'):not([disabled])")
            page.wait_for_timeout(2500)
            check("试运行成功（结果面板出现）", page.locator("text=试运行结果").count() > 0)
            # 中间输出显示节点名（非裸 ID）
            check("中间输出显示节点显示名", page.locator("text=常量数据").count() >= 2)
            check("中间输出含 定位 按钮", page.locator("button:has-text('定位')").count() > 0)
            # 浮点格式化：12779.609999999999 → 12,779.61
            check("浮点噪声已格式化", page.locator("text=12,779.61").count() > 0)
            # 定位：点击定位按钮 → 画布节点被选中（class 含 selected）
            page.locator("button:has-text('定位')").first.click()
            page.wait_for_timeout(600)
            check("点击定位后画布节点选中", page.locator(".react-flow__node.selected").count() > 0)

            # ---- 5. 运行前自动保存（未保存修改 → 试运行先保存） ----
            # 先清空 viewport 记忆键不影响；直接改节点标签制造 dirty
            page.click(".react-flow__node >> nth=0")
            page.wait_for_timeout(300)
            # 属性面板改显示名
            page.fill("input[value='常量数据'] >> nth=0", "常量A") if page.locator("input[value='常量数据']").count() > 0 else None
            page.wait_for_timeout(300)
            dirty_before = page.locator("text=未保存").count()
            check("修改后出现「未保存」标记", dirty_before > 0)
            page.click("button:has-text('试运行'):not([disabled])")
            page.wait_for_timeout(2000)
            check("试运行前自动保存（未保存标记消失）", page.locator("text=未保存").count() == 0)

            # ---- 6. 发布 + 版本下拉复制真实地址 ----
            page.click("button:has-text('发布')")
            page.wait_for_timeout(1500)
            check("发布成功出现版本提示", page.locator("text=已发布 v1").count() > 0)
            # 再发布一次 → 版本历史下拉出现（≥2 版本）
            page.click("button:has-text('发布')")
            page.wait_for_timeout(1500)
            # 版本下拉 → 复制真实调用地址（含 /api/open/）
            page.click("text=版本历史")
            page.wait_for_timeout(500)
            page.click(".ds-pop button:has-text('v1')")
            page.wait_for_timeout(500)
            try:
                clip = page.evaluate("navigator.clipboard.readText()")
            except Exception:
                clip = ""
            check("版本下拉复制真实调用地址（非 #/open 死链）", f"/api/open/{FLOW_ID}/v1" in clip, clip)

            # ---- 7. 视口记忆 ----
            page.evaluate("localStorage.setItem('datasail:viewport:%d', JSON.stringify({x: 123, y: 456, zoom: 1.7}))" % FLOW_ID)
            page.reload()
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(800)
            # reload 后画布还在（视口恢复不崩）
            check("视口记忆恢复不崩溃（画布正常渲染）", page.locator(".react-flow__node").count() > 0)

            # ---- 0 JS 错误 ----
            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

            browser.close()
    finally:
        # 清理：删除测试流程
        try:
            api(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
            api(f"/api/flows/{EMPTY_ID}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
