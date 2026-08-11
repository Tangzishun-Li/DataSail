#!/usr/bin/env python3
"""Run22-C 画布多选对齐/等距分布冒烟（浮动工具栏 + 右键子菜单 + 功能区分布下拉）。

验收覆盖：
1) API 建 3 节点流程（同尺寸 constant，位置已知）→ 编辑器加载；
2) Ctrl 多选 ≥2 节点 → 选区上方浮动工具栏出现（[data-testid=ds-multiselect-toolbar]）；
3) 工具栏一键对齐 6 向：左/水平居中/右/顶/垂直居中/底 → 位置断言（16px 网格吸附）；
4) 工具栏等距分布 2 向：水平/垂直 → 等间距断言（首尾贴包围盒两端）；
5) 撤销（Ctrl+Z）→ 对齐/分布全部回退到操作前位置；
6) 右键菜单「对齐 / 分布」飞出于菜单（menu-align-*）→ 同样生效；
7) 功能区「分布」下拉（ribbon-distribute-*）→ 同样生效；
8) W4 锁定节点：锁定 n2 后对齐 → n2 不位移但参与包围盒参考（其余节点对齐到含 n2 的包围盒边）；
9) Run21-D 禁用节点：禁用 n3 后对齐 → n3 不位移（同 8）；
10) 全程 0 JS error；结束清理冒烟流程（H6：DELETE 软删除 + permanent 彻底删除）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_c_align_distribute.py [base_url] [api_url]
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

# constant 节点 NODE_SIZE = 190x110
W, H = 190, 110

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def node_wrapper(page, nid: str):
    return page.locator(f'.react-flow__node[data-id="{nid}"]')


def node_xy(page, nid: str) -> tuple[float, float]:
    """节点在画布坐标系的位置（style transform translate，缩放无关）。"""
    style = node_wrapper(page, nid).get_attribute("style") or ""
    m = re.search(r"translate\(([-\d.]+)px, ([-\d.]+)px", style)
    return (float(m.group(1)), float(m.group(2))) if m else (float("nan"), float("nan"))


def node_flow_size(page, nid: str) -> tuple[float, float]:
    """节点在画布坐标系的实测宽高（bbox / zoom）。"""
    bb = node_wrapper(page, nid).bounding_box()
    assert bb, f"node {nid} bounding box missing"
    t = page.evaluate("document.querySelector('.react-flow__viewport').style.transform") or ""
    m = re.search(r"scale\(([\d.]+)\)", t)
    z = float(m.group(1)) if m else 1.0
    return (bb["width"] / z, bb["height"] / z)


def toast_texts(page) -> list[str]:
    return [t.inner_text() for t in page.locator('[role="status"]').all()]


def main():
    stamp = str(int(time.time()))
    flow_name = f"Run22C对齐分布冒烟-{stamp}"
    base_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量A", "config": {"fields": [{"name": "a", "type": "number"}]}, "position": {"x": 96, "y": 96}},
            {"id": "n2", "type": "constant", "label": "常量B", "config": {"fields": [{"name": "b", "type": "number"}]}, "position": {"x": 500, "y": 304}},
            {"id": "n3", "type": "constant", "label": "常量C", "config": {"fields": [{"name": "c", "type": "number"}]}, "position": {"x": 704, "y": 320}},
        ],
        "edges": [],
    }
    # 包围盒（全选时）：minX=96 minY=96 maxX=894 (704+190) maxY=430 (320+110)
    # 对齐期望（16px 网格吸附，x/y 双轴）：
    #   left: x=96；right: x=894-190=704；top: y=96；bottom: y=430-110=320
    #   centerH: 96+(894-96-190)/2=400；centerV: 96+(430-96-110)/2=208
    # 分布期望：
    #   distH: 包围盒 96..894，宽 3*190，gap=(798-570)/2=114 → n1.x=96, n2.x=400, n3.x=704（n2 500→400）
    #   distV: 包围盒 96..430，高 3*110，gap=(334-330)/2=2 → n1.y=96, n2.y=208, n3.y=320（n2 304→208）
    INIT = {"n1": (96, 96), "n2": (500, 304), "n3": (704, 320)}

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
                        if f.get("name", "").startswith("Run22C对齐分布冒烟"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()
        status, flow = api("/api/flows", "POST",
                           {"name": flow_name, "description": "Run22-C 多选对齐/分布冒烟", "dsl": base_dsl}, token)
        check("API 创建冒烟流程成功", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]

        # ============ 1. 编辑器加载 ============
        editor_url = f"{BASE}/#/flows/{flow_id}"
        page.evaluate(
            "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        goto(editor_url)
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_selector('.react-flow__node[data-id="n3"]', timeout=15000)
        page.wait_for_timeout(800)
        check("画布渲染 3 个节点", node_wrapper(page, "n1").count() == 1 and node_wrapper(page, "n3").count() == 1)
        x1, y1 = node_xy(page, "n1")
        check("节点初始位置与 DSL 一致", abs(x1 - 96) < 0.5 and abs(y1 - 96) < 0.5, f"n1=({x1:.0f},{y1:.0f})")

        # ============ 2. 多选 3 节点 → 浮动工具栏出现 ============
        # macOS 上 RF 多选键 = Meta（multiSelectionKeyCode: isMacOs() ? 'Meta' : 'Control'）
        for nid in ("n1", "n2", "n3"):
            page.keyboard.down("Meta")
            node_wrapper(page, nid).click(force=True)
            page.keyboard.up("Meta")
        page.wait_for_timeout(400)
        toolbar = page.locator('[data-testid="ds-multiselect-toolbar"]')
        check("多选 3 节点后浮动工具栏出现", toolbar.count() == 1)
        check("工具栏含 6 对齐 + 2 分布按钮",
              toolbar.locator('[data-testid^="align-"]').count() == 6
              and toolbar.locator('[data-testid^="distribute-"]').count() == 2)

        # 2b. 框选路径：清空选区 → 空白处拖拽框选覆盖全部节点 → 工具栏同样出现
        pb = page.locator(".react-flow__pane").bounding_box()
        page.mouse.click(pb["x"] + pb["width"] - 60, pb["y"] + pb["height"] - 40)
        page.wait_for_timeout(400)
        page.mouse.move(pb["x"] + 24, pb["y"] + 24)
        page.mouse.down()
        page.mouse.move(pb["x"] + pb["width"] - 40, pb["y"] + pb["height"] - 40, steps=12)
        page.mouse.up()
        page.wait_for_timeout(600)
        sel_count = page.evaluate("Array.from(document.querySelectorAll('.react-flow__node.selected')).length")
        check("框选覆盖 3 节点后浮动工具栏出现", toolbar.count() == 1, f"sel={sel_count}")

        # ============ 3. 工具栏 6 向对齐（一键作用于整个选区；每次对齐后 Ctrl+Z 复位再测下一向） ============
        def expect_all(name: str, key: str, want_x: float | None, want_y: float | None):
            toolbar.locator(f'[data-testid="align-{key}"]').click()
            page.wait_for_timeout(500)  # 等待 UI-T6 180ms 过渡
            ok = True
            detail = []
            for nid in ("n1", "n2", "n3"):
                x, y = node_xy(page, nid)
                if want_x is not None and abs(x - want_x) > 0.5:
                    ok = False
                if want_y is not None and abs(y - want_y) > 0.5:
                    ok = False
                detail.append(f"{nid}=({x:.0f},{y:.0f})")
            check(f"工具栏「{name}」3 节点位置正确", ok, " ".join(detail))
            # 复位：撤销本次对齐，回到初始位置再测下一向
            page.keyboard.press("Control+z")
            page.wait_for_timeout(400)
            ok = True
            for nid, (wx, wy) in INIT.items():
                x, y = node_xy(page, nid)
                if abs(x - wx) > 0.5 or abs(y - wy) > 0.5:
                    ok = False
            check(f"「{name}」后 Ctrl+Z 复位", ok)

        expect_all("左对齐", "left", 96, None)
        expect_all("水平居中", "centerH", 400, None)
        expect_all("右对齐", "right", 704, None)
        expect_all("顶对齐", "top", None, 96)
        expect_all("垂直居中", "centerV", None, 208)
        expect_all("底对齐", "bottom", None, 320)

        # ============ 5. 工具栏等距分布（水平/垂直） ============
        # 水平：包围盒 96..894，宽度 3*190，gap=(798-570)/2=114
        #   n1.x=96, n2.x=96+190+114=400, n3.x=400+190+114=704（两端贴盒，中间均分）
        toolbar.locator('[data-testid="distribute-distH"]').click()
        page.wait_for_timeout(500)
        xs = [node_xy(page, n) [0] for n in ("n1", "n2", "n3")]
        check("水平等距分布：两端贴包围盒", abs(xs[0] - 96) < 0.5 and abs(xs[2] - 704) < 0.5, f"xs={xs}")
        check("水平等距分布：相邻间距相等", abs((xs[1] - xs[0]) - (xs[2] - xs[1])) < 0.5, f"gaps={xs[1]-xs[0]:.1f}/{xs[2]-xs[1]:.1f}")
        check("水平等距分布：n2 落在 400", abs(xs[1] - 400) < 0.5, f"n2.x={xs[1]:.1f}")
        texts = toast_texts(page)
        check("水平分布 toast「已水平等距分布 3 个节点」", any("已水平等距分布 3 个节点" in t for t in texts), str(texts)[:80])

        # 垂直：包围盒 96..430，高度 3*110，gap=(334-330)/2=2
        #   n1.y=96, n2.y=96+110+2=208, n3.y=208+110+2=320
        toolbar.locator('[data-testid="distribute-distV"]').click()
        page.wait_for_timeout(500)
        ys = [node_xy(page, n) [1] for n in ("n1", "n2", "n3")]
        check("垂直等距分布：两端贴包围盒", abs(ys[0] - 96) < 0.5 and abs(ys[2] - 320) < 0.5, f"ys={ys}")
        check("垂直等距分布：相邻间距相等", abs((ys[1] - ys[0]) - (ys[2] - ys[1])) < 0.5, f"gaps={ys[1]-ys[0]:.1f}/{ys[2]-ys[1]:.1f}")
        check("垂直等距分布：n2 落在 208", abs(ys[1] - 208) < 0.5, f"n2.y={ys[1]:.1f}")

        # 撤销回到初始（两次 Ctrl+Z：distV → distH）
        page.keyboard.press("Control+z")
        page.wait_for_timeout(400)
        page.keyboard.press("Control+z")
        page.wait_for_timeout(400)
        ok = True
        for nid, (wx, wy) in INIT.items():
            x, y = node_xy(page, nid)
            if abs(x - wx) > 0.5 or abs(y - wy) > 0.5:
                ok = False
        check("两次 Ctrl+Z 撤销分布回到初始位置", ok)

        # ============ 6. 右键菜单「对齐 / 分布」飞出于菜单 ============
        # 先点击画布空白清空选区（撤销后节点仍处于选中态，Meta+click 会变成取消选择）
        # → Meta 多选 3 节点 → 右键已选中的 n2（保留多选）→ 子菜单 → 左对齐作用于整个选区
        pane = page.locator(".react-flow__pane")
        pb = pane.bounding_box()
        page.mouse.click(pb["x"] + pb["width"] - 60, pb["y"] + pb["height"] - 40)
        page.wait_for_timeout(400)
        for nid in ("n1", "n2", "n3"):
            page.keyboard.down("Meta")
            node_wrapper(page, nid).click(force=True)
            page.keyboard.up("Meta")
        page.wait_for_timeout(300)
        node_wrapper(page, "n2").click(button="right", force=True)
        page.wait_for_timeout(600)
        flyout_btn = page.locator('[data-testid="menu-toggle-align"]')
        check("右键菜单出现「对齐 / 分布」子菜单入口", flyout_btn.count() == 1)
        flyout_btn.click()
        page.wait_for_timeout(400)
        flyout = page.locator('[data-testid="ds-align-flyout"]')
        check("飞出于菜单出现（6 对齐 + 2 分布）",
              flyout.count() == 1 and flyout.locator('[data-testid^="menu-align-"]').count() == 6
              and flyout.locator('[data-testid^="menu-distribute-"]').count() == 2)
        flyout.locator('[data-testid="menu-align-left"]').click()
        page.wait_for_timeout(500)
        ok = True
        for nid in ("n1", "n2", "n3"):
            x, _ = node_xy(page, nid)
            if abs(x - 96) > 0.5:
                ok = False
        check("右键子菜单「左对齐」作用于整个选区", ok, f"n1x={node_xy(page,'n1')[0]:.0f} n2x={node_xy(page,'n2')[0]:.0f} n3x={node_xy(page,'n3')[0]:.0f}")
        check("子菜单点击后自动关闭", page.locator('[data-testid="ds-align-flyout"]').count() == 0)
        # 撤销恢复
        page.keyboard.press("Control+z")
        page.wait_for_timeout(400)

        # ============ 7. 功能区「分布」下拉（datasail:distribute 事件） ============
        page.get_by_text("编辑", exact=True).first.click()
        page.wait_for_timeout(300)
        page.get_by_text("分布", exact=True).first.click()
        page.wait_for_timeout(400)
        page.locator('[data-testid="ribbon-distribute-distH"]').click()
        page.wait_for_timeout(500)
        xs = [node_xy(page, n) [0] for n in ("n1", "n2", "n3")]
        check("功能区「分布 → 水平等距分布」生效", abs(xs[1] - 400) < 0.5 and abs(xs[2] - 704) < 0.5, f"xs={xs}")
        page.keyboard.press("Control+z")
        page.wait_for_timeout(400)

        # ============ 8. W4 锁定节点：锁定 n2 → 对齐时 n2 不位移但参与包围盒参考 ============
        # 先点击画布空白清空选区 → 右键 n2（单选）→ 锁定仅 n2
        pb = page.locator(".react-flow__pane").bounding_box()
        page.mouse.click(pb["x"] + pb["width"] - 60, pb["y"] + pb["height"] - 40)
        page.wait_for_timeout(400)
        node_wrapper(page, "n2").click(button="right", force=True)
        page.wait_for_timeout(600)
        page.locator("button", has_text="锁定").last.click()
        page.wait_for_timeout(400)
        texts = toast_texts(page)
        check("锁定 n2 toast「已锁定 1 个节点」", any("已锁定 1 个节点" in t for t in texts), str(texts)[:80])

        # Meta 多选 3 节点 → 工具栏左对齐：包围盒含 n2（minX=96），n1/n3 → 96，n2 不动
        for nid in ("n1", "n2", "n3"):
            page.keyboard.down("Meta")
            node_wrapper(page, nid).click(force=True)
            page.keyboard.up("Meta")
        page.wait_for_timeout(400)
        toolbar2 = page.locator('[data-testid="ds-multiselect-toolbar"]')
        check("锁定后浮动工具栏仍在（多选保留）", toolbar2.count() == 1)
        toolbar2.locator('[data-testid="align-left"]').click()
        page.wait_for_timeout(500)
        x1, _ = node_xy(page, "n1")
        x2, _ = node_xy(page, "n2")
        x3, _ = node_xy(page, "n3")
        check("锁定节点参与包围盒参考（minX=96）", abs(x1 - 96) < 0.5 and abs(x3 - 96) < 0.5, f"n1.x={x1:.0f} n3.x={x3:.0f}")
        check("锁定节点 n2 不位移", abs(x2 - 500) < 0.5, f"n2.x={x2:.0f}")

        # ============ 9. Run21-D 禁用节点：禁用 n3 → 对齐时 n3 不位移 ============
        # 点击空白清空 → 右键 n2（单选）→ 解锁 n2；再右键 n3（单选）→ 禁用仅 n3
        pb = page.locator(".react-flow__pane").bounding_box()
        page.mouse.click(pb["x"] + pb["width"] - 60, pb["y"] + pb["height"] - 40)
        page.wait_for_timeout(400)
        node_wrapper(page, "n2").click(button="right", force=True)
        page.wait_for_timeout(600)
        page.locator("button", has_text="解锁").last.click()
        page.wait_for_timeout(300)
        node_wrapper(page, "n3").click(button="right", force=True)
        page.wait_for_timeout(600)
        page.locator('[data-testid="menu-toggle-enabled"]').last.click()
        page.wait_for_timeout(400)
        texts = toast_texts(page)
        check("禁用 n3 toast「已禁用 1 个节点」", any("已禁用 1 个节点" in t for t in texts), str(texts)[:80])

        # Meta 多选 3 节点 → 工具栏顶对齐：包围盒 minY=96（含 n3），n1/n2 → 96，n3 不动
        for nid in ("n1", "n2", "n3"):
            page.keyboard.down("Meta")
            node_wrapper(page, nid).click(force=True)
            page.keyboard.up("Meta")
        page.wait_for_timeout(400)
        toolbar3 = page.locator('[data-testid="ds-multiselect-toolbar"]')
        toolbar3.locator('[data-testid="align-top"]').click()
        page.wait_for_timeout(500)
        _, y1 = node_xy(page, "n1")
        _, y2 = node_xy(page, "n2")
        _, y3 = node_xy(page, "n3")
        check("禁用节点参与包围盒参考（minY=96）", abs(y1 - 96) < 0.5 and abs(y2 - 96) < 0.5, f"n1.y={y1:.0f} n2.y={y2:.0f}")
        check("禁用节点 n3 不位移", abs(y3 - 320) < 0.5, f"n3.y={y3:.0f}")

        # ============ 10. 收尾：0 JS error + 清理 ============
        check("全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} page={page_errors[:2]}")
        cleanup_flows()
        print(f"\n{len(passed)} passed, {len(failed)} failed")
        for f in failed:
            print(f"  FAILED: {f}")
        sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
