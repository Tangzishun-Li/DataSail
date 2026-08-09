#!/usr/bin/env python3
"""E1 数据校验节点 E2E 冒烟：节点库注册 / 属性面板规则编辑器（字段下拉+模式单选）/
report+rows 两模式试运行输出 / 非法规则配置 422 拦截。

用法: <请帖venv>/python3 scripts/e2e_run20_e1.py [base_url] [api_url]
"""
import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5181"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"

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
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return {"_http_error": e.code, "detail": json.loads(raw).get("detail", raw.decode()[:300])}
        except Exception:
            return {"_http_error": e.code, "detail": raw.decode()[:300]}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 清理历史残留
    for f in api("/api/flows", token=token) or []:
        if f["name"].startswith("E1 "):
            try:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
            except Exception:
                pass
    print("[setup] 已清理历史测试流程")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=15000)
        check("登录并进入流程列表", True)

        # ---- 新建流程 ----
        page.wait_for_selector("text=从模板新建", timeout=10000)
        page.click("button:has-text('新建流程')")
        page.fill("form input[placeholder*='流程名称']", "E1 数据校验冒烟")
        page.click("button:has-text('创建并打开')")
        page.wait_for_url("**/#/flows/*", timeout=15000)
        page.wait_for_selector(".react-flow", timeout=15000)
        flow_id = int(page.url.rstrip("/").split("/")[-1])
        print(f"[setup] 流程 id={flow_id}")

        # ---- 节点库注册：搜索「数据校验」并点击添加 ----
        palette_search = page.locator("input[placeholder*='搜索节点']").first
        palette_search.fill("数据校验")
        page.wait_for_timeout(300)
        palette_item = page.locator("[data-node-type='validate']")
        check("节点库已注册「数据校验」", palette_item.count() == 1)
        palette_item.click()
        page.wait_for_timeout(600)
        check(
            "点击节点库添加校验节点到画布",
            page.locator(".react-flow__node", has_text="数据校验").count() >= 1,
        )
        palette_search.fill("")

        # ---- JSON 双轨搭建：常量 → 校验 → 输出（report 模式，2 条规则） ----
        page.click("button:has-text('视图')")
        page.wait_for_timeout(300)
        page.click("button:has-text('JSON')")
        page.wait_for_selector(".cm-content", timeout=10000)

        def cm_fill(text: str):
            page.locator(".cm-content").click()
            page.keyboard.press("Meta+a")
            page.keyboard.type(text, delay=1)

        dsl = {
            "nodes": [
                {"id": "c1", "type": "constant", "label": "常量数据", "config": {
                    "fields": ["sku", "qty", "status"],
                    "rows": [
                        {"sku": "A-1", "qty": 10, "status": "PAID"},
                        {"sku": "B-2", "qty": -3, "status": "PAID"},
                        {"sku": "C-3", "qty": 5, "status": "HOLD"},
                    ],
                }},
                {"id": "v1", "type": "validate", "label": "数据校验", "config": {
                    "mode": "report",
                    "rules": [
                        {"field": "qty", "type": "range", "params": {"min": 0}, "msg": "数量不能为负"},
                        {"field": "status", "type": "enum", "params": {"values": ["PAID", "REFUNDED"]}},
                    ],
                }},
                {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "c1", "target": "v1"},
                {"id": "e2", "source": "v1", "target": "o1"},
            ],
        }
        cm_fill(json.dumps(dsl, ensure_ascii=False))
        page.click("button:has-text('应用并回到画布')")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.keyboard.press("Control+s")
        page.wait_for_timeout(800)
        check("JSON 搭建 常量→校验→输出 并保存", True)

        # ---- 属性面板：选中校验节点，验证规则编辑器 ----
        vnode = page.locator(".react-flow__node", has_text="数据校验").first
        vbox = vnode.bounding_box()
        assert vbox
        page.mouse.click(vbox["x"] + 60, vbox["y"] + 30)
        page.wait_for_selector("text=输出模式", timeout=5000)
        page.wait_for_selector("text=校验规则", timeout=5000)
        check("属性面板显示 输出模式 + 校验规则 编辑器", True)
        # 模式单选：当前 report 高亮
        report_btn = page.locator("button:has-text('校验报告')").first
        check("模式单选默认「校验报告」", "btn-primary" in (report_btn.get_attribute("class") or ""))
        # 规则行：2 条（以「失败提示」输入框计数，placeholder 常驻）
        msg_inputs = page.locator("input[placeholder*='失败提示']")
        check("属性面板显示 2 条规则行", msg_inputs.count() == 2, f"rules={msg_inputs.count()}")
        # 第一条规则行的字段下拉（容器 = msg 输入框的父级）：点开应看到上游字段 sku/qty/status
        first_rule = msg_inputs.first.locator("xpath=..")
        fsel = first_rule.locator("[data-testid='ds-select']").first
        fsel.click()
        page.wait_for_timeout(300)
        check("字段下拉出现（含「自定义字段…」入口）", page.locator("text=自定义字段…").count() > 0)
        check("字段下拉含上游字段 sku/qty/status", page.locator("text=sku").count() > 0 and page.locator("text=qty").count() > 0)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- 试运行（report 模式） ----
        page.click("button:has-text('运行')")
        page.wait_for_timeout(300)
        page.click("button:has-text('试运行')")
        page.wait_for_selector("table", timeout=15000)
        page.wait_for_timeout(1200)
        body_text = page.locator("table").inner_text()
        check("报告含 qty 规则行", "qty" in body_text)
        check("报告含 status 规则行", "status" in body_text)
        check("报告含通过/失败数", "2" in body_text and "1" in body_text)
        check("报告含示例失败值 -3", "-3" in body_text)
        check("报告含示例失败值 HOLD", "HOLD" in body_text)

        # ---- 切到「异常行」模式再跑 ----
        # 先关闭「试运行结果」抽屉（否则画布变窄，节点被抽屉盖住无法点击）
        page.locator("div:has-text('试运行结果') button:has-text('关闭')").first.click()
        page.wait_for_timeout(400)
        vnode = page.locator(".react-flow__node", has_text="数据校验").first
        vbox = vnode.bounding_box()
        assert vbox
        page.mouse.click(vbox["x"] + 60, vbox["y"] + 30)
        page.wait_for_selector("button:has-text('异常行')", timeout=5000)
        page.locator("button:has-text('异常行')").first.click()
        page.wait_for_timeout(400)
        page.keyboard.press("Control+s")
        page.wait_for_timeout(800)
        page.click("button:has-text('运行')")
        page.wait_for_timeout(300)
        page.click("button:has-text('试运行')")
        page.wait_for_selector("table", timeout=15000)
        page.wait_for_timeout(1200)
        body_text = page.locator("table").inner_text()
        check("异常行模式输出 2 行", body_text.count("B-2") >= 1 and body_text.count("C-3") >= 1, f"rows={body_text.count(chr(10))}")
        check("异常行含 _errors 列", "_errors" in body_text)
        check("异常行含自定义错误信息", "数量不能为负" in body_text)
        check("正常行 A-1 不在异常输出", "A-1" not in body_text)

        # ---- API：非法规则配置被 validator 拦截（422 友好信息，拦截点在 debug-run/发布） ----
        bad_dsl = {
            "nodes": [
                {"id": "c1", "type": "constant", "label": "c", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "v1", "type": "validate", "label": "校验", "config": {
                    "mode": "report",
                    "rules": [{"field": "", "type": "enum"}],
                }},
                {"id": "o1", "type": "output", "label": "o", "config": {}},
            ],
            "edges": [{"id": "e1", "source": "c1", "target": "v1"}, {"id": "e2", "source": "v1", "target": "o1"}],
        }
        bad_flow = api("/api/flows", "POST", {"name": "E1 非法规则", "dsl": bad_dsl}, token)
        r = api(f"/api/flows/{bad_flow['id']}/debug-run", "POST", {"params": {}}, token)
        check("非法规则配置返回 422", r.get("_http_error") == 422, str(r.get("_http_error")))
        check("422 错误信息可读（含字段名必填）", "字段名必填" in r.get("detail", ""), r.get("detail", "")[:80])

        # range 缺 min/max
        bad_dsl2 = json.loads(json.dumps(bad_dsl).replace('"field": ""', '"field": "a"').replace('"type": "enum"', '"type": "range"'))
        bad_flow2 = api("/api/flows", "POST", {"name": "E1 非法规则2", "dsl": bad_dsl2}, token)
        r2 = api(f"/api/flows/{bad_flow2['id']}/debug-run", "POST", {"params": {}}, token)
        check("range 缺 min/max 返回 422", r2.get("_http_error") == 422)
        check("422 提示需要 min/max", "min" in r2.get("detail", ""), r2.get("detail", "")[:80])

        # 正则非法（注意基础 DSL 的规则没有 params 键，直接整体替换 type 并注入 pattern）
        bad_dsl3 = json.loads(
            json.dumps(bad_dsl)
            .replace('"field": ""', '"field": "a"')
            .replace('"type": "enum"', '"type": "regex", "params": {"pattern": "([unclosed"}')
        )
        bad_flow3 = api("/api/flows", "POST", {"name": "E1 非法规则3", "dsl": bad_dsl3}, token)
        r3 = api(f"/api/flows/{bad_flow3['id']}/debug-run", "POST", {"params": {}}, token)
        check("非法正则返回 422", r3.get("_http_error") == 422)
        check("422 提示正则不合法", "正则不合法" in r3.get("detail", ""), r3.get("detail", "")[:80])

        # 清理非法流程
        api(f"/api/flows/{bad_flow['id']}", "DELETE", token=token)
        api(f"/api/flows/{bad_flow2['id']}", "DELETE", token=token)
        api(f"/api/flows/{bad_flow3['id']}", "DELETE", token=token)

        # ---- API：合法流程 debug-run 验证两模式输出 ----
        good_dsl = {
            "nodes": [
                {"id": "c1", "type": "constant", "label": "c", "config": {
                    "fields": ["sku", "qty", "status"],
                    "rows": [{"sku": "A-1", "qty": 10, "status": "PAID"}, {"sku": "B-2", "qty": -3, "status": "HOLD"}],
                }},
                {"id": "v1", "type": "validate", "label": "v", "config": {
                    "mode": "report",
                    "rules": [{"field": "qty", "type": "range", "params": {"min": 0}}, {"field": "status", "type": "enum", "params": {"values": ["PAID"]}}],
                }},
                {"id": "o1", "type": "output", "label": "o", "config": {}},
            ],
            "edges": [{"id": "e1", "source": "c1", "target": "v1"}, {"id": "e2", "source": "v1", "target": "o1"}],
        }
        r4 = api("/api/flows", "POST", {"name": "E1 API验证", "dsl": good_dsl}, token)
        fid = r4["id"]
        run = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
        recs = run["output"]["records"]
        check("API 试运行 report 模式成功", run.get("error") is None and len(recs) == 2, f"records={len(recs)}")
        qty_row = [r for r in recs if r["field"] == "qty"][0]
        check("report: qty 通过1/失败1/示例[-3]", qty_row["pass_count"] == 1 and qty_row["fail_count"] == 1 and qty_row["sample_fail_values"] == [-3])
        # rows 模式
        good_dsl["nodes"][1]["config"]["mode"] = "rows"
        r5 = api(f"/api/flows/{fid}", "PUT", {"name": "E1 API验证", "dsl": good_dsl}, token)
        assert r5.get("id"), r5
        run2 = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
        recs2 = run2["output"]["records"]
        check("API 试运行 rows 模式输出 1 异常行", len(recs2) == 1, f"records={len(recs2)}")
        check("rows: 每行含 _errors", all("_errors" in r for r in recs2))
        err_b2 = [r for r in recs2 if r["sku"] == "B-2"][0]["_errors"]
        check("rows: B-2 错误含 qty 与 status 两条", "qty" in err_b2 and "status" in err_b2, err_b2)

        # ---- 清理 + JS 错误 ----
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        api(f"/api/flows/{fid}", "DELETE", token=token)
        check("全程 0 JS error", len(console_errors) == 0, "; ".join(console_errors[:3]))
        browser.close()

    print(f"\n[result] {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("[failed] " + "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
