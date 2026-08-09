#!/usr/bin/env python3
"""Run 20 E2E 冒烟：C7 试运行参数预设——命名保存一键重跑（交互优化）

覆盖（对账/巡检/日报场景「同一组参数反复试运行」的减步骤闭环）：
1) 声明参数流程：参数栏出现「保存为预设 / 预设下拉 / 管理」；
2) 填参数 → 保存为预设（默认名「预设 1」）→ localStorage 落盘（key 按 flow_id 隔离）；
3) 改参数 → 预设下拉一键回填 → 自动重跑（试运行结果面板出现，参数还原）；
4) 刷新页面 → 预设仍在（localStorage 持久化）；
5) 重名保存 → 「覆盖」确认弹窗 → 覆盖后仍 1 条；
6) 流程隔离：另一流程的预设下拉为「无预设」（互不串扰）；
7) 管理弹窗删除预设（带确认）→ 下拉回到「无预设」；
8) 删除流程 → 该流程 localStorage 预设 key 一并清理（不留垃圾）；
9) 全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_c7.py [base_url] [api_url]
"""
import json
import sys
import time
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
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    stamp = str(int(time.time()))
    name_a = f"C7流程A-{stamp}"
    name_b = f"C7流程B-{stamp}"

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

        # ============ 1. 造两个临时流程（A 声明参数 / B 不声明） ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        dsl_a = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": [
                    {"name": "status", "type": "string", "required": True, "default": None},
                    {"name": "page", "type": "integer", "required": False, "default": None},
                ]}, "position": {"x": 40, "y": 200}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 320, "y": 200}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        f_a = api("/api/flows", "POST", {"name": name_a, "description": "", "dsl": dsl_a}, token)
        fid_a = f_a.get("id")
        check("创建临时流程 A（声明参数）", bool(fid_a), f"id={fid_a}")
        f_b = api("/api/flows", "POST", {
            "name": name_b, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid_b = f_b.get("id")
        check("创建临时流程 B（未声明参数）", bool(fid_b), f"id={fid_b}")
        key_a = f"ds_params_preset_{fid_a}"
        key_b = f"ds_params_preset_{fid_b}"

        try:
            # ============ 2. 进入流程 A：参数栏带预设控件 ============
            page.goto(BASE + f"/#/flows/{fid_a}")
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_selector('button:has-text("保存为预设")', timeout=5000)
            page.wait_for_selector('button:has-text("无预设")', timeout=5000)
            check("参数栏出现「保存为预设」与预设下拉（无预设态）", True)

            # ============ 3. 填参数 → 保存为预设（默认名「预设 1」） ============
            page.locator('input[placeholder="string"]').fill("PAID")
            page.locator('input[placeholder="integer"]').fill("1")
            page.click('button:has-text("保存为预设")')
            page.wait_for_selector('input[placeholder="预设名称（默认「预设 N」）"]', timeout=5000)
            draft = page.locator('input[placeholder="预设名称（默认「预设 N」）"]').input_value()
            check("保存弹窗默认命名「预设 1」", draft == "预设 1", draft)
            page.locator('.ds-modal-in:has(input[placeholder="预设名称（默认「预设 N」）"]) button:has-text("保存")').click()
            page.wait_for_selector("text=已保存预设「预设 1」", timeout=5000)
            raw1 = page.evaluate(f"localStorage.getItem('{key_a}')")
            list1 = json.loads(raw1) if raw1 else []
            check(
                "localStorage 落盘 1 条预设且参数正确",
                len(list1) == 1 and list1[0]["name"] == "预设 1" and list1[0]["params"] == {"status": "PAID", "page": 1},
                str(list1),
            )
            page.wait_for_selector('button:has-text("参数预设")', timeout=5000)
            check("保存后下拉 placeholder 变为「参数预设」", True)

            # ============ 4. 改参数 → 一键回填 → 自动重跑 ============
            page.locator('input[placeholder="string"]').fill("REFUNDED")
            page.locator('input[placeholder="integer"]').fill("2")
            page.click('button[data-testid="ds-select"]:has-text("参数预设")')
            page.wait_for_selector('.ds-pop button:has-text("预设 1")', timeout=5000)
            page.click('.ds-pop button:has-text("预设 1")')
            page.wait_for_selector("text=试运行结果", timeout=15000)
            check("选中预设自动触发试运行（结果面板出现）", True)
            page.wait_for_timeout(300)
            v_status = page.locator('input[placeholder="string"]').input_value()
            v_page = page.locator('input[placeholder="integer"]').input_value()
            check("参数一键回填为预设值 PAID / 1", v_status == "PAID" and v_page == "1", f"status={v_status}, page={v_page}")

            # ============ 5. 刷新仍在（localStorage 持久化） ============
            page.reload()
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_selector('button:has-text("参数预设")', timeout=5000)
            page.click('button[data-testid="ds-select"]:has-text("参数预设")')
            page.wait_for_selector('.ds-pop button:has-text("预设 1")', timeout=5000)
            check("刷新后预设下拉仍可展开且含「预设 1」", True)
            # 再点一次触发器收起下拉，避免遮挡后续操作
            page.click('button[data-testid="ds-select"]:has-text("参数预设")')

            # ============ 6. 重名保存 → 覆盖确认 → 仍 1 条且参数更新 ============
            page.locator('input[placeholder="string"]').fill("PAID2")
            page.click('button:has-text("保存为预设")')
            page.wait_for_selector('input[placeholder="预设名称（默认「预设 N」）"]', timeout=5000)
            page.locator('input[placeholder="预设名称（默认「预设 N」）"]').fill("预设 1")
            page.locator('.ds-modal-in:has(input[placeholder="预设名称（默认「预设 N」）"]) button:has-text("保存")').click()
            page.wait_for_selector("text=覆盖预设", timeout=5000)
            check("重名保存弹出「覆盖预设」确认", True)
            page.locator('.ds-modal-in:has-text("已存在同名预设") button:has-text("覆盖")').click()
            page.wait_for_selector("text=已保存预设「预设 1」", timeout=5000)
            raw2 = page.evaluate(f"localStorage.getItem('{key_a}')")
            list2 = json.loads(raw2) if raw2 else []
            check(
                "覆盖后仍 1 条且参数为最新 PAID2",
                len(list2) == 1 and list2[0]["params"].get("status") == "PAID2",
                str(list2),
            )

            # ============ 7. 流程隔离：B 的预设下拉为「无预设」 ============
            page.goto(BASE + f"/#/flows/{fid_b}")
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_selector('button:has-text("无预设")', timeout=5000)
            raw_b = page.evaluate(f"localStorage.getItem('{key_b}')")
            check("流程 B 预设为空（与 A 互不串扰）", raw_b is None, str(raw_b))
            page.goto(BASE + f"/#/flows/{fid_a}")
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_selector('button:has-text("参数预设")', timeout=5000)
            check("切回流程 A 预设仍在", True)

            # ============ 8. 管理弹窗删除预设（带确认） ============
            page.click('button:has-text("管理")')
            page.wait_for_selector("text=管理参数预设", timeout=5000)
            page.wait_for_selector('.ds-modal-in button:has-text("删除")', timeout=5000)
            page.locator('.ds-modal-in:has-text("管理参数预设") button:has-text("删除")').click()
            page.wait_for_selector("text=删除预设", timeout=5000)
            check("删除预设弹出确认", True)
            page.locator('.ds-modal-in:has-text("确定删除预设") button:has-text("删除")').click()
            page.wait_for_selector("text=已删除预设「预设 1」", timeout=5000)
            raw3 = page.evaluate(f"localStorage.getItem('{key_a}')")
            list3 = json.loads(raw3) if raw3 else []
            check("删除后 localStorage 预设清空", list3 == [], str(list3))
            page.keyboard.press("Escape")  # 关闭管理弹窗
            page.wait_for_selector("text=管理参数预设", state="detached", timeout=5000)
            page.wait_for_selector('button:has-text("无预设")', timeout=5000)
            check("删除后下拉回到「无预设」", True)

            # ============ 8.5 未声明参数流程（JSON 模式）同样支持预设 ============
            page.goto(BASE + f"/#/flows/{fid_b}")
            page.wait_for_selector("text=试运行参数", timeout=10000)
            page.wait_for_selector('input[placeholder*="status"]', timeout=5000)
            page.locator('input[placeholder*="status"]').fill('{"status": "PAID", "page": 1}')
            page.click('button:has-text("保存为预设")')
            page.wait_for_selector('input[placeholder="预设名称（默认「预设 N」）"]', timeout=5000)
            page.locator('.ds-modal-in:has(input[placeholder="预设名称（默认「预设 N」）"]) button:has-text("保存")').click()
            page.wait_for_selector("text=已保存预设「预设 1」", timeout=5000)
            rawb = page.evaluate(f"localStorage.getItem('{key_b}')")
            listb = json.loads(rawb) if rawb else []
            check(
                "JSON 模式：预设落盘且保留原始 JSON 文本",
                len(listb) == 1 and listb[0]["json"] == '{"status": "PAID", "page": 1}',
                str(listb),
            )
            # 改 JSON → 一键回填 → 自动运行
            page.locator('input[placeholder*="status"]').fill('{"status": "REFUNDED"}')
            page.click('button[data-testid="ds-select"]:has-text("参数预设")')
            page.wait_for_selector('.ds-pop button:has-text("预设 1")', timeout=5000)
            page.click('.ds-pop button:has-text("预设 1")')
            page.wait_for_selector("text=试运行结果", timeout=15000)
            check("JSON 模式：选中预设自动触发试运行", True)
            page.wait_for_timeout(300)
            vj = page.locator('input[placeholder*="status"]').input_value()
            check("JSON 模式：参数一键回填为预设 JSON", vj == '{"status": "PAID", "page": 1}', vj)

            # ============ 9. 删除流程 → 预设 key 一并清理（当前在流程 B） ============
            page.click("text=文件")
            page.wait_for_selector('button:has-text("删除")', timeout=5000)
            page.locator('.flex.h-11 button:has-text("删除")').click()
            page.wait_for_selector("text=删除流程", timeout=5000)
            page.locator('.ds-modal-in:has-text("删除后流程") button:has-text("删除")').click()
            page.wait_for_url("**/#/flows", timeout=10000)
            raw4 = page.evaluate(f"localStorage.getItem('{key_b}')")
            check("删除流程后其预设 localStorage key 已清理", raw4 is None, str(raw4))
        finally:
            # ============ 清理 ============
            for fid in (fid_a, fid_b):
                try:
                    api(f"/api/flows/{fid}", "DELETE", token=token)
                    print(f"  INFO 已删除临时流程 id={fid}")
                except Exception as e:
                    print(f"  WARN 清理失败: {e}")

        # ============ 10. JS 错误 ============
        time.sleep(1)
        check("全程 0 JS console error", len(js_errors) == 0, f"{len(js_errors)} 条: {js_errors[:3]}")
        check("全程 0 pageerror", len(page_errors) == 0, f"{len(page_errors)} 条: {page_errors[:3]}")

        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    for n in failed:
        print(f"  FAILED: {n}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
