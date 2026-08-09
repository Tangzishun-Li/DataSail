#!/usr/bin/env python3
"""Run 20 E2E 冒烟：C8 节点右键菜单（复制含连线 / 删除 / 断开所有连线 / 复制节点 ID）

覆盖：
1) 右键节点弹出上下文菜单（复制 / 删除 / 断开所有连线 / 复制节点 ID 四项，与画布空白菜单同套样式）；
2) 复制：走 Ctrl+C/V 同一剪贴板路径，新节点粘贴位置偏移 40px（含连线复制但外部端点连线不悬空）；
3) 复制后 Ctrl+V 复用剪贴板可再次粘贴；
4) 断开所有连线：连线清零、节点保留；Ctrl+Z 可撤销；
5) 删除：走现有删除+撤销栈；Ctrl+Z 可撤销；
6) 复制节点 ID：toast 提示 + 按钮 title 调试提示；
7) Esc / 点击空白处关闭菜单；右缘节点菜单不超出视口；
8) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_c8.py [base_url] [api_url]
前置: 后端 8012 + 前端 vite（本分支，--host 127.0.0.1）已启动。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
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
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def node_pos(page, nid: str):
    """读节点 DOM transform（屏幕坐标 translate(xpx, ypx)）"""
    return page.evaluate(
        """(id) => {
          const el = document.querySelector(`.react-flow__node[data-id="${id}"]`);
          if (!el) return null;
          const m = el.style.transform.match(/translate\\(([-0-9.]+)px,\\s*([-0-9.]+)px\\)/);
          return m ? [parseFloat(m[1]), parseFloat(m[2])] : null;
        }""",
        nid,
    )


def node_ids(page):
    return page.evaluate("[...document.querySelectorAll('.react-flow__node')].map(e => e.getAttribute('data-id'))")


def zoom_pct(page) -> float:
    t = page.locator('[title^="当前缩放"]').inner_text()
    return float(t.replace("%", "")) / 100.0


def main():
    stamp = str(int(time.time()))
    flow_name = f"C8冒烟-{stamp}"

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

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 造数：3 节点 2 连线（start → transform → output），显式位置避免自动整理 ============
        f = api("/api/flows", "POST", {
            "name": flow_name, "description": "",
            "dsl": {"nodes": [
                {"id": "n1", "type": "start", "label": "开始", "position": {"x": 0, "y": 0}, "config": {"params": []}},
                {"id": "n2", "type": "transform", "label": "转换", "position": {"x": 260, "y": 0}, "config": {"filters": []}},
                {"id": "n3", "type": "output", "label": "输出", "position": {"x": 520, "y": 0}, "config": {"fields": []}},
            ], "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ]},
        }, token)
        fid = f[1].get("id")
        check("创建临时流程（3 节点 2 连线）", bool(fid), f"id={fid}")
        if not fid:
            print("无法继续：流程创建失败")
            sys.exit(1)

        try:
            page.goto(BASE + f"/#/flows/{fid}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(500)  # 视口策略动画 settle
            # 收起左右面板：默认布局下画布仅 ~940px 宽，右缘节点会伸到属性面板下面被挡住
            # （右键被面板吞掉，冒烟测试需要全画布可见）
            for t in ("收起节点库", "收起属性面板"):
                btn = page.locator(f'[title="{t}"]')
                if btn.count():
                    btn.click()
            page.wait_for_timeout(300)
            check("画布渲染 3 节点 2 连线",
                  page.locator(".react-flow__node").count() == 3 and page.locator(".react-flow__edge").count() == 2,
                  f"nodes={page.locator('.react-flow__node').count()} edges={page.locator('.react-flow__edge').count()}")

            zoom = zoom_pct(page)
            check("当前缩放 100%（偏移断言基准）", abs(zoom - 1.0) < 0.01, f"zoom={zoom}")

            # ============ 2. 右键出菜单：四项 + title + 视口内 ============
            page.locator('.react-flow__node[data-id="n2"]').click(button="right")
            menu = page.locator("div.fixed.z-50", has_text="复制节点 ID")
            menu.wait_for(timeout=5000)
            items = menu.get_by_role("button")
            check("右键节点弹出菜单（4 项）", items.count() == 4, f"count={items.count()}")
            id_btn = menu.get_by_role("button", name="复制节点 ID", exact=True)
            check("「复制节点 ID」带调试 title 提示",
                  "调试" in (id_btn.get_attribute("title") or ""),
                  id_btn.get_attribute("title") or "")
            mb = menu.bounding_box()
            vw, vh = page.evaluate("[window.innerWidth, window.innerHeight]")
            check("菜单在视口内",
                  mb["x"] >= 0 and mb["x"] + mb["width"] <= vw and mb["y"] >= 0 and mb["y"] + mb["height"] <= vh,
                  f"box=({mb['x']:.0f},{mb['y']:.0f},{mb['width']:.0f},{mb['height']:.0f}) vp={vw}x{vh}")

            # ============ 3. Esc 关闭 ============
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            check("Esc 关闭菜单", menu.count() == 0)

            # ============ 4. 点击空白处关闭 ============
            page.locator('.react-flow__node[data-id="n3"]').click(button="right")
            menu.wait_for(timeout=5000)
            pane = page.locator(".react-flow__pane").first
            pb = pane.bounding_box()
            page.mouse.click(pb["x"] + 30, pb["y"] + 30)  # 画布左上空白
            page.wait_for_timeout(150)
            check("点击空白处关闭菜单", menu.count() == 0)

            # ============ 5. 复制：节点+关联连线入剪贴板，粘贴 +40px 偏移，连线不悬空 ============
            pos_before = node_pos(page, "n2")
            ids_before = set(node_ids(page))
            page.locator('.react-flow__node[data-id="n2"]').click(button="right")
            menu.wait_for(timeout=5000)
            menu.get_by_role("button", name="复制", exact=True).click()
            page.wait_for_selector("text=已粘贴 1 个节点", timeout=5000)
            new_ids = [i for i in node_ids(page) if i not in ids_before]
            check("复制后新增 1 个节点", len(new_ids) == 1, f"new={new_ids}")
            check("复制含连线但不产生悬空连线（edges 仍 2）",
                  page.locator(".react-flow__edge").count() == 2,
                  f"edges={page.locator('.react-flow__edge').count()}")
            check("复制 toast「已粘贴 1 个节点」", True)
            if new_ids:
                pos_new = node_pos(page, new_ids[0])
                dx = pos_new[0] - pos_before[0]
                dy = pos_new[1] - pos_before[1]
                check("粘贴位置偏移 40px（x/y 同向）",
                      abs(dx - 40 * zoom) < 2 and abs(dy - 40 * zoom) < 2,
                      f"dx={dx:.1f} dy={dy:.1f} expect={40 * zoom:.1f}")

            # ============ 6. Ctrl+V 复用剪贴板（菜单复制后立即可再粘贴） ============
            n_before = page.locator(".react-flow__node").count()
            page.keyboard.press("Meta+v")
            page.wait_for_function(
                f"document.querySelectorAll('.react-flow__node').length === {n_before + 1}", timeout=5000)
            check("菜单复制后 Ctrl+V 可再次粘贴", page.locator(".react-flow__node").count() == n_before + 1,
                  f"nodes={page.locator('.react-flow__node').count()}")

            # ============ 7. 断开所有连线：连线清零、节点保留；Ctrl+Z 撤销 ============
            page.locator('.react-flow__node[data-id="n2"]').click(button="right")
            menu.wait_for(timeout=5000)
            menu.get_by_role("button", name="断开所有连线", exact=True).click()
            page.wait_for_function("document.querySelectorAll('.react-flow__edge').length === 0", timeout=5000)
            check("断开所有连线后连线清零", True)
            check("断开连线保留节点位置", page.locator(".react-flow__node").count() == 5,
                  f"nodes={page.locator('.react-flow__node').count()}")
            page.keyboard.press("Meta+z")
            page.wait_for_function("document.querySelectorAll('.react-flow__edge').length === 2", timeout=5000)
            check("Ctrl+Z 撤销断开（连线恢复）", True)

            # ============ 8. 删除：走现有删除+撤销栈 ============
            page.locator('.react-flow__node[data-id="n3"]').click(button="right")
            menu.wait_for(timeout=5000)
            menu.get_by_role("button", name="删除", exact=True).click()
            page.wait_for_function(
                "document.querySelectorAll('.react-flow__node').length === 4 && document.querySelectorAll('.react-flow__edge').length === 1",
                timeout=5000,
            )
            check("删除节点（连带的入边一并删除）",
                  page.locator(".react-flow__node").count() == 4 and page.locator(".react-flow__edge").count() == 1,
                  f"nodes={page.locator('.react-flow__node').count()} edges={page.locator('.react-flow__edge').count()}")
            page.keyboard.press("Meta+z")
            # RF v12 节点与连线的 DOM 更新分两阶段提交：两个条件一起等，避免在
            # 「节点已恢复、连线未恢复」的间隙断言（此前偶发 nodes=5 edges=1 误报）
            page.wait_for_function(
                "document.querySelectorAll('.react-flow__node').length === 5 && document.querySelectorAll('.react-flow__edge').length === 2",
                timeout=5000,
            )
            check("Ctrl+Z 撤销删除（节点与连线恢复）",
                  page.locator(".react-flow__node").count() == 5 and page.locator(".react-flow__edge").count() == 2)

            # ============ 9. 复制节点 ID：toast 含内部 ID ============
            page.locator('.react-flow__node[data-id="n2"]').click(button="right")
            menu.wait_for(timeout=5000)
            menu.get_by_role("button", name="复制节点 ID", exact=True).click()
            page.wait_for_selector("text=已复制节点 ID：n2", timeout=5000)
            check("复制节点 ID toast 提示（调试用）", True)

            # ============ 10. 右缘节点右键：菜单不超出视口（定位钳制） ============
            pane_box = page.locator(".react-flow__pane").first.bounding_box()
            page.mouse.move(pane_box["x"] + 100, pane_box["y"] + 40)
            page.mouse.down(button="right")
            page.mouse.move(pane_box["x"] + 100 + 130, pane_box["y"] + 40, steps=6)
            page.mouse.up(button="right")
            page.wait_for_timeout(250)
            page.locator('.react-flow__node[data-id="n3"]').click(button="right")
            menu.wait_for(timeout=5000)
            mb = menu.bounding_box()
            vw, vh = page.evaluate("[window.innerWidth, window.innerHeight]")
            check("右缘节点右键菜单不超出视口",
                  mb["x"] >= 0 and mb["x"] + mb["width"] <= vw and mb["y"] >= 0 and mb["y"] + mb["height"] <= vh,
                  f"box=({mb['x']:.0f},{mb['y']:.0f},{mb['width']:.0f},{mb['height']:.0f}) vp={vw}x{vh}")

            # ============ 11. 清理 + JS 错误检查 ============
            api(f"/api/flows/{fid}", "DELETE", token=token)
            check("临时流程已清理", True)

            real_errors = [e for e in js_errors if "favicon" not in e.lower()]
            check("全程无 JS 错误", len(real_errors) == 0 and len(page_errors) == 0,
                  "; ".join((real_errors + page_errors)[:3]))
        finally:
            browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
