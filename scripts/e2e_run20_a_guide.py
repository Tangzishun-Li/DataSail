#!/usr/bin/env python3
"""Run20-A 画布拖动对齐辅助线（magnetic guideline）冒烟。

验收覆盖：
1) 拖动节点靠拢另一节点边缘 ≤6px → 出现贯穿画布参考线（.ds-guide-line，--accent 细线）且
   节点精确吸附（非 16px 网格位置，如 x=430）；松手参考线消失；
2) 垂直中心线对齐（≤6px 阈值 + 离网格吸附，如 y=218）；
3) 多线同时命中 → 全部显示（竖线@n1右边缘 + 横线@n1顶边，2 条）；
4) Ctrl+Z 撤销拖动 → 参考线不残留（不进 undo 历史）；重做恢复吸附位置；
5) 保存 → 后端 DSL 位置 = 吸附后的精确值（非网格值）→ 刷新重开后位置一致（拓扑正确）；
6) 设置页关闭开关（localStorage datasail:pref:magnetic_guide='0'）→ 重开画布拖动不再出现
   参考线、只回落到 16px 网格；重新开启后恢复；
7) W4 锁定节点不参与对齐计算（锁 n1 后拖 n2 无参考线不吸附；解锁后恢复）；
8) 全程 0 JS error；结束清理冒烟流程（软删除 + permanent）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_a_guide.py [base_url] [api_url]
前置: 后端(8011, 独立库) + 前端(vite 5177, VITE_PROXY_TARGET=http://127.0.0.1:8011) 已启动。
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
    return page.locator(f'.react-flow__node[data-id="{nid}"]')


def wrapper_xy(page, nid: str) -> tuple[float, float]:
    style = node_wrapper(page, nid).get_attribute("style") or ""
    m = re.search(r"translate\(([-\d.]+)px, ([-\d.]+)px", style)
    return (float(m.group(1)), float(m.group(2))) if m else (float("nan"), float("nan"))


def node_center(page, nid: str) -> tuple[float, float]:
    bb = node_wrapper(page, nid).bounding_box()
    assert bb, f"node {nid} bounding box missing"
    return (bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)


def canvas_zoom(page) -> float:
    """画布缩放：viewport transform 里的 scale。"""
    t = page.evaluate("document.querySelector('.react-flow__viewport').style.transform") or ""
    m = re.search(r"scale\(([\d.]+)\)", t)
    return float(m.group(1)) if m else 1.0


def node_flow_size(page, nid: str) -> tuple[float, float]:
    """节点在画布坐标系的实测宽高（bbox / zoom）。"""
    bb = node_wrapper(page, nid).bounding_box()
    z = canvas_zoom(page)
    return (bb["width"] / z, bb["height"] / z)


def guide_lines(page) -> list[dict]:
    """当前画布上的参考线：[{axis:'x'|'y', value: 画布坐标}]。竖线 height=100%，横线 width=100%。"""
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('.ds-guide-line')).map(el => ({
          axis: el.style.height === '100%' ? 'x' : 'y',
          value: el.style.height === '100%' ? parseFloat(el.style.left) : parseFloat(el.style.top)
        }))"""
    )


def drag_to_grid(page, nid: str, tx: float, ty: float, hold=True):
    """把节点精确拖到目标网格位置（画布坐标）。

    RF 的拖拽锚点 = 按下后第一次 pointermove 的位置（而不是按下点）：先做 2px 激活移动
    （锚点 = 按下点+2px，位置可控），再一次性移到 锚点 + (目标网格 - 起始位置)，
    节点最终恰好落在目标网格上（RF 内部 snap 与位移公式一致）。hold=True 时按住不放，
    供拖动中断言参考线。"""
    cx, cy = node_center(page, nid)
    wx, wy = wrapper_xy(page, nid)
    z = canvas_zoom(page)
    page.mouse.move(cx, cy)
    page.wait_for_timeout(250)
    page.mouse.down()
    ax, ay = cx + 2, cy
    page.mouse.move(ax, ay, steps=1)
    page.wait_for_timeout(60)
    page.mouse.move(ax + (tx - wx) * z, ay + (ty - wy) * z, steps=8)
    page.wait_for_timeout(180)  # 等最后一次 onNodeDrag 的 setState 渲染
    if not hold:
        page.mouse.up()
        page.wait_for_timeout(400)


