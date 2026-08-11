#!/usr/bin/env python3
"""W4 画布节点锁定冒烟（锁定防误拖/误删/误复制 + config 持久化 + 不进 undo 历史）。

验收覆盖：
1) 建 2 节点流程（API）→ 右键节点 → 菜单出现「锁定」→ 点击 → toast「已锁定 1 个节点」+
   节点卡右上角锁角标（[data-locked-badge]）；
2) 拖动锁定节点 → 位置不变（wrapper transform 不变）；拖动未锁定节点 → 正常移动；
3) Ctrl+Z 不回退锁定动作：先拖未锁节点（产生 undo 记录）→ 锁定另一节点 → Ctrl+Z
   只回退拖动，锁定角标仍在（锁定不 push snapshot，undo 恢复快照后按锁定事实源重新施加）；
4) 框选两节点 → Delete → 只删未锁节点 + toast「1 个节点已锁定，已跳过」；Ctrl+Z 恢复后
   锁定节点仍锁定；
5) 右键已锁定节点 → 菜单变「解锁」→ 点击 → toast「已解锁 1 个节点」→ 角标消失 → 可拖动；
6) 保存 → 刷新 → 锁定状态保持（config.locked 往返）；解锁 → 保存 → 刷新 → 锁定消失；
7) 全程 0 JS error；结束清理冒烟流程（H6：DELETE 软删除 + permanent 彻底删除）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runW4_lock.py [base_url] [api_url]
前置: 后端(8011) + 前端(vite 5177, VITE_PROXY_TARGET=http://127.0.0.1:8011) 已启动。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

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
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def node_wrapper(page, nid: str):
    """节点 wrapper（.react-flow__node[data-id=..]）——transform 即画布位置（屏幕像素）。"""
    return page.locator(f'.react-flow__node[data-id="{nid}"]')


def wrapper_xy(page, nid: str) -> tuple[float, float]:
    style = node_wrapper(page, nid).get_attribute("style") or ""
    m = re.search(r"translate\(([-\d.]+)px, ([-\d.]+)px", style)
    return (float(m.group(1)), float(m.group(2))) if m else (float("nan"), float("nan"))


def node_center(page, nid: str) -> tuple[float, float]:
    bb = node_wrapper(page, nid).bounding_box()
    assert bb, f"node {nid} bounding box missing"
    return (bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)


def is_blank(page, x: float, y: float) -> bool:
    for n in page.locator(".react-flow__node").all():
        bb = n.bounding_box()
        if bb and bb["x"] <= x <= bb["x"] + bb["width"] and bb["y"] <= y <= bb["y"] + bb["height"]:
            return False
    return True


def drag_node(page, nid: str, dx: float, dy: float) -> str:
    """从节点中心拖 dx/dy，返回 'moved'（位置变化）或 'no-move'。"""
    x0, y0 = wrapper_xy(page, nid)
    cx, cy = node_center(page, nid)
    page.mouse.move(cx, cy)
    page.wait_for_timeout(250)
    page.mouse.down()
    page.mouse.move(cx + dx, cy + dy, steps=8)
    page.mouse.up()
    page.wait_for_timeout(400)
    x1, y1 = wrapper_xy(page, nid)
    return "moved" if (abs(x1 - x0) > 30 or abs(y1 - y0) > 15) else "no-move"


def toast_texts(page) -> list[str]:
    return [t.inner_text() for t in page.locator('[role="status"]').all()]


def main():
    stamp = str(int(time.time()))
    flow_name = f"W4锁定冒烟-{stamp}"
    base_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 240, "y": 240}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 640, "y": 240}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.set_default_timeout(90000)
        page.set_default_navigation_timeout(180000)
        js_errors: list[str] = []
        page_errors: list[str] = []

        def on_console(m):
            if m.type != "error":
                return
            if "Failed to load resource" in m.text:
                return
            js_errors.append(m.text)

        page.on("console", on_console)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        def goto(url: str):
            for attempt in (1, 2):
                try:
                    page.goto(url, timeout=120000, wait_until="domcontentloaded")
                    return
                except Exception as e:
                    print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
                    page.wait_for_timeout(5000)
            raise RuntimeError(f"goto {url} failed twice")

        # ============ 0. 登录 + 建冒烟流程 ============
        goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=90000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=60000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        def cleanup_flows():
            try:
                status, lst = api("/api/flows", token=token)
                if status == 200:
                    for f in lst:
                        if f.get("name", "").startswith("W4锁定冒烟"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()

        status, flow = api("/api/flows", "POST",
                           {"name": flow_name, "description": "W4 锁定冒烟", "dsl": base_dsl}, token)
        check("API 创建冒烟流程成功", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]
        editor_url = f"{BASE}/#/flows/{flow_id}"

        # 跳过首次提示气泡 + 缩放控件自动收起（避免遮挡/干扰鼠标操作）
        page.evaluate(
            "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        goto(editor_url)
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=15000)
        page.wait_for_timeout(800)  # 等视口策略 / 过渡稳定

        check("画布渲染 2 个节点", node_wrapper(page, "n1").count() == 1 and node_wrapper(page, "n2").count() == 1)

        # ============ 1. 未锁节点可拖动（同时产生一条 undo 记录） ============
        x0, y0 = wrapper_xy(page, "n2")
        cx, cy = node_center(page, "n2")
        page.mouse.move(cx, cy)
        page.wait_for_timeout(250)  # hover 过渡稳定
        page.mouse.down()
        page.mouse.move(cx + 120, cy + 80, steps=8)
        page.mouse.up()
        page.wait_for_timeout(400)  # 等位置提交 + 位移过渡
        x1, y1 = wrapper_xy(page, "n2")
        check("未锁节点 n2 拖动后位置变化", abs(x1 - x0) > 40 and abs(y1 - y0) > 20, f"({x0:.0f},{y0:.0f})->({x1:.0f},{y1:.0f})")

        # ============ 2. 右键锁定 n1 ============
        # force=True：节点若被视口裁切，Playwright 会合成滚动 react-flow 容器，
        # 触发画布 scroll 捕获把刚弹出的菜单关掉（H2 冒烟同款防护）
        node_wrapper(page, "n1").click(button="right", force=True)
        page.wait_for_timeout(700)
        lock_btn = page.locator("button", has_text="锁定").last  # 菜单项（含「解锁」时 last 取菜单内）
        lock_btn.wait_for(state="visible", timeout=10000)
        check("右键菜单出现「锁定」项", lock_btn.is_visible() and "锁定" in lock_btn.inner_text())
        lock_btn.click()
        page.wait_for_selector('[data-id="n1"] [data-locked-badge]', timeout=10000)
        check("锁定后 n1 出现锁角标", True)
        texts = toast_texts(page)
        check("锁定 toast「已锁定 1 个节点」", any("已锁定 1 个节点" in t for t in texts), str(texts)[:80])

        # ============ 3. Ctrl+Z 不回退锁定动作 ============
        page.keyboard.press("Control+z")
        page.wait_for_timeout(500)
        check("Ctrl+Z 后 n1 仍锁定（角标在）", page.locator('[data-id="n1"] [data-locked-badge]').count() == 1)
        # 同时确认刚才撤销的是 n2 的拖动（undo 栈顶 = 拖动）
        xz, yz = wrapper_xy(page, "n2")
        check("Ctrl+Z 回退了 n2 的拖动（撤销栈顶是拖动）", abs(xz - x0) < 2 and abs(yz - y0) < 2, f"({xz:.0f},{yz:.0f})")

        # ============ 4. 拖动锁定节点不移动 ============
        lx0, ly0 = wrapper_xy(page, "n1")
        lcx, lcy = node_center(page, "n1")
        page.mouse.move(lcx, lcy)
        page.wait_for_timeout(250)
        page.mouse.down()
        page.mouse.move(lcx + 100, lcy + 80, steps=8)
        page.mouse.up()
        page.wait_for_timeout(400)
        lx1, ly1 = wrapper_xy(page, "n1")
        check("锁定节点 n1 拖动后位置不变", abs(lx1 - lx0) < 2 and abs(ly1 - ly0) < 2,
              f"({lx0:.0f},{ly0:.0f})->({lx1:.0f},{ly1:.0f})")

        # ============ 5. 框选两节点 Delete：只删未锁节点 + toast ============
        n1b = node_wrapper(page, "n1").bounding_box()
        n2b = node_wrapper(page, "n2").bounding_box()
        pane = page.locator(".react-flow__pane").bounding_box()
        assert n1b and n2b and pane, "节点/画布 bounding box 缺失"
        sx = min(n1b["x"], n2b["x"]) - 40
        sy = min(n1b["y"], n2b["y"]) - 40
        ex = max(n1b["x"] + n1b["width"], n2b["x"] + n2b["width"]) + 40
        ey = max(n1b["y"] + n1b["height"], n2b["y"] + n2b["height"]) + 40
        # 框选起点/终点必须落在画布 pane 内（且不在节点上）
        sx = max(sx, pane["x"] + 10)
        sy = max(sy, pane["y"] + 10)
        ex = min(ex, pane["x"] + pane["width"] - 10)
        ey = min(ey, pane["y"] + pane["height"] - 10)
        assert is_blank(page, sx, sy) and is_blank(page, ex, ey), "框选起点/终点落在节点上"
        page.mouse.move(sx, sy)
        page.mouse.down()
        page.mouse.move(ex, ey, steps=10)
        page.mouse.up()
        page.wait_for_timeout(300)
        sel_count = page.evaluate("document.querySelectorAll('.react-flow__node.selected').length")
        check("框选同时选中两节点", sel_count == 2, f"selected={sel_count}")
        page.keyboard.press("Delete")
        page.wait_for_timeout(700)  # 160ms 淡出 + 提交
        check("删除后 n2 消失", node_wrapper(page, "n2").count() == 0)
        check("删除后锁定节点 n1 保留", node_wrapper(page, "n1").count() == 1
              and page.locator('[data-id="n1"] [data-locked-badge]').count() == 1)
        texts = toast_texts(page)
        check("删除 toast「1 个节点已锁定，已跳过」", any("1 个节点已锁定，已跳过" in t for t in texts), str(texts)[:80])

        # ============ 6. Ctrl+Z 恢复删除：n1 仍锁定 ============
        page.keyboard.press("Control+z")
        page.wait_for_timeout(600)
        check("Ctrl+Z 恢复 n2", node_wrapper(page, "n2").count() == 1)
        check("恢复后 n1 仍锁定", page.locator('[data-id="n1"] [data-locked-badge]').count() == 1)

        # ============ 7. 多选态右键（混合选区 → 全部锁定；nodesselection-rect 右键路径） ============
        # 上一步 Ctrl+Z 后 n1+n2 仍是框选残留（多选时 React Flow 在选区上盖
        # nodesselection-rect，右键落在 rect 上 → onSelectionContextMenu 弹菜单）。
        node_wrapper(page, "n1").click(button="right", force=True)
        page.wait_for_timeout(700)
        lock_all_btn = page.locator("button", has_text="锁定").last
        lock_all_btn.wait_for(state="visible", timeout=10000)
        check("多选混合选区菜单显示「锁定」（全部锁定）", "锁定" in lock_all_btn.inner_text())
        lock_all_btn.click()
        page.wait_for_selector('[data-id="n2"] [data-locked-badge]', timeout=10000)
        check("多选锁定后 n1+n2 均有锁角标",
              page.locator('[data-id="n1"] [data-locked-badge]').count() == 1
              and page.locator('[data-id="n2"] [data-locked-badge]').count() == 1)
        texts = toast_texts(page)
        check("多选锁定 toast「已锁定 2 个节点」", any("已锁定 2 个节点" in t for t in texts), str(texts)[:80])
        page.keyboard.press("Control+z")
        page.wait_for_timeout(500)
        check("多选锁定后 Ctrl+Z 不回退（锁定不产生 undo 记录）",
              page.locator('[data-id="n1"] [data-locked-badge]').count() == 1
              and page.locator('[data-id="n2"] [data-locked-badge]').count() == 1)

        # ============ 8. 保存 → 刷新 → 锁定持久化（config 往返）+ 刷新后仍不可拖 ============
        page.keyboard.press("Control+s")
        page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
        check("保存成功 toast「已保存」", True)
        _, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
        cfgs = {n["id"]: n["config"] for n in dsl.get("nodes", [])}
        check("后端 DSL n1/n2 config.locked === true",
              cfgs.get("n1", {}).get("locked") is True and cfgs.get("n2", {}).get("locked") is True,
              str(cfgs)[:120])
        page.reload()
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_timeout(800)
        check("刷新后锁定保持（n1+n2 双角标）",
              page.locator('[data-id="n1"] [data-locked-badge]').count() == 1
              and page.locator('[data-id="n2"] [data-locked-badge]').count() == 1)
        check("刷新后锁定节点仍不可拖（dslToRf 注入 draggable=false）",
              drag_node(page, "n2", 90, 60) == "no-move")

        # ============ 9. 解锁 → 可拖动 → 保存 → 刷新 → 解锁持久化 ============
        node_wrapper(page, "n1").click(button="right", force=True)
        page.wait_for_timeout(700)
        unlock_btn = page.locator("button", has_text="解锁").last
        unlock_btn.wait_for(state="visible", timeout=10000)
        check("已锁定节点菜单变「解锁」", "解锁" in unlock_btn.inner_text())
        unlock_btn.click()
        page.wait_for_timeout(400)
        check("解锁后角标消失", page.locator('[data-id="n1"] [data-locked-badge]').count() == 0)
        texts = toast_texts(page)
        check("解锁 toast「已解锁 1 个节点」", any("已解锁 1 个节点" in t for t in texts), str(texts)[:80])
        check("解锁后 n1 可拖动", drag_node(page, "n1", 90, 60) == "moved")
        page.keyboard.press("Control+s")
        page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
        _, dsl2 = api(f"/api/flows/{flow_id}/dsl", token=token)
        cfgs2 = {n["id"]: n["config"] for n in dsl2.get("nodes", [])}
        check("后端 DSL n1.config.locked 已清除", not cfgs2.get("n1", {}).get("locked"), str(cfgs2)[:120])
        page.reload()
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_timeout(800)
        check("刷新后 n1 无锁角标（解锁持久化）",
              page.locator('[data-id="n1"] [data-locked-badge]').count() == 0
              and page.locator('[data-id="n2"] [data-locked-badge]').count() == 1)

        # ============ 10. 收尾 ============
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        check("结束清理冒烟流程", True)
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} page={page_errors[:2]}")
        browser.close()

    print(f"\n===== W4 冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
