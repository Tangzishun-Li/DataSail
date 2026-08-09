#!/usr/bin/env python3
"""Run 17 E2E 冒烟：C3 画布空白右键菜单（粘贴 / 自动整理 / 适应画布 / 缩放预设）

覆盖：
1) 右键画布空白 → 弹出画布菜单（粘贴/自动整理/适应画布/缩放 50%/100%）；
2) 无剪贴板时「粘贴」置灰；选中节点 Ctrl+C 后再开菜单 → 粘贴可用，点击后节点 +1；
3) 自动整理 → 触发布局并出现提示「已按拓扑自动整理布局」；
4) 适应画布 → viewport transform 变化（fitView）；
5) 缩放预设 50% → scale≈0.5；100% → scale≈1；
6) 右键节点 → 节点菜单（复制节点等）仍然正常；
7) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_c3.py [base_url] [api_url]
"""
import json
import re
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


def viewport_scale(page) -> float:
    """读 .react-flow__viewport 的 transform scale"""
    return page.evaluate(
        """() => {
      const el = document.querySelector('.react-flow__viewport')
      if (!el) return 0
      const m = /scale\\(([\\d.]+)\\)/.exec(el.style.transform || '')
      return m ? parseFloat(m[1]) : 0
    }"""
    )


def viewport_transform(page) -> str:
    """读 .react-flow__viewport 的完整 transform（translate + scale）"""
    return page.evaluate(
        "() => (document.querySelector('.react-flow__viewport') || {}).style?.transform || ''"
    )


def find_blank_point(page) -> tuple[float, float]:
    """在画布内找一个空白点（elementFromPoint 落在 pane 上而非节点/浮层）。

    节点经自动整理/粘贴后位置会变，不能复用固定坐标；按候选点逐个探测。
    """
    pane = page.locator(".react-flow__pane")
    pb = pane.bounding_box()
    assert pb is not None and pb["width"] > 300, f"pane bbox 异常: {pb}"
    w, h = pb["width"], pb["height"]
    cands = [(w - 60, 60), (60, 60), (w / 2, 60), (w - 60, h / 2), (60, h / 2), (w / 2, h / 2)]
    for cx, cy in cands:
        x, y = pb["x"] + cx, pb["y"] + cy
        cls = page.evaluate(
            """([x, y]) => {
          const el = document.elementFromPoint(x, y)
          return el ? (el.className || '').toString() : 'null'
        }""",
            [x, y],
        )
        if "react-flow__pane" in cls or "react-flow__background" in cls:
            return x, y
    raise RuntimeError("找不到画布空白点")


def main():
    stamp = str(int(time.time()))
    name0 = f"C3冒烟-{stamp}"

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

        # ============ 1. 造一个临时流程（3 节点，位置互不重叠，避免打开即自动整理） ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {
                "nodes": [
                    {"id": "n1", "type": "start", "label": "开始", "position": {"x": 100, "y": 100}, "config": {"params": []}},
                    {"id": "n2", "type": "constant", "label": "常量数据", "position": {"x": 400, "y": 100}, "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                    {"id": "n3", "type": "output", "label": "输出", "position": {"x": 100, "y": 400}, "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
            },
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        # ============ 2. 打开编辑器，等画布就绪 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(600)  # 等视口记忆/自愈布局完成
        n0 = page.locator(".react-flow__node").count()
        check("画布初始 3 节点", n0 == 3, f"count={n0}")

        # ============ 3. 右键空白 → 画布菜单出现 ============
        blank_x, blank_y = find_blank_point(page)
        page.mouse.click(blank_x, blank_y, button="right")
        canvas_menu = page.locator("div.fixed.z-50.w-44")
        canvas_menu.wait_for(timeout=3000)
        texts = [b.inner_text().strip() for b in canvas_menu.locator("button").all()]
        joined = "|".join(texts)
        check("画布菜单出现", canvas_menu.count() > 0)
        check("菜单含「粘贴」", "粘贴" in joined, joined)
        check("菜单含「自动整理」", "自动整理" in joined)
        check("菜单含「适应画布」", "适应画布" in joined)
        check("菜单含缩放预设 50%/100%", "50%" in joined and "100%" in joined, joined)

        # ============ 4. 无剪贴板时粘贴置灰 ============
        paste_btn = canvas_menu.locator("button:has-text('粘贴')")
        check("无剪贴板时粘贴置灰", paste_btn.is_disabled())

        # 点击空白处关闭菜单
        cx, cy = find_blank_point(page)
        page.mouse.click(cx, cy, button="left")
        canvas_menu.wait_for(state="detached", timeout=3000)
        check("左键点击后菜单关闭", canvas_menu.count() == 0)

        # ============ 5. 复制节点后 → 粘贴可用并生效 ============
        page.locator(".react-flow__node").first.click()
        page.keyboard.press("Control+c")
        page.wait_for_timeout(150)
        blank_x, blank_y = find_blank_point(page)
        page.mouse.click(blank_x, blank_y, button="right")
        canvas_menu.wait_for(timeout=3000)
        check("复制后粘贴可用", not paste_btn.is_disabled())
        paste_btn.click()
        page.wait_for_timeout(300)
        n1 = page.locator(".react-flow__node").count()
        check("粘贴后节点 +1（3→4）", n1 == n0 + 1, f"count={n1}")

        # ============ 6. 自动整理 ============
        blank_x, blank_y = find_blank_point(page)
        page.mouse.click(blank_x, blank_y, button="right")
        canvas_menu.wait_for(timeout=3000)
        canvas_menu.locator("button:has-text('自动整理')").click()
        page.wait_for_selector("text=已按拓扑自动整理布局", timeout=3000)
        check("自动整理触发并提示", True)

        # ============ 7. 适应画布 ============
        before = viewport_transform(page)
        blank_x, blank_y = find_blank_point(page)
        page.mouse.click(blank_x, blank_y, button="right")
        canvas_menu.wait_for(timeout=3000)
        canvas_menu.locator("button:has-text('适应画布')").click()
        page.wait_for_timeout(500)
        after = viewport_transform(page)
        check("适应画布后 viewport 变化", before != after and after != "", f"{before} -> {after}")

        # ============ 8. 缩放预设 50% / 100% ============
        blank_x, blank_y = find_blank_point(page)
        page.mouse.click(blank_x, blank_y, button="right")
        canvas_menu.wait_for(timeout=3000)
        canvas_menu.locator("button:has-text('50%')").click()
        page.wait_for_timeout(500)
        s50 = viewport_scale(page)
        check("缩放预设 50% 生效", abs(s50 - 0.5) < 0.02, f"scale={s50}")
        blank_x, blank_y = find_blank_point(page)
        page.mouse.click(blank_x, blank_y, button="right")
        canvas_menu.wait_for(timeout=3000)
        canvas_menu.locator("button:has-text('100%')").click()
        page.wait_for_timeout(500)
        s100 = viewport_scale(page)
        check("缩放预设 100% 生效", abs(s100 - 1.0) < 0.02, f"scale={s100}")

        # ============ 9. 节点右键菜单不受影响 ============
        page.locator(".react-flow__node").first.click(button="right")
        node_menu = page.locator("div.fixed.z-50.w-40")
        node_menu.wait_for(timeout=3000)
        nt = "|".join(b.inner_text().strip() for b in node_menu.locator("button").all())
        check("节点右键菜单仍正常", "复制节点" in nt and "删除节点" in nt, nt)
        cx, cy = find_blank_point(page)
        page.mouse.click(cx, cy, button="left")
        node_menu.wait_for(state="detached", timeout=3000)

        # ============ 10. 清理 + JS 错误检查 ============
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
