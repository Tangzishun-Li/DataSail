#!/usr/bin/env python3
"""Run 16 E2E 冒烟：B4 未保存离开弹窗三选一（保存并离开 / 放弃修改并离开 / 取消）

覆盖：
1) 编辑器修改名称（dirty）后点返回 → 弹出三按钮确认框；
2) 取消 → 弹窗关闭、留在编辑器、不保存；
3) 保存并离开 → 落库成功并跳回 /flows，API 侧名称已更新；
4) 放弃修改并离开 → 直接跳回 /flows，API 侧名称未变；
5) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run16_b4.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    stamp = str(int(time.time()))
    name0 = f"B4冒烟-{stamp}"
    name1 = f"B4冒烟-改名-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        # ============ 1. 造一个临时流程 ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        def flow_name():
            return api(f"/api/flows/{fid}", token=token).get("name")

        # ============ 2. 修改名称 → dirty → 返回 → 三按钮弹窗 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector("input[placeholder='流程名称']", timeout=10000)
        # 等 load 完全结束（画布出现节点 = dsl 已 set，否则 load 的 setName 会覆盖输入）
        page.wait_for_selector(".react-flow__node", timeout=10000)
        name_input = page.locator("input[placeholder='流程名称']")
        name_input.fill(name1)
        check("修改名称后输入框生效", name_input.input_value() == name1, name_input.input_value())

        page.click("button[title='返回流程列表']")
        dialog = page.locator(".ds-modal-in")
        dialog.wait_for(timeout=5000)
        check("未保存弹窗出现", dialog.count() > 0)
        check("弹窗标题为「有未保存的修改」", dialog.locator("text=有未保存的修改").count() > 0)

        btns = dialog.locator("button")
        texts = [b.inner_text().strip() for b in btns.all()]
        check("弹窗含「保存并离开」", "保存并离开" in texts, str(texts))
        check("弹窗含「放弃修改并离开」", "放弃修改并离开" in texts, str(texts))
        check("弹窗含「取消」", "取消" in texts, str(texts))

        # ============ 3. 取消 → 留在编辑器、不保存 ============
        dialog.locator("button:has-text('取消')").first.click()
        dialog.wait_for(state="detached", timeout=5000)
        check("取消后弹窗关闭", page.locator(".ds-modal-in").count() == 0)
        check("取消后仍在编辑器", f"/#/flows/{fid}" in page.url)
        check("取消后未保存", flow_name() == name0, flow_name())

        # ============ 4. 保存并离开 → 落库 + 跳回列表 ============
        name2 = name1 + "-保存"
        name_input.fill(name2)  # 改成新值，确保重新 dirty
        page.click("button[title='返回流程列表']")
        page.locator(".ds-modal-in").wait_for(timeout=5000)
        page.locator(".ds-modal-in button:has-text('保存并离开')").click()
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("保存并离开后回到列表页", "/#/flows" in page.url)
        check("保存并离开后 API 名称已更新", flow_name() == name2, flow_name())

        # ============ 5. 放弃修改并离开 → 不落库 + 跳回列表 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector("input[placeholder='流程名称']", timeout=10000)
        page.wait_for_selector(".react-flow__node", timeout=10000)
        ni = page.locator("input[placeholder='流程名称']")
        ni.fill(name0 + "-未保存")
        page.click("button[title='返回流程列表']")
        page.locator(".ds-modal-in").wait_for(timeout=5000)
        page.locator(".ds-modal-in button:has-text('放弃修改并离开')").click()
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("放弃修改并离开后回到列表页", "/#/flows" in page.url)
        check("放弃修改并离开后 API 名称未变", flow_name() == name2, flow_name())

        # ============ 6. 清理 + JS 错误检查 ============
        api(f"/api/flows/{fid}", "DELETE", token=token)
        check("临时流程已清理", True)

        real_errors = [e for e in js_errors if "favicon" not in e.lower()]
        check("全程无 JS 错误", len(real_errors) == 0 and len(page_errors) == 0,
              "; ".join((real_errors + page_errors)[:3]))
        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
