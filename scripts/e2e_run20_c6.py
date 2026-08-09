#!/usr/bin/env python3
"""Run 20 E2E 冒烟：C6 transform 表达式增强（字段选择器 + 函数提示 + {{ 候选下拉）

覆盖：
1) 无上游 schema 时：字段条显示「未取得上游字段」兜底提示，函数条 14 个内置函数；
2) 试运行一次后：字段芯片出现上游字段（city/sales），提示消失；
3) 函数芯片点击：在光标处插入 upper()，光标落入括号内；
4) 输入 {{ 弹出字段候选下拉，↑↓ 高亮 + 回车插入 {{city}}，esc 关闭且不残留；
5) 字段芯片点击：直接插入 {{sales}} 到光标处；
6) 表达式可应用：JSON 合法自动应用 → 自动保存 → 试运行输出 upper({{city}})=SHANGHAI、
   {{sales}} * 10 = 12000（{{字段}} 与引擎语法一致，后端渲染为裸字段名求值）；
7) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_c6.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5192"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8031"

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


def flow_dsl() -> dict:
    """常量(city/sales) → transform compute → output。初始 expr 用裸字段名（无 {{}}）。"""
    return {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "常量数据",
                "config": {
                    "fields": ["city", "sales"],
                    "rows": [{"city": "beijing", "sales": 1200}, {"city": "shanghai", "sales": 1800}],
                },
            },
            {
                "id": "n2", "type": "transform", "label": "数据转换",
                "config": {"operation": "compute", "expressions": [{"as": "city_upper", "expr": "city"}]},
            },
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def main():
    stamp = str(int(time.time()))
    flow_name = f"C6冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1600, "height": 950})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        bad_responses: list[str] = []
        page.on("response", lambda r: bad_responses.append(f"{r.status} {r.url}") if r.status >= 400 else None)

        ta = 'textarea[data-expr-area="计算表达式"]'

        def expr_value() -> str:
            return page.evaluate(f"document.querySelector('{ta}')?.value ?? ''")

        def caret_inside_expr_string():
            """把光标放到 expr 的 "" 中间（JSON 重排后定位不可靠，用程序性光标）"""
            page.evaluate(
                f"""() => {{
                  const el = document.querySelector('{ta}');
                  const v = el.value;
                  const i = v.indexOf('"expr": ""');
                  if (i < 0) throw new Error('expr 空串未找到: ' + v);
                  el.focus();
                  el.setSelectionRange(i + '"expr": "'.length, i + '"expr": "'.length);
                }}"""
            )

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        # ============ 1. 造一个临时流程（先清掉上次中断残留的 C6冒烟 流程） ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        for old in api("/api/flows", "GET", token=token):
            if old.get("name", "").startswith("C6冒烟"):
                api(f"/api/flows/{old['id']}", "DELETE", token=token)
        f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": flow_dsl()}, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        # ============ 2. 打开画布：先看「未取得上游字段」降级态 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.locator(".react-flow__node", has_text="数据转换").click()
        page.wait_for_selector(ta, timeout=5000)
        fn_chips = page.locator(".expr-chip-fn")
        check("函数条渲染 14 个内置函数", fn_chips.count() == 14, f"count={fn_chips.count()}")
        check("无上游 schema 时无字段芯片", page.locator(".expr-chip-field").count() == 0)
        check("显示「未取得上游字段」提示", page.locator("text=未取得上游字段").count() >= 1)
        fn_names = fn_chips.all_inner_texts()
        check("函数清单与引擎一致（upper/lower/strip/now 在列）",
              all(n in fn_names for n in ["upper", "lower", "strip", "now", "round", "len"]), str(fn_names))

        # ============ 3. 第一次试运行（裸字段名 expr）→ 缓存节点 schema ============
        run_btn = page.locator('button[title="试运行（Ctrl/⌘+Enter）"]')
        run_btn.click()
        page.wait_for_selector("text=最终输出", timeout=15000)
        page.wait_for_selector("text=city_upper", timeout=10000)
        check("试运行#1 成功（输出含 city_upper）", True)

        # ============ 4. 试运行后：字段芯片出现上游字段 ============
        page.locator(".react-flow__node", has_text="数据转换").click()
        page.wait_for_selector(ta, timeout=5000)
        field_names = page.locator(".expr-chip-field").all_inner_texts()
        check("字段芯片出现上游字段 city/sales", "city" in field_names and "sales" in field_names, str(field_names))
        check("「未取得上游字段」提示消失", page.locator("text=未取得上游字段").count() == 0)

        # ============ 5. 函数芯片点击 → 插入 upper()，光标入括号 ============
        page.evaluate(f"() => {{ const el = document.querySelector('{ta}'); el.focus(); el.select(); }}")
        page.keyboard.type('[{"as": "city_upper", "expr": ""}]', delay=5)
        caret_inside_expr_string()
        page.locator(".expr-chip-fn", has_text="upper").click()
        page.wait_for_timeout(150)
        check("函数芯片插入 upper()", 'upper()' in expr_value(), expr_value().replace("\n", " ")[:80])

        # ============ 6. 输入 {{ 弹出候选下拉：键盘选择 + 回车插入 ============
        page.keyboard.type("{{", delay=10)
        popup = page.locator(".expr-popup")
        page.wait_for_selector(".expr-popup", timeout=5000)
        popup_names = popup.locator("button").all_inner_texts()
        check("{{ 弹出字段候选（city/sales）", "city" in popup_names and "sales" in popup_names, str(popup_names))
        page.keyboard.press("ArrowDown")  # 高亮移到 sales
        page.keyboard.press("ArrowUp")    # 回到 city（演示上下键且选中 city）
        page.keyboard.press("Enter")
        page.wait_for_timeout(150)
        check("回车插入 {{city}}（光标处）", "upper({{city}})" in expr_value(), expr_value().replace("\n", " ")[:80])
        check("选择后下拉关闭", popup.count() == 0)

        # ============ 7. esc 关闭下拉，且不残留输入 ============
        page.keyboard.type("{{", delay=10)
        page.wait_for_selector(".expr-popup", timeout=5000)
        page.keyboard.press("Escape")
        page.wait_for_timeout(100)
        check("esc 关闭下拉", popup.count() == 0)
        page.keyboard.press("Backspace")
        page.keyboard.press("Backspace")
        page.wait_for_timeout(100)
        check("esc 后清除残留 {{，表达式未被破坏", "upper({{city}})" in expr_value(), expr_value().replace("\n", " ")[:80])

        # ============ 8. 字段芯片点击 → 直接插入 {{sales}}（光标位于数组闭合 ] 之前，补 "} 即可成合法 JSON） ============
        # 光标移到文档末尾、数组闭合 ] 之前（Meta+↓ 到末尾再 ←）
        page.evaluate(
            f"""() => {{
              const el = document.querySelector('{ta}');
              el.focus();
              el.setSelectionRange(el.value.length, el.value.length);
            }}"""
        )
        page.keyboard.press("ArrowLeft")
        page.keyboard.insert_text(',{"as": "sales2", "expr": "')
        page.locator(".expr-chip-field", has_text="sales").click()
        page.wait_for_timeout(150)
        check("字段芯片插入 {{sales}}", '{{sales}}' in expr_value(), expr_value().replace("\n", " ")[:90])
        # 注意：闭合 ] 原本就在文本里（光标在其前），这里只需补 "} —— 补 "}] 会产生重复 ] 的非法 JSON
        page.keyboard.insert_text(' * 10"}')
        page.wait_for_timeout(300)
        json_ok = page.evaluate(
            f"() => {{ try {{ JSON.parse(document.querySelector('{ta}').value); return true }} catch {{ return false }} }}"
        )
        check("JSON 合法自动应用（表达式可应用）", json_ok and '{{sales}}' in expr_value(), expr_value().replace("\n", " ")[:90])

        # ============ 9. 试运行#2（自动保存）→ {{字段}} 语法被引擎接受 ============
        run_btn.click()
        page.wait_for_selector("text=最终输出", timeout=15000)
        # Playwright text 选择器大小写不敏感，这里用精确单元格文本断言（区分 SHANGHAI 与 shanghai）
        page.wait_for_function(
            "() => Array.from(document.querySelectorAll('td')).some(td => td.textContent?.trim() === 'SHANGHAI')",
            timeout=15000,
        )
        check("试运行#2 成功：{{字段}} 语法被引擎接受（upper({{city}})=SHANGHAI）", True)
        has_sales2_cell = page.evaluate(
            "() => Array.from(document.querySelectorAll('td')).some(td => td.textContent?.trim() === '12,000')"
        )
        check("输出含新列 sales2（{{sales}} * 10 = 12,000）", has_sales2_cell)
        check("输出含 city_upper 列", page.locator("text=city_upper").count() >= 1)

        # ============ 10. 配置已自动保存到节点 → 校验落库 DSL ============
        saved = api(f"/api/flows/{fid}/dsl", "GET", token=token)
        n2 = next(n for n in saved["nodes"] if n["id"] == "n2")
        exprs = n2["config"]["expressions"]
        check("保存的配置含 upper({{city}}) 与 {{sales}} * 10",
              any(e["as"] == "city_upper" and e["expr"] == "upper({{city}})" for e in exprs)
              and any(e["as"] == "sales2" and e["expr"] == "{{sales}} * 10" for e in exprs),
              json.dumps(exprs, ensure_ascii=False)[:120])

        # ============ 11. 全程 0 JS 错误 ============
        check("全程 0 console error", len(js_errors) == 0, str(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, str(page_errors[:3]))
        check("无 4xx/5xx 响应（背景请求）", len(bad_responses) == 0, str(bad_responses[:3]))

        # ============ 12. 清理 ============
        api(f"/api/flows/{fid}", "DELETE", token=token)
        check("删除临时流程", True, f"id={fid}")

        browser.close()

    print()
    print(f"===== C6 E2E 结果: {len(passed)} passed, {len(failed)} failed =====")
    if failed:
        print("失败项:", " | ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
