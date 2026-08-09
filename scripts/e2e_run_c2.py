#!/usr/bin/env python3
"""C2 冒烟：分支连线「是/否」标签画布可见性。

1) 创建含 branch 节点的流程（是/否 出边各一）；
2) 打开编辑器截图 + 检查 .react-flow__edge-text 的文本/颜色；
3) 通过属性面板切换条件后复查；
4) 全程 0 JS 错误；结束清理。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run_c2.py [base_url] [api_url] [shot_dir]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5182"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"
SHOT = sys.argv[3] if len(sys.argv) > 3 else "/tmp/c2_shots"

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


BRANCH_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 200}},
        {"id": "n2", "type": "branch", "label": "条件分支", "config": {"condition": "stock < 20"}, "position": {"x": 320, "y": 200}},
        {"id": "n3", "type": "output", "label": "补货", "config": {"fields": []}, "position": {"x": 640, "y": 80}},
        {"id": "n4", "type": "output", "label": "正常", "config": {"fields": []}, "position": {"x": 640, "y": 320}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3", "condition": True},
        {"id": "e3", "source": "n2", "target": "n4", "condition": False},
    ],
}


def main():
    import os
    os.makedirs(SHOT, exist_ok=True)
    stamp = str(int(time.time()))
    name = f"C2冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
        f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": BRANCH_DSL}, token)
        fid = f.get("id")
        check("创建分支流程", bool(fid), f"id={fid}")

        # ============ 1. 打开编辑器：画布上应看到 是/否 标签 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(800)

        labels = page.locator(".react-flow__edge-text").evaluate_all(
            "els => els.map(t => t.textContent)"
        )
        check("画布出现 2 个 edge label", len(labels) == 2, str(labels))
        check("label 文本为 是/否", sorted(labels) == ["否", "是"], str(sorted(labels)))

        # 每个 label 的颜色（fill）
        fills = page.evaluate("""
            Array.from(document.querySelectorAll('.react-flow__edge-text')).map(t => {
                const s = getComputedStyle(t);
                return { text: t.textContent, fill: s.fill, color: s.color, fontSize: s.fontSize };
            })
        """)
        print("  labels:", json.dumps(fills, ensure_ascii=False))

        # 边本身的颜色
        paths = page.evaluate("""
            Array.from(document.querySelectorAll('.react-flow__edge-path')).map(p => {
                const s = getComputedStyle(p);
                return { stroke: s.stroke, width: s.strokeWidth };
            })
        """)
        print("  edge strokes:", json.dumps(paths))

        page.screenshot(path=f"{SHOT}/c2_before.png")
        check("截图已保存", os.path.exists(f"{SHOT}/c2_before.png"))

        # ============ 2. 属性面板切条件（是 → 无条件），画布标签应消失 ============
        page.locator(".react-flow__edge").nth(1).click()
        page.wait_for_selector("text=连线属性", timeout=5000)
        page.locator("button:has-text('无条件')").first.click()
        page.wait_for_timeout(400)
        labels2 = page.locator(".react-flow__edge-text").evaluate_all("els => els.map(t => t.textContent)")
        check("切为无条件后 label 消失(剩1)", len(labels2) == 1, str(labels2))

        # 再切回「是」，标签应恢复
        page.locator("button:has-text('是')").first.click()
        page.wait_for_timeout(400)
        labels3 = page.locator(".react-flow__edge-text").evaluate_all("els => els.map(t => t.textContent)")
        check("切回「是」后 label 恢复(2个)", sorted(labels3) == ["否", "是"], str(sorted(labels3)))
        page.screenshot(path=f"{SHOT}/c2_after.png")

        # ============ 3. label 样式：是=绿 / 否=红 ============
        styles = page.evaluate("""
            Array.from(document.querySelectorAll('.react-flow__edge-textwrapper')).map(w => {
                const t = w.querySelector('.react-flow__edge-text');
                const bg = w.querySelector('.react-flow__edge-textbg');
                return {
                    text: t ? t.textContent : null,
                    fill: t ? getComputedStyle(t).fill : null,
                    bgFill: bg ? getComputedStyle(bg).fill : null,
                    fontSize: t ? getComputedStyle(t).fontSize : null,
                };
            })
        """)
        print("  label styles:", json.dumps(styles, ensure_ascii=False))
        yes_lbl = next((s for s in styles if s["text"] == "是"), None)
        no_lbl = next((s for s in styles if s["text"] == "否"), None)
        check("「是」标签为绿色", yes_lbl is not None and yes_lbl["bgFill"] == "rgb(16, 185, 129)", str(yes_lbl))
        check("「否」标签为红色", no_lbl is not None and no_lbl["bgFill"] == "rgb(239, 68, 68)", str(no_lbl))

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
