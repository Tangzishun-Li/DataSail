#!/usr/bin/env python3
"""验证 unlayered 基座类吞掉 utility 覆盖的问题（before 基线）。"""
import json, sys
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"

def main():
    out = {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.goto(BASE + "/#/login")
        pg.fill("form input.input", "admin")
        pg.fill("form input[type=password]", "admin123")
        pg.click("button[type=submit]")
        pg.wait_for_timeout(1200)
        pg.goto(BASE + "/#/schedules")
        pg.wait_for_timeout(800)
        # 表内小按钮 btn btn-ok px-2 py-1 text-[11px]（如有数据）
        btns = pg.eval_on_selector_all("table .btn", """els => els.slice(0,3).map(el => {
            const cs = getComputedStyle(el);
            return { cls: el.className, padding: cs.padding, fontSize: cs.fontSize, borderRadius: cs.borderRadius };
        })""")
        out["table_btns"] = btns
        # 空状态 border-dashed
        pg.goto(BASE + "/#/datasources")
        pg.wait_for_timeout(800)
        dashed = pg.eval_on_selector_all(".card.border-dashed", """els => els.map(el => {
            const cs = getComputedStyle(el);
            return { borderStyle: cs.borderStyle, borderRadius: cs.borderRadius, padding: cs.padding };
        })""")
        out["empty_cards"] = dashed
        # 表单里 input w-44（搜索框）
        pg.goto(BASE + "/#/flows")
        pg.wait_for_timeout(800)
        w = pg.eval_on_selector_all("input.input", """els => els.map(el => {
            const cs = getComputedStyle(el);
            return { cls: el.className, width: cs.width, padding: cs.padding };
        })""")
        out["inputs"] = w
        b.close()
    print(json.dumps(out, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
