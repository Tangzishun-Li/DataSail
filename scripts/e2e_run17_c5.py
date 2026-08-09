#!/usr/bin/env python3
"""Run 17 E2E 冒烟：C5 JSON 模式语法高亮 + 行号（CodeMirror 6）

覆盖：
1) JSON 模式渲染 CM6 编辑器（.cm-content + 行号 gutter + 折叠 gutter + lint gutter）；
2) 语法高亮真实生效：键名浅蓝 / 字符串绿 / 数字琥珀 / null 紫（getComputedStyle 校验）；
3) 大 DSL（520 行）完整填入：scrollHeight 验证 doc 行数、行号渲染到 520；
4) 实时校验保留：追加非法片段 → 顶部红色错误条 + lint 标记；Ctrl+Z 撤销 → 消失；
5) 「格式化」把压缩 JSON 展开为多行（scrollHeight 暴涨）；
6) 「应用并回到画布」返回可视化且节点数与 DSL 一致；
7) 全程 0 JS 错误；结束清理（删除临时流程）。

CM6 要点：
- 虚拟滚动：.cm-content DOM 只渲染可视行，读全文用 scrollHeight 或滚动定位；
- 程序性 scrollTop 会被「selection 强制滚回」覆盖，滚动必须用光标键（Meta+↑/↓）驱动；
- 行号 gutter 首个元素是隐藏的宽度测量元素（'99'/'999'），真实行号从第 2 个开始。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_c5.py [base_url] [api_url]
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
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def big_dsl(n: int) -> dict:
    """20 个转换节点 + 开始/输出：含字符串/数字/布尔/null，pretty 后约 520 行。"""
    nodes = [{"id": "n_start", "type": "start", "label": "开始", "config": {"params": [{"name": "p1", "type": "string", "required": True}]}}]
    for i in range(n):
        nodes.append({
            "id": f"n{i}",
            "type": "transform",
            "label": f"转换节点{i}",
            "config": {"fields": [{"field": "name"}, {"field": "amount", "type": "number"}], "enabled": True, "ratio": 1.5 + i, "note": None},
        })
    nodes.append({"id": "n_out", "type": "output", "label": "输出", "config": {"fields": [{"field": "name"}, {"field": "amount"}]}})
    edges = [{"id": f"e{i}", "source": "n_start" if i == 0 else f"n{i - 1}", "target": f"n{i}"} for i in range(n)]
    edges.append({"id": "e_out", "source": f"n{n - 1}", "target": "n_out"})
    return {"nodes": nodes, "edges": edges}


def main():
    stamp = str(int(time.time()))
    flow_name = f"C5冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        def cm_fill(text: str):
            page.locator(".cm-content").click()
            page.keyboard.press("Meta+a")
            page.keyboard.type(text, delay=1)

        def scroll_h() -> int:
            return page.evaluate("() => document.querySelector('.cm-scroller')?.scrollHeight ?? 0")

        def goto_doc_start():
            # CM6 会把视口强制滚回 selection，滚动必须移动光标
            page.locator(".cm-content").click()
            page.keyboard.press("Meta+ArrowUp")

        def goto_doc_end():
            page.locator(".cm-content").click()
            page.keyboard.press("Meta+ArrowDown")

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
            "name": flow_name, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        # ============ 2. 进入 JSON 模式：CM6 编辑器 + gutter ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.click("button:has-text('视图')")
        page.wait_for_timeout(300)
        page.click("button:has-text('JSON')")
        page.wait_for_selector(".cm-content", timeout=10000)
        check("JSON 模式渲染 CodeMirror 编辑器", page.locator(".cm-content").count() == 1)
        check("存在行号 gutter", page.locator(".cm-lineNumbers").count() >= 1)
        check("存在代码折叠 gutter", page.locator(".cm-foldGutter").count() >= 1)
        check("存在 lint 诊断 gutter", page.locator(".cm-gutter-lint").count() >= 1)
        # 行号实际渲染（初始 DSL 3 行：隐藏测量元素 + 1..3）
        ln = page.locator(".cm-lineNumbers .cm-gutterElement").all_inner_texts()
        check("行号渲染 1..3", "1" in ln and "3" in ln, str(ln))

        # ============ 3. 填入大 DSL（520 行）：scrollHeight + 行号到底 ============
        dsl = big_dsl(20)
        pretty = json.dumps(dsl, ensure_ascii=False, indent=2)
        cm_fill(pretty)
        page.wait_for_function("document.querySelector('.cm-scroller')?.scrollHeight > 9000", timeout=15000)
        check("大 DSL 完整填入（520 行）", scroll_h() > 9000, f"scrollHeight={scroll_h()}")

        goto_doc_end()
        page.wait_for_function(
            "(() => { const g = document.querySelectorAll('.cm-lineNumbers .cm-gutterElement'); return g.length > 1 && g[g.length-1].textContent === '520'; })()",
            timeout=5000,
        )
        check("行号渲染到 520（光标滚到底）", True)
        goto_doc_start()
        page.wait_for_function(
            "(() => { const g = document.querySelectorAll('.cm-lineNumbers .cm-gutterElement'); return g.length > 1 && g[1].textContent === '1'; })()",
            timeout=5000,
        )
        check("行号从 1 开始（光标滚到顶）", True)

        # 语法高亮颜色（顶部可视区内 token）
        colors = page.evaluate("""() => {
          const spans = [...document.querySelectorAll('.cm-content span')];
          const colorOf = (t) => {
            const s = spans.find(x => x.textContent === t);
            return s ? getComputedStyle(s).color : null;
          };
          return {
            key: colorOf('"label"'),
            str: colorOf('"转换节点1"'),
            num: colorOf('2.5'),
            nul: colorOf('null'),
          };
        }""")
        check("键名高亮浅蓝", colors["key"] == "rgb(125, 211, 252)", str(colors["key"]))
        check("字符串高亮绿色", colors["str"] == "rgb(134, 239, 172)", str(colors["str"]))
        check("数字高亮琥珀", colors["num"] == "rgb(251, 191, 36)", str(colors["num"]))
        check("null 高亮紫色", colors["nul"] == "rgb(196, 181, 253)", str(colors["nul"]))

        # ============ 4. 实时校验保留：非法 → 错误条 + lint 标记；撤销 → 恢复 ============
        goto_doc_end()
        page.keyboard.type("{bad", delay=10)
        page.wait_for_selector("text=JSON 格式错误", timeout=5000)
        check("输入非法 JSON 出现错误条", True)
        page.wait_for_selector(".cm-gutter-lint .cm-lint-marker-error", timeout=5000)
        check("lint gutter 出现错误标记", True)

        page.keyboard.press("Meta+z")
        page.wait_for_function("!document.body.innerText.includes('JSON 格式错误')", timeout=5000)
        check("Ctrl+Z 撤销后错误条消失", True)
        page.wait_for_function("document.querySelector('.cm-scroller')?.scrollHeight > 9000", timeout=5000)
        check("撤销后文档行数恢复", True, f"scrollHeight={scroll_h()}")

        # ============ 5. 格式化：压缩 JSON → 多行 ============
        compact = json.dumps(dsl, ensure_ascii=False, separators=(",", ":"))
        cm_fill(compact)
        # 内容不足一屏时 scrollHeight 被钳制为 clientHeight，单行判断用 .cm-line 数量
        page.wait_for_function("document.querySelectorAll('.cm-line').length <= 2", timeout=15000)
        check("压缩 JSON 填入后为单行", True)
        page.click("button:has-text('格式化')")
        page.wait_for_function("document.querySelector('.cm-scroller')?.scrollHeight > 9000", timeout=10000)
        check("格式化把压缩 JSON 展开为多行", scroll_h() > 9000, f"scrollHeight={scroll_h()}")

        # ============ 6. 应用并回到画布 ============
        page.click("button:has-text('应用并回到画布')")
        page.wait_for_selector(".react-flow", timeout=10000)
        node_n = page.locator(".react-flow__node").count()
        check("应用后回到画布（编辑器卸载）", page.locator(".cm-content").count() == 0)
        check("画布节点数 = 22（DSL 节点数）", node_n == 22, f"nodes={node_n}")

        # ============ 7. 清理 + JS 错误检查 ============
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
