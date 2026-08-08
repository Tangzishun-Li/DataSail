#!/usr/bin/env python3
"""UI 一致性审计截图：登录后遍历全部页面，收集截图 + JS 错误 + 关键 DOM 指标。"""
import json
import sys
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
OUT = sys.argv[2] if len(sys.argv) > 2 else "/tmp/ds_ui"

PAGES = [
    ("flows", "/#/flows"),
    ("apikeys", "/#/apikeys"),
    ("datasources", "/#/datasources"),
    ("schedules", "/#/schedules"),
    ("monitor", "/#/monitor"),
    ("users", "/#/users"),
    ("docs", "/#/docs"),
]

def main():
    js_errors = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("pageerror", lambda e: js_errors.append(f"pageerror: {e}"))
        pg.on("console", lambda m: js_errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        pg.goto(BASE + "/#/login")
        pg.fill("form input.input", "admin")
        pg.fill("form input[type=password]", "admin123")
        pg.click("button[type=submit]")
        pg.wait_for_timeout(1200)
        for name, path in PAGES:
            pg.goto(BASE + path)
            pg.wait_for_timeout(900)
            pg.screenshot(path=f"{OUT}/{name}.png")
            print(f"shot {name}")
        # 流程编辑器（建一个演示流程）
        pg.goto(BASE + "/#/flows")
        pg.wait_for_timeout(600)
        # 打开新建表单
        pg.click("text=新建流程")
        pg.wait_for_timeout(300)
        pg.fill("input[placeholder*='流程名称']", "UI审计演示")
        pg.click("text=创建并打开")
        pg.wait_for_timeout(1500)
        pg.screenshot(path=f"{OUT}/editor.png")
        print("shot editor")
        b.close()
    with open(f"{OUT}/js_errors.json", "w") as f:
        json.dump(js_errors, f, ensure_ascii=False, indent=1)
    print("JS errors:", len(js_errors))
    for e in js_errors[:10]:
        print(" ", e)

if __name__ == "__main__":
    main()
