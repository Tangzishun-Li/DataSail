#!/usr/bin/env python3
"""Run19-A DocsPage 全文搜索冒烟：≥2 字符过滤 → 命中高亮/未命中隐藏置灰 → 首个命中滚动+闪烁 → 空态 → 清空/Esc 恢复

覆盖（验收标准逐条）：
1) 文档页头部搜索框（aria-label=搜索文档）存在，索引元素（data-title）54 个（11 章节标题 + 39 卡片/小节 + 4 提示块；SECTIONS 中的 card-ds-readonly 为幻影 id，实际由 callout-readonly 呈现并已索引）；
2) 输入 1 字符不触发过滤（≥2 字符规则），全文保持可见；
3) 搜索「签名」→ 命中 card-webhook-signature（Webhook 投递签名卡片，ds-search-hit 高亮），
   未命中章节整体隐藏（sec-datasource 标题不可见），命中计数提示出现，首个命中滚动定位 + 闪烁（ds-search-flash）；
4) 搜索「cron」→ 经中英别名命中 card-ix-ribbon（功能区卡片，正文含「定时任务」）；
5) 无结果词 → 空态提示可见、全部索引元素隐藏；
6) 清空输入 → 空态消失、全文恢复、无 hidden/hit 残留类；
7) Esc 清空恢复（输入框置空 + 全文可见）；
8) 全程 0 JS error。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runA1_docs_search.py [base_url] [api_url]
前置: 后端(:8033, DATASAIL_DATABASE_URL 指向独立库) + 前端 vite dev(:5176, VITE_PROXY_TARGET 指向后端) 已启动。
"""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5176"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8033"  # 仅作约定保留，本脚本走 UI 登录

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.set_default_timeout(30000)
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录并进入文档页 ============
        page.goto(BASE + "/#/login", timeout=90000)
        page.wait_for_selector("input[type=password]", timeout=30000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=30000)
        page.goto(BASE + "/#/docs", timeout=60000)
        page.wait_for_selector("text=官方文档", timeout=30000)
        page.wait_for_timeout(400)
        check("文档页打开", page.locator("h1:has-text('官方文档')").is_visible())

        search = page.locator('input[aria-label="搜索文档"]')
        check("搜索框存在（aria-label=搜索文档）", search.count() == 1)
        check("搜索框 placeholder 含示例词", "webhook" in (search.get_attribute("placeholder") or ""))

        n_items = page.locator("[data-title]").count()
        check("索引元素齐全（data-title ≥ 50）", n_items >= 50, f"count={n_items}")
        check("初始无 hidden 残留", page.locator("[data-title].hidden").count() == 0)
        check("初始无高亮残留", page.locator(".ds-search-hit").count() == 0)

        # ============ 1. 单字符不触发过滤（≥2 规则） ============
        search.fill("签")
        page.wait_for_timeout(300)
        check("1 字符不触发过滤", page.locator("[data-title].hidden").count() == 0 and search.input_value() == "签")
        check("1 字符无命中提示", page.locator("text=处命中").count() == 0)
        search.fill("")

        # ============ 2. 搜索「签名」→ 命中 Webhook 投递签名卡片 ============
        search.fill("签名")
        try:
            page.wait_for_selector("#card-webhook-trigger.ds-search-flash", timeout=2500)
            check("首个命中自动滚动定位 + 闪烁（card-webhook-trigger）", True)
        except Exception:
            check("首个命中自动滚动定位 + 闪烁（card-webhook-trigger）", False)
        page.wait_for_timeout(500)
        sig_cls = page.locator("#card-webhook-signature").get_attribute("class") or ""
        check("「签名」命中 Webhook 投递签名卡片", "ds-search-hit" in sig_cls, sig_cls[:80])
        check("命中卡片可见", page.locator("#card-webhook-signature").is_visible())
        check("命中计数提示出现", page.locator("text=处命中").count() >= 1)
        check("未命中章节隐藏（sec-datasource）", not page.locator("#sec-datasource").is_visible())
        check("命中章节保留（sec-webhook 标题可见）", page.locator("#sec-webhook").is_visible())

        # ============ 3. 搜索「cron」→ 别名命中定时任务卡片 ============
        search.fill("cron")
        page.wait_for_timeout(500)
        ix_cls = page.locator("#card-ix-ribbon").get_attribute("class") or ""
        check("「cron」命中定时任务卡片（card-ix-ribbon）", "ds-search-hit" in ix_cls, ix_cls[:80])
        check("cron 命中计数=1", page.locator("text=共 1 处命中").count() == 1)

        # ============ 4. 无结果词 → 空态 ============
        search.fill("zzz不存在的词")
        page.wait_for_timeout(400)
        check("无结果显示空态", page.locator("text=未找到与").is_visible())
        check("无结果时索引元素全部隐藏", page.locator("[data-title]:visible").count() == 0)

        # ============ 5. 清空输入 → 全文恢复 ============
        search.fill("")
        page.wait_for_timeout(400)
        check("清空后空态消失", page.locator("text=未找到与").count() == 0)
        check("清空后卡片恢复可见", page.locator("#card-ds-types").is_visible() and page.locator("#card-faq-manage").is_visible())
        check("清空后无 hidden 残留", page.locator("[data-title].hidden").count() == 0)
        check("清空后无高亮/闪烁残留", page.locator(".ds-search-hit, .ds-search-flash").count() == 0)

        # ============ 6. Esc 清空恢复 ============
        search.fill("签名")
        page.wait_for_timeout(300)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        check("Esc 清空输入框", search.input_value() == "")
        check("Esc 后全文恢复可见", page.locator("#card-webhook-signature").is_visible() and page.locator("#card-ds-types").is_visible())
        check("Esc 后无 hidden 残留", page.locator("[data-title].hidden").count() == 0)

        # ============ 7. 0 JS error ============
        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:300])
        browser.close()

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
