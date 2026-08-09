#!/usr/bin/env python3
"""A6 冒烟：发布横幅展示完整 URL + 一键复制（去掉 replace 拆段）。

1) 创建简单流程并发布；
2) 检查横幅 code 块 = 完整 URL（http://host/api/open/{fid}/v1，无空格拆段）；
3) 文案为「开放接口调用地址」；点击「复制」→ 剪贴板 = 完整 URL + flash 成功；
4) 全程 0 JS 错误；结束清理。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run_a6.py [base_url] [api_url] [shot_dir]
"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5182"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"
SHOT = sys.argv[3] if len(sys.argv) > 3 else "/tmp/a6_shots"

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


DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 200}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 320, "y": 200}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def main():
    os.makedirs(SHOT, exist_ok=True)
    stamp = str(int(time.time()))
    name = f"A6冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": DSL}, token)
        fid = f.get("id")
        check("创建流程", bool(fid), f"id={fid}")

        # ============ 1. 打开编辑器并发布 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(600)
        page.click("button[title^='发布']")
        page.wait_for_selector("text=开放接口调用地址", timeout=10000)
        check("横幅文案为「开放接口调用地址」", True)

        expected = f"{BASE}/api/open/{fid}/v1"
        code_text = page.locator("code", has_text="/api/open/").first.inner_text()
        print(f"  code block: {code_text!r}")
        check("code 块为完整 URL（无空格拆段）", code_text.strip() == expected, code_text.strip())
        check("URL 不含拆段空格", " /api/open" not in code_text and "http" in code_text)

        # 版本徽标
        badge = page.locator(".badge-green", has_text="已发布").first.inner_text()
        check("横幅含已发布版本徽标", "已发布" in badge and "v1" in badge, badge)

        # ============ 2. 一键复制 ============
        page.locator("button", has_text="复制").first.click()
        page.wait_for_timeout(500)
        clip = page.evaluate("navigator.clipboard.readText()")
        check("剪贴板 = 完整调用地址", clip == expected, clip)
        flash_ok = page.evaluate(
            """() => [...document.querySelectorAll('*')].some(el => el.children.length === 0 && el.textContent.includes('已复制') && el.textContent.includes('调用地址'))"""
        )
        check("flash 成功提示「已复制调用地址」", flash_ok)

        page.screenshot(path=f"{SHOT}/a6_banner.png")
        check("截图已保存", os.path.exists(f"{SHOT}/a6_banner.png"))

        # ============ 3. 无头冒烟：0 JS error ============
        check("0 JS console error", len(js_errors) == 0, str(js_errors[:3]))
        check("0 page error", len(page_errors) == 0, str(page_errors[:3]))

        # 清理
        api(f"/api/flows/{fid}", "DELETE", token=token)
        print("  已删除临时流程", fid)
        browser.close()

    print(f"\n== 结果: {len(passed)} passed, {len(failed)} failed ==")
    for n in failed:
        print("  FAILED:", n)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
