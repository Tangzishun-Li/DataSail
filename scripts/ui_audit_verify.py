#!/usr/bin/env python3
"""A2 UI 统一后验证：computed-style + DOM 断言（对 t_bcedefba 的 dev server）。"""
import json, sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5175"
results = []

def check(name, ok, extra=""):
    results.append((name, ok, extra))
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))

def main():
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        js_errors = []
        pg.on("pageerror", lambda e: js_errors.append(f"pageerror: {e}"))
        pg.on("console", lambda m: js_errors.append(f"console.error: {m.text}") if m.type == "error" else None)
        pg.goto(BASE + "/#/login")
        pg.fill("form input.input", "admin")
        pg.fill("form input[type=password]", "admin123")
        pg.click("button[type=submit]")
        pg.wait_for_timeout(1200)

        # ---- Flows 页 ----
        pg.goto(BASE + "/#/flows")
        pg.wait_for_timeout(900)
        check("flows: 页头使用 page-head", pg.locator(".page-head").count() >= 1)
        w = pg.eval_on_selector("input.input.w-44", "el => getComputedStyle(el).width")
        check("flows: 搜索框 w-44 生效(176px)", w == "176px", w)
        # 搜索不存在的关键词 → 空状态
        pg.fill("input.input.w-44", "zzz_不存在")
        pg.wait_for_timeout(300)
        empty_style = pg.eval_on_selector(".card.empty", "el => getComputedStyle(el).borderStyle")
        check("flows: 空状态虚线边框", empty_style == "dashed", empty_style)
        pg.fill("input.input.w-44", "")
        pg.wait_for_timeout(300)
        card = pg.locator("div[role=link]").first
        if card.count():
            check("flows: 流程卡片有 aria-label", card.get_attribute("aria-label") is not None)

        # ---- ApiKeys 页 ----
        pg.goto(BASE + "/#/apikeys")
        pg.wait_for_timeout(800)
        check("apikeys: page-head 存在", pg.locator(".page-head").count() >= 1)

        # ---- DataSources 页（有数据卡片）----
        pg.goto(BASE + "/#/datasources")
        pg.wait_for_timeout(800)
        check("datasources: 数据卡片渲染", pg.locator(".card .text-\\[15px\\]").count() >= 1)

        # ---- Schedules 页（有数据行）----
        pg.goto(BASE + "/#/schedules")
        pg.wait_for_timeout(900)
        check("schedules: page-head 存在", pg.locator(".page-head").count() >= 1)
        btns = pg.eval_on_selector_all("table .btn", """els => els.slice(0,2).map(el => {
            const cs = getComputedStyle(el);
            return { fs: cs.fontSize, p: cs.padding };
        })""")
        if btns:
            check("schedules: 表内小按钮 11px 生效", all(x["fs"] == "11px" for x in btns), str(btns))
        else:
            print("  SKIP schedules 表内按钮（无数据行）")

        # ---- Users 页：Toggle 替换原生 checkbox ----
        pg.goto(BASE + "/#/users")
        pg.wait_for_timeout(800)
        check("users: 无原生 checkbox", pg.locator("input[type=checkbox]").count() == 0)
        check("users: 使用 Toggle(role=switch)", pg.locator("button[role=switch]").count() >= 1)

        # ---- 弹窗页脚按钮统一 ----
        pg.goto(BASE + "/#/flows")
        pg.wait_for_timeout(800)
        # 打开删除确认弹窗需要数据行；改用「重命名」：先有流程数据。这里用 ApiKeys 删除确认更稳
        pg.goto(BASE + "/#/apikeys")
        pg.wait_for_timeout(800)
        if pg.locator("table tbody tr").count() > 1:
            pg.locator("table tbody tr").first.locator("button:has-text('删除')").click()
            pg.wait_for_timeout(500)
            foot_btns = pg.eval_on_selector_all(".ds-modal-in .flex.justify-end button", """els => els.map(el => {
                const cs = getComputedStyle(el);
                return { text: el.textContent.trim(), r: cs.borderRadius, fs: cs.fontSize };
            })""")
            check("弹窗页脚按钮统一 btn-dialog(6px)", len(foot_btns) == 2 and all(x["r"] == "6px" for x in foot_btns), str(foot_btns))
            modal = pg.locator(".ds-modal-in")
            check("Modal 有 role=dialog + aria-label", modal.get_attribute("role") == "dialog" and modal.get_attribute("aria-label"), str(modal.get_attribute("aria-label")))
            pg.keyboard.press("Escape")
            pg.wait_for_timeout(300)
        else:
            print("  SKIP 弹窗页脚检查（无数据行）")

        # ---- Menu 按钮 aria ----
        pg.goto(BASE + "/#/flows")
        pg.wait_for_timeout(800)
        menu = pg.locator("button[aria-label='更多操作']")
        if menu.count():
            check("Menu 触发器有 aria-label/haspopup", menu.get_attribute("aria-haspopup") == "menu" and menu.get_attribute("aria-expanded") is not None)

        # ---- 快捷键弹窗用共享 Modal（编辑器）----
        pg.goto(BASE + "/#/flows")
        pg.wait_for_timeout(600)
        if pg.locator("div[role=link]").count():
            pg.locator("div[role=link]").first.click()
            pg.wait_for_timeout(1200)
            pg.keyboard.press("Control+/")
            pg.wait_for_timeout(600)
            check("编辑器快捷键弹窗为共享 Modal", pg.locator(".ds-modal-in:has-text('快捷键')").count() >= 1)
            pg.keyboard.press("Escape")
        else:
            print("  SKIP 编辑器弹窗检查（无流程）")

        b.close()
    print(f"\nJS errors: {len(js_errors)}")
    for e in js_errors[:8]:
        print("  ", e[:200])
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
