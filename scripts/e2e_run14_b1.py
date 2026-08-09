#!/usr/bin/env python3
"""Run 14 E2E 冒烟：UI-B1 发布/试运行前「体检」面板 逐项验证

覆盖：带问题的流程（孤立节点/未选数据源/SQL 为空[未保存态]/必填项缺失）点「试运行」→
自动弹出「体检结果」面板（问题列表含节点名+描述）→ 点「定位」直达画布节点 →
「忽略并继续」放行 → 健康流程（常量→输出）无问题直接放行不打断 → 发布同样触发体检。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5190"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8020"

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

    # 有问题的流程：start → sql_source(未选数据源) → output，外加一个孤立 transform
    # 注：SQL 为空无法落库（后端 sqlguard 拒绝），体检的「SQL 为空」分支用 JSON 编辑器未保存态验证
    broken_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始",
             "config": {"params": [{"name": "status", "type": "string", "required": True,
                                    "default": None, "description": ""}]}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            {"id": "n4", "type": "transform", "label": "数据转换", "config": {"operation": "filter", "rules": [{"expr": ""}]}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    broken = api("/api/flows", "POST", {"name": "B1 体检问题流程", "description": "", "dsl": broken_dsl}, token=token)
    broken_id = broken["id"]

    # 健康流程：常量数据 → 输出（无 start 也能跑）
    good_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["name", "amount"], "rows": [{"name": "示例", "amount": 100}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    good = api("/api/flows", "POST", {"name": "B1 体检健康流程", "description": "", "dsl": good_dsl}, token=token)
    good_id = good["id"]

    created_ids = [broken_id, good_id]
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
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

            # ============ 0. JSON 编辑器把 SQL 清空（未保存态）→ 试运行应报「SQL 为空」 ============
            page.goto(f"{BASE}/#/flows/{broken_id}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.click("text=视图")
            page.click("text=JSON")
            # C5 后 JSON 编辑器为 CodeMirror（.cm-content），不再是 textarea；
            # 编辑内容以 API 返回的 DSL 为准构造（inner_text 往返会破坏 JSON 尾部），经剪贴板写入
            page.wait_for_selector(".cm-content", timeout=8000)
            dsl_doc = api(f"/api/flows/{broken_id}/dsl", token=token)
            for n in dsl_doc.get("nodes", []):
                if n.get("type") == "sql_source":
                    n.setdefault("config", {})["sql"] = ""
            new_json = json.dumps(dsl_doc, ensure_ascii=False)
            page.locator(".cm-content").click()
            page.keyboard.press("Meta+A")
            page.evaluate("(t) => navigator.clipboard.writeText(t)", new_json)
            page.keyboard.press("Meta+V")
            page.click("button:has-text('应用并回到画布')")
            page.wait_for_selector(".react-flow", timeout=10000)
            page.click("text=运行")  # JSON 编辑后功能区停在「视图」，切回「运行」才有试运行按钮
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=体检结果", timeout=8000)
            modal0 = page.locator(".ds-modal-in").inner_text()
            check("未保存的 SQL 清空 → 体检报「SQL 为空」", "SQL 为空" in modal0)
            check("同一节点同时报「未选择数据源」", "未选择数据源" in modal0)
            page.click("button:has-text('关闭')")
            page.reload()  # 回到落库状态（SELECT 1）
            page.wait_for_selector(".react-flow", timeout=15000)

            # ============ 1. 问题流程：试运行 → 体检面板 ============
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=体检结果", timeout=8000)
            check("问题流程点试运行弹出「体检结果」面板", True)

            body_text = page.locator(".ds-modal-in").inner_text()
            for needle in ["未选择数据源", "孤立节点", "未填写的过滤规则"]:
                check(f"体检列表包含：{needle}", needle in body_text, "" if needle in body_text else body_text[:200])
            check("体检列表显示节点名「数据转换」", "数据转换" in body_text)
            check("面板标题带问题计数", "3 个问题" in body_text)

            # ============ 2. 点击「定位」直达画布节点 ============
            # 找「孤立节点」问题行里的「定位」按钮（数据转换 n4）
            iso_row = page.locator(".ds-modal-in .flex.items-start", has_text="孤立节点")
            iso_row.locator("button:has-text('定位')").click()
            page.wait_for_timeout(900)  # 等待 setCenter 动画
            selected = page.locator(".react-flow__node.selected")
            check("点「定位」后画布节点被选中", selected.count() >= 1 and "数据转换" in selected.first.inner_text(),
                  selected.first.inner_text() if selected.count() else "no selected node")

            # ============ 3. 「忽略并继续」放行 → 后端失败 flash ============
            # 先填必填参数 status（否则停在参数校验，到不了后端）
            page.locator("input.input").first.fill("PAID")
            page.click("button:has-text('忽略并继续试运行')")
            page.wait_for_timeout(1200)
            modal_gone = page.locator("text=体检结果").count() == 0
            check("忽略并继续后面板关闭", modal_gone)
            # 后端因数据源缺失报错 → flash 顶部错误（证明放行到后端了）
            page.wait_for_selector("text=试运行失败", timeout=10000)
            check("放行后后端执行并给出失败原因", True)

            # ============ 4. 发布同样触发体检 ============
            page.click("button:has-text('发布')")
            page.wait_for_selector("text=体检结果", timeout=8000)
            check("问题流程点发布同样弹出体检面板", True)
            page.click("button:has-text('关闭')")
            page.wait_for_timeout(400)
            check("关闭面板后画布仍在", page.locator(".react-flow").count() == 1)

            # ============ 5. 健康流程：试运行/发布直接放行，不弹面板 ============
            page.goto(f"{BASE}/#/flows/{good_id}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=试运行结果", timeout=10000)
            check("健康流程试运行不弹体检面板", page.locator("text=体检结果").count() == 0)
            page.wait_for_timeout(600)
            check("试运行结果含常量数据行", "示例" in page.inner_text("body"))

            page.click("button:has-text('发布')")
            page.wait_for_selector("text=已发布 v1", timeout=10000)
            check("健康流程发布不弹体检面板", page.locator("text=体检结果").count() == 0)
            check("健康流程发布成功", page.locator("text=已发布 v1").count() > 0)

            # 排除刻意制造的 400（忽略并继续 → 后端报数据源缺失）与 favicon
            real_errors = [e for e in console_errors
                           if "favicon" not in e.lower() and "failed to load resource" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()

        # ============ 6. 后端校验不回归：健康流程 debug-run 真能跑 ============
        run = api(f"/api/flows/{good_id}/debug-run", "POST", {"params": {}}, token=token)
        check("健康流程后端试运行成功", run.get("output", {}).get("records") == [{"name": "示例", "amount": 100}],
              str(run.get("output"))[:80])
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