def minimap_off(page):
    """关掉小地图（默认开，右下角会盖住节点吞掉 mousedown）。"""
    page.evaluate("window.dispatchEvent(new CustomEvent('datasail:toggle-minimap'))")
    page.wait_for_timeout(400)
    assert page.locator(".react-flow__minimap").count() == 0, "小地图未能关闭"


def main():
    stamp = str(int(time.time()))
    flow_name = f"Run20A对齐辅助线冒烟-{stamp}"
    base_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 240, "y": 240}},
            {"id": "n2", "type": "sql_source", "label": "SQL数据源", "config": {"sql": "select 1"}, "position": {"x": 640, "y": 400}},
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
                        if f.get("name", "").startswith("Run20A对齐辅助线冒烟"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()

        status, flow = api("/api/flows", "POST",
                           {"name": flow_name, "description": "Run20-A 对齐辅助线冒烟", "dsl": base_dsl}, token)
        check("API 创建冒烟流程成功", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]
        editor_url = f"{BASE}/#/flows/{flow_id}"

        page.evaluate(
            "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        goto(editor_url)
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=15000)
        page.wait_for_timeout(800)
        minimap_off(page)
        check("画布渲染 2 个节点", node_wrapper(page, "n1").count() == 1 and node_wrapper(page, "n2").count() == 1)
        check("默认开启对齐辅助线", page.evaluate("localStorage.getItem('datasail:pref:magnetic_guide')") in (None, "1"))

        # 参考几何（画布坐标，来自 DOM 实测，缩放无关）
        w1, h1 = node_flow_size(page, "n1")
        x1, y1 = wrapper_xy(page, "n1")
        n1_right = x1 + w1
        n1_cx = x1 + w1 / 2
        n1_cy = y1 + h1 / 2
        n1_top = y1
        w2, h2 = node_flow_size(page, "n2")
        n2_cy_off = h2 / 2  # n2 中心相对顶边的偏移（实测，非 NODE_SIZE 估算）
        y_center = n1_cy - n2_cy_off  # n2 中心 y 对齐 n1 中心 y 时的顶边目标（非网格值）
        print(f"  [geom] n1=({x1:.0f},{y1:.0f}) {w1:.0f}x{h1:.0f} right={n1_right:.0f} cx={n1_cx:.0f} cy={n1_cy:.0f}"
              f" | n2 {w2:.0f}x{h2:.0f} 中心对齐目标 y={y_center:.1f}")

        # ============ 1. 左边缘对齐：拖 n2 左边缘靠近 n1 右边缘（网格落点 432，目标 430，偏差 2px） ============
        drag_to_grid(page, "n2", 432, 400)  # 鼠标按住不放：最终网格位置 432
        lines = guide_lines(page)
        check("拖动中命中左边缘：1 条竖线 @n1 右边缘",
              len(lines) == 1 and lines[0]["axis"] == "x" and abs(lines[0]["value"] - n1_right) < 0.5,
              str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        check("松手后参考线消失", page.locator(".ds-guide-line").count() == 0)
        x2, y2 = wrapper_xy(page, "n2")
        check("n2 精确吸附到 n1 右边缘（x=430 而非网格 432）", abs(x2 - n1_right) < 0.5 and abs(y2 - 400) < 0.5,
              f"({x2:.1f},{y2:.1f})")

        # ============ 2. 垂直中心线对齐：拖到网格落点 224，目标离网格（偏差约 1-6px，阈值内） ============
        drag_to_grid(page, "n2", 640, 224)
        lines = guide_lines(page)
        check("拖动中命中垂直中心线：1 条横线 @n1 中心 y",
              len(lines) == 1 and lines[0]["axis"] == "y" and abs(lines[0]["value"] - n1_cy) < 0.5,
              str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        x2, y2 = wrapper_xy(page, "n2")
        # 中心对齐断言：n2 中心（顶边+实测半高）贴近 n1 中心 y（容忍 bbox 与 RF measured 的亚像素差）
        check("n2 中心 y 精确对齐（离网格目标，非 224）",
              abs((y2 + n2_cy_off) - n1_cy) < 1.5 and abs(x2 - 640) < 0.5 and abs(y2 - 224) >= 1,
              f"({x2:.1f},{y2:.1f}) 中心 {y2 + n2_cy_off:.1f} vs {n1_cy:.1f}")
        t2_pos = (x2, y2)  # 记录 T2 落点，供 Ctrl+Z 回退断言（与实测一致，非估算）

        # ============ 3. 多线同时命中：拖到 (430,240) —— 竖线@右边缘 + 横线@顶边 同时显示 ============
        drag_to_grid(page, "n2", 432, 240)
        lines = guide_lines(page)
        check("多线同时命中：竖线@n1 右边缘 + 横线@n1 顶边（共 2 条）",
              len(lines) == 2
              and any(l["axis"] == "x" and abs(l["value"] - n1_right) < 0.5 for l in lines)
              and any(l["axis"] == "y" and abs(l["value"] - n1_top) < 0.5 for l in lines),
              str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        check("松手后多线全部消失", page.locator(".ds-guide-line").count() == 0)
        x2, y2 = wrapper_xy(page, "n2")
        check("n2 最终吸附位置 (430,240)", abs(x2 - n1_right) < 0.5 and abs(y2 - n1_top) < 0.5,
              f"({x2:.1f},{y2:.1f})")

        # ============ 4. Ctrl+Z 撤销：参考线不残留（不进 undo 历史），重做恢复 ============
        page.keyboard.press("Control+z")
        page.wait_for_timeout(500)
        xz, yz = wrapper_xy(page, "n2")
        check("Ctrl+Z 回退到拖动前位置（T2 落点）",
              abs(xz - t2_pos[0]) < 0.5 and abs(yz - t2_pos[1]) < 0.5,
              f"({xz:.1f},{yz:.1f}) vs {t2_pos}")
        check("撤销后无参考线残留", page.locator(".ds-guide-line").count() == 0)
        page.keyboard.press("Control+Shift+z")
        page.wait_for_timeout(500)
        xr, yr = wrapper_xy(page, "n2")
        check("重做恢复吸附位置 (430,240)", abs(xr - n1_right) < 0.5 and abs(yr - n1_top) < 0.5,
              f"({xr:.1f},{yr:.1f})")

        # ============ 5. 保存 → 后端 DSL 位置 = 吸附精确值（非网格）→ 刷新重开一致 ============
        page.keyboard.press("Control+s")
        page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
        check("保存成功 toast「已保存」", True)
        _, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
        pos = {n["id"]: n.get("position") for n in dsl.get("nodes", [])}
        check("后端 DSL n2 位置 = 吸附值 (430,240)（拓扑正确、非网格值）",
              pos.get("n2") and abs(pos["n2"]["x"] - n1_right) < 0.5 and abs(pos["n2"]["y"] - n1_top) < 0.5,
              str(pos.get("n2")))
        page.reload()
        page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=90000)
        page.wait_for_timeout(800)
        minimap_off(page)
        xr, yr = wrapper_xy(page, "n2")
        check("刷新重开后位置与吸附后一致 (430,240)", abs(xr - n1_right) < 0.5 and abs(yr - n1_top) < 0.5,
              f"({xr:.1f},{yr:.1f})")

        # ============ 6. 设置页关闭开关 → 重开画布：无参考线、只回落 16px 网格 ============
        goto(BASE + "/#/settings")
        page.wait_for_selector('nav[aria-label="设置分组"]', timeout=90000)
        page.locator('nav[aria-label="设置分组"] button', has_text="默认配置").click()
        page.wait_for_timeout(400)
        toggle = page.locator('button[role="switch"][title="拖动对齐辅助线"]')
        toggle.wait_for(state="visible", timeout=10000)
        check("设置页出现「拖动对齐辅助线」开关（默认开）", toggle.get_attribute("aria-checked") == "true")
        toggle.click()
        page.wait_for_timeout(300)
        check("关闭后 localStorage 持久化为 '0'",
              page.evaluate("localStorage.getItem('datasail:pref:magnetic_guide')") == "0")
        goto(editor_url)
        page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=90000)
        page.wait_for_timeout(800)
        minimap_off(page)
        drag_to_grid(page, "n2", 480, 240)  # 目标网格 480，仅 2px 处本应命中右边缘参考线
        lines = guide_lines(page)
        check("关闭开关后拖动不再出现参考线", len(lines) == 0, str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        x2, y2 = wrapper_xy(page, "n2")
        check("关闭开关后只回落到 16px 网格（x=480）", abs(x2 - 480) < 0.5, f"({x2:.1f},{y2:.1f})")

        # ============ 7. 重新开启开关 → 恢复参考线 + 吸附 ============
        goto(BASE + "/#/settings")
        page.wait_for_selector('nav[aria-label="设置分组"]', timeout=90000)
        page.locator('nav[aria-label="设置分组"] button', has_text="默认配置").click()
        page.wait_for_timeout(400)
        toggle = page.locator('button[role="switch"][title="拖动对齐辅助线"]')
        toggle.wait_for(state="visible", timeout=10000)
        toggle.click()
        page.wait_for_timeout(300)
        check("重新开启后 localStorage 持久化为 '1'",
              page.evaluate("localStorage.getItem('datasail:pref:magnetic_guide')") == "1")
        goto(editor_url)
        page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=90000)
        page.wait_for_timeout(800)
        minimap_off(page)
        drag_to_grid(page, "n2", 432, 240)  # 网格落点 432 → 2px 偏差命中右边缘（顶边 240 同命中）
        lines = guide_lines(page)
        check("重新开启后拖动恢复参考线（含右边缘竖线）",
              len(lines) >= 1
              and any(l["axis"] == "x" and abs(l["value"] - n1_right) < 0.5 for l in lines),
              str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        x2, y2 = wrapper_xy(page, "n2")
        check("重新开启后恢复精确吸附 (x=430)", abs(x2 - n1_right) < 0.5, f"({x2:.1f},{y2:.1f})")

        # ============ 8. W4：锁定 n1 不参与对齐计算 ============
        node_wrapper(page, "n1").click(button="right", force=True)
        page.wait_for_timeout(700)
        lock_btn = page.locator("button", has_text="锁定").last
        lock_btn.wait_for(state="visible", timeout=10000)
        lock_btn.click()
        page.wait_for_selector('[data-id="n1"] [data-locked-badge]', timeout=10000)
        check("n1 已锁定（角标出现）", True)
        # 拖 n2 到 (432,288)：x=432 距 n1 右边缘 2px 本应命中（y=288 距 n1 各线均 >6px 无命中）
        # ——锁定节点不算基准 → 无参考线，只回落网格 (432,288)
        drag_to_grid(page, "n2", 432, 288)
        lines = guide_lines(page)
        check("锁定节点不参与对齐：无参考线", len(lines) == 0, str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        x2, y2 = wrapper_xy(page, "n2")
        check("锁定节点不参与对齐：只回落网格 (432,288)", abs(x2 - 432) < 0.5 and abs(y2 - 288) < 0.5,
              f"({x2:.1f},{y2:.1f})")

        # ============ 9. 解锁 n1 → 恢复参与对齐（同尺寸节点左/中/右 3 线同时命中） ============
        node_wrapper(page, "n1").click(button="right", force=True)
        page.wait_for_timeout(700)
        unlock_btn = page.locator("button", has_text="解锁").last
        unlock_btn.wait_for(state="visible", timeout=10000)
        unlock_btn.click()
        page.wait_for_timeout(400)
        check("n1 解锁（角标消失）", page.locator('[data-id="n1"] [data-locked-badge]').count() == 0)
        # n2 左边缘 → n1 左边缘（x=240：左/中/右全部 0 偏差命中 → 多线同时显示；y 无命中）
        drag_to_grid(page, "n2", 240, 288)
        lines = guide_lines(page)
        check("解锁后恢复参考线（多线同时命中）",
              len(lines) >= 3
              and any(l["axis"] == "x" and abs(l["value"] - x1) < 0.5 for l in lines)
              and any(l["axis"] == "x" and abs(l["value"] - n1_cx) < 0.5 for l in lines)
              and any(l["axis"] == "x" and abs(l["value"] - n1_right) < 0.5 for l in lines),
              str(lines))
        page.mouse.up()
        page.wait_for_timeout(400)
        x2, y2 = wrapper_xy(page, "n2")
        check("解锁后恢复精确对齐 (240,288)", abs(x2 - x1) < 0.5 and abs(y2 - 288) < 0.5,
              f"({x2:.1f},{y2:.1f})")

        # ============ 10. 收尾 ============
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        check("结束清理冒烟流程", True)
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} page={page_errors[:2]}")
        browser.close()

    print(f"\n===== Run20-A 对齐辅助线冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
