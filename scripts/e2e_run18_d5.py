#!/usr/bin/env python3
"""Run 18 E2E 冒烟：UI-D5 节点库「最近使用」排序（localStorage 统计，组内上浮）

覆盖：
1) 首次进入：节点库保持声明顺序（开始/数据查询/.../输出），无「清空统计」入口；
2) 点击 数据查询 1 次：未达阈值（>=2）不上浮；
3) 再点击 1 次：组内上浮到「输入」组首位 + 出现「常用」徽标 + 「清空统计」入口出现；
4) 点击 数据转换 2 次：上浮到「处理」组首位（表连接之前）；
5) 点击「清空统计」：恢复声明顺序，入口消失，localStorage 键被删除；
6) 30 天自然衰减：注入 200 天前的 100 次点击 → 重载后不上浮（有效次数 < 阈值）；
7) 注入当天 100 次点击 → 重载后上浮；
8) 全程 0 JS 错误；结束清理（删除临时流程 + 统计键）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run18_d5.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

USAGE_KEY = "datasail:node_usage"

# main 侧节点库为分组布局（输入/处理/输出三组，组内按 NODE_META 声明顺序）
INITIAL_ORDER = [
    "start", "sql_source", "http_source", "csv_source", "excel_source", "constant",
    "join", "union", "transform", "script", "branch", "validate", "window", "note",
    "chart", "output",
]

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


def palette_types(page) -> list[str]:
    """按 DOM 顺序取节点库所有条目（组间顺序：输入/处理/输出）"""
    return page.eval_on_selector_all(
        '[data-testid="node-palette"] [data-node-type]',
        "els => els.map(e => e.getAttribute('data-node-type'))",
    )


def main():
    stamp = str(int(time.time()))
    name0 = f"D5冒烟-{stamp}"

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

        # ============ 1. 造一个临时流程并进入编辑器 ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        try:
            page.goto(BASE + f"/#/flows/{fid}")
            page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
            palette = page.locator('[data-testid="node-palette"]')

            # ============ 2. 首次进入：声明顺序 + 无清空入口 + 无徽标 ============
            order0 = palette_types(page)
            check("初始顺序 = NODE_META 声明顺序", order0 == INITIAL_ORDER, str(order0))
            check("初始无「清空统计」入口", palette.locator('[data-testid="clear-usage"]').count() == 0)
            check("初始无「常用」徽标", palette.get_by_text("常用").count() == 0)

            # ============ 3. 点击 数据查询 1 次：未达阈值不上浮 ============
            sql = palette.locator('[data-node-type="sql_source"]')
            sql.click()
            page.wait_for_timeout(300)
            check("点击 1 次不上浮", palette_types(page) == INITIAL_ORDER, str(palette_types(page)))
            check("点击 1 次无「常用」徽标", palette.get_by_text("常用").count() == 0)

            # ============ 4. 再点击 1 次：上浮到「输入」组首位 ============
            sql.click()
            page.wait_for_timeout(300)
            order1 = palette_types(page)
            expected1 = ["sql_source"] + [t for t in INITIAL_ORDER if t != "sql_source"]
            check("点击 2 次后 数据查询 上浮到组内首位", order1 == expected1, str(order1))
            check("上浮节点带「常用」徽标", palette.locator('[data-node-type="sql_source"]').get_by_text("常用").count() == 1)
            check("徽标数量 = 1", palette.get_by_text("常用").count() == 1)
            check("「清空统计」入口出现", palette.locator('[data-testid="clear-usage"]').count() == 1)

            # ============ 5. 点击 数据转换 2 次：上浮到「处理」组首位 ============
            tr = palette.locator('[data-node-type="transform"]')
            tr.click()
            tr.click()
            page.wait_for_timeout(300)
            order2 = palette_types(page)
            # 输入组: sql_source 首位；处理组: transform 升至 join 之前
            expected2 = ["sql_source", "start", "http_source", "csv_source", "excel_source", "constant",
                         "transform", "join", "union", "script", "branch", "validate", "window", "note",
                         "chart", "output"]
            check("数据转换 上浮到「处理」组首位", order2 == expected2, str(order2))
            check("徽标数量 = 2", palette.get_by_text("常用").count() == 2)

            # ============ 6. 清空统计：恢复声明顺序 ============
            palette.locator('[data-testid="clear-usage"]').click()
            page.wait_for_timeout(300)
            check("清空后恢复声明顺序", palette_types(page) == INITIAL_ORDER, str(palette_types(page)))
            check("清空后「清空统计」入口消失", palette.locator('[data-testid="clear-usage"]').count() == 0)
            check("清空后无「常用」徽标", palette.get_by_text("常用").count() == 0)
            raw_after_clear = page.evaluate(f"localStorage.getItem('{USAGE_KEY}')")
            check("localStorage 统计键已删除", raw_after_clear is None)

            # ============ 7. 30 天自然衰减：200 天前的 100 次点击不上浮 ============
            old_ts = int(time.time() * 1000) - 200 * 86400_000
            page.evaluate(
                f"localStorage.setItem('{USAGE_KEY}', JSON.stringify({{sql_source: {{c: 100, t: {old_ts}}}}}))"
            )
            page.reload()
            page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
            page.wait_for_timeout(400)
            order3 = palette_types(page)
            check("200 天前 100 次点击（衰减后 < 阈值）不上浮", order3 == INITIAL_ORDER, str(order3))
            check("衰减场景无「常用」徽标", palette.get_by_text("常用").count() == 0)
            check("衰减场景仍有「清空统计」入口", palette.locator('[data-testid="clear-usage"]').count() == 1)

            # ============ 8. 当天 100 次点击：上浮 ============
            now_ts = int(time.time() * 1000)
            page.evaluate(
                f"localStorage.setItem('{USAGE_KEY}', JSON.stringify({{sql_source: {{c: 100, t: {now_ts}}}}}))"
            )
            page.reload()
            page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
            page.wait_for_timeout(400)
            order4 = palette_types(page)
            check("当天 100 次点击上浮到首位", order4 == expected1, str(order4))
            check("高频场景带「常用」徽标", palette.locator('[data-node-type="sql_source"]').get_by_text("常用").count() == 1)
        finally:
            # ============ 清理 ============
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
                print(f"  INFO 已删除临时流程 id={fid}")
            except Exception as e:
                print(f"  WARN 清理失败: {e}")

        # ============ 9. JS 错误 ============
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
