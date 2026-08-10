"""H3 节点/便签 hover 快捷操作条冒烟（就近操作免右键）。

覆盖（验收标准）：
1) 常规节点 hover 右上角浮出快捷条（复制/断开连线/删除 3 个 24px 图标钮，删除钮 hover 红色警示），
   点击复制 → 节点数 +1；断开 → 该节点关联连线全移除；删除 → 节点数 -1；
2) 便签节点选中浮条（折叠/复制/改色/删除 4 钮）：改色 → 循环 NOTE_COLORS（黄→粉）；
   折叠 → 正文隐藏并随 Ctrl+S 持久化（config.collapsed=true / config.color=pink）；复制 → 节点数 +1；删除 → 节点数 -1；
3) 流程列表行 hover 出现独立「复制」按钮（A3-2：⋮ 拆出的独立入口），点击 → 跳转新副本流程；
4) 节点拖拽不受快捷条影响（拖拽后位置变化并保存成功）；
5) 全程 0 JS 错误。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_affine_h3.py [base_url] [api_url] [meta_db]
前置: 后端(8000，DATASAIL_DATABASE_URL 指向 meta_db) + 前端(5173) 已启动。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

from e2e_common import BASE, API, check, login, summary

STAMP = str(int(time.time()))[-6:]
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_h3_smoke/meta.db"


def api(path: str, method: str = "GET", body=None, token: str | None = None, timeout: int = 90):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def api_retry(path: str, method: str = "GET", body=None, token: str | None = None, tries: int = 5):
    """重负载机器上后端可能被饿死：登录/建流程等关键调用带重试。"""
    last = None
    for i in range(tries):
        try:
            return api(path, method, body, token)
        except Exception as e:  # noqa: BLE001 - 网络超时统一重试
            last = e
            time.sleep(5 * (i + 1))
    raise last


def node_count(page) -> int:
    return page.locator(".react-flow__node").count()


def edge_count(page) -> int:
    return page.locator(".react-flow__edge").count()


def wait_bar(page, selector: str, visible: bool = True, timeout: int = 30000, scope: str = ""):
    """浮条真实可见性：opacity:0 对 Playwright visible 判定不可靠，轮询计算样式。
    scope 限定时必须落在指定节点内（多节点同 DOM 时避免命中别的节点浮条）。"""
    want = "1" if visible else "0"
    page.wait_for_function(
        """(args) => {
            const root = args[2] ? document.querySelector(args[2]) : document;
            const el = root && root.querySelector(args[0]);
            return el && getComputedStyle(el).opacity === args[1];
        }""",
        arg=(selector, want, scope),
        timeout=timeout,
    )

def main():
    flow_id = None
    token = None
    copy_id = None
    try:
        code, login_resp = api_retry("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        assert code == 200, f"登录失败 {code} {login_resp}"
        token = login_resp["access_token"]

        name = f"H3 hover 冒烟 {STAMP}"
        dsl = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "数据查询",
                 "config": {"datasource_id": None, "sql": "SELECT 1", "params": {}, "timeout": 30, "max_rows": 50000}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
                {"id": "n4", "type": "note", "label": "便签",
                 "config": {"text": "H3 便签冒烟", "color": "yellow", "font_size": "md"}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        }
        code, resp = api_retry("/api/flows", "POST", {"name": name, "description": "H3 冒烟", "dsl": dsl}, token)
        flow_id = resp.get("id") if isinstance(resp, dict) else None
        assert code in (200, 201) and flow_id, f"创建流程失败 {code} {resp}"

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.set_default_timeout(30000)
            page = ctx.new_page()
            js_errors: list[str] = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

            # ---------- 画布：hover 快捷条 ----------
            login(page)  # 浏览器侧先走登录页拿 localStorage token
            page.goto(f"{BASE}/#/flows/{flow_id}")
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=30000)
            page.wait_for_timeout(600)

            check("画布初始节点数=4", node_count(page) == 4, f"n={node_count(page)}")
            check("画布初始连线数=2", edge_count(page) == 2, f"e={edge_count(page)}")

            # 1) hover 常规节点 → 快捷条出现（3 钮：复制/断开/删除）
            page.hover('.react-flow__node[data-id="n2"]')
            wait_bar(page, "[data-hover-bar]", scope='.react-flow__node[data-id="n2"]')
            acts = page.locator('[data-id="n2"] [data-hover-bar] [data-act]').evaluate_all(
                "(els) => els.map((e) => e.getAttribute('data-act'))"
            )
            check("hover 快捷条 3 钮=复制/断开/删除", acts == ["copy", "disconnect", "delete"], f"{acts}")

            # 删除钮 hover 红色警示（#f87171）
            page.hover('[data-id="n2"] [data-hover-bar] [data-act="delete"]')
            page.wait_for_timeout(250)
            del_color = page.evaluate(
                """() => {
                    const b = document.querySelector('[data-id="n2"] [data-hover-bar] [data-act="delete"]');
                    return b ? getComputedStyle(b).color : null;
                }"""
            )
            check("删除钮 hover 红色警示", del_color == "rgb(248, 113, 113)", f"color={del_color}")

            # 2) 断开连线：n2 关联 2 条边全移除（先断开再复制——复制副本落点 +40 会盖住原节点）
            page.hover('.react-flow__node[data-id="n2"]')
            wait_bar(page, "[data-hover-bar]", scope='.react-flow__node[data-id="n2"]')
            page.click('[data-id="n2"] [data-hover-bar] [data-act="disconnect"]')
            page.wait_for_function("document.querySelectorAll('.react-flow__edge').length === 0", timeout=30000)
            check("快捷条断开生效：连线数=0", edge_count(page) == 0, f"e={edge_count(page)}")

            # 3) 复制：节点数 4 → 5（此时 n2 已无连线，副本 +40 落点与原节点重叠属既有行为）
            page.hover('.react-flow__node[data-id="n2"]')
            wait_bar(page, "[data-hover-bar]", scope='.react-flow__node[data-id="n2"]')
            page.click('[data-id="n2"] [data-hover-bar] [data-act="copy"]')
            page.wait_for_function("document.querySelectorAll('.react-flow__node').length === 5", timeout=30000)
            check("快捷条复制生效：节点数=5", node_count(page) == 5, f"n={node_count(page)}")

            # 4) 删除节点：5 → 4（副本盖住 n2 中部，hover 定位 n2 左上角未覆盖区域）
            page.hover('.react-flow__node[data-id="n2"]', position={"x": 20, "y": 20})
            wait_bar(page, "[data-hover-bar]", scope='.react-flow__node[data-id="n2"]')
            page.click('[data-id="n2"] [data-hover-bar] [data-act="delete"]')
            page.wait_for_function("document.querySelectorAll('.react-flow__node').length === 4", timeout=30000)
            check("快捷条删除生效：节点数=4", node_count(page) == 4, f"n={node_count(page)}")

            # ---------- 便签选中浮条 ----------
            page.click('.react-flow__node[data-id="n4"]')
            wait_bar(page, "[data-note-bar]", scope='.react-flow__node[data-id="n4"]')
            nacts = page.locator('[data-id="n4"] [data-note-bar] [data-act]').evaluate_all(
                "(els) => els.map((e) => e.getAttribute('data-act'))"
            )
            check("便签浮条 4 钮=折叠/复制/改色/删除", nacts == ["collapse", "copy", "color", "delete"], f"{nacts}")

            # 改色：黄 → 粉（选中态边框恒蓝，需先取消选中再读边框色——点 n1 取消选中）
            page.click('[data-id="n4"] [data-note-bar] [data-act="color"]')
            page.wait_for_timeout(250)
            page.click('.react-flow__node[data-id="n1"]')
            page.wait_for_timeout(250)
            border = page.evaluate(
                """() => {
                    const el = document.querySelector('.react-flow__node[data-id="n4"] .ds-node-card');
                    return el ? getComputedStyle(el).borderColor : null;
                }"""
            )
            check("改色生效：黄→粉", border == "rgb(236, 72, 153)", f"border={border}")

            # 折叠：正文隐藏 → Ctrl+S 落库验证
            page.click('.react-flow__node[data-id="n4"]')
            wait_bar(page, "[data-note-bar]", scope='.react-flow__node[data-id="n4"]')
            page.click('[data-id="n4"] [data-note-bar] [data-act="collapse"]')
            page.wait_for_timeout(300)
            check("折叠生效：正文隐藏", page.locator('[data-id="n4"] [data-note-body]').count() == 0)

            page.keyboard.press("Control+s")
            page.wait_for_timeout(1200)
            code, d = api(f"/api/flows/{flow_id}/dsl", token=token)
            n4cfg = next((n["config"] for n in d.get("nodes", []) if n["id"] == "n4"), None)
            check("Ctrl+S 持久化：config.color=pink", n4cfg and n4cfg.get("color") == "pink", f"{n4cfg}")
            check("Ctrl+S 持久化：config.collapsed=true", n4cfg and n4cfg.get("collapsed") is True, f"{n4cfg}")

            # 展开 → 便签复制（4→5）→ 删除原便签（5→4）
            page.click('.react-flow__node[data-id="n4"]')
            wait_bar(page, "[data-note-bar]", scope='.react-flow__node[data-id="n4"]')
            page.click('[data-id="n4"] [data-note-bar] [data-act="collapse"]')
            page.wait_for_timeout(300)
            check("展开生效：正文恢复", page.locator('[data-id="n4"] [data-note-body]').count() == 1)

            page.click('[data-id="n4"] [data-note-bar] [data-act="copy"]')
            page.wait_for_function("document.querySelectorAll('.react-flow__node').length === 5", timeout=30000)
            check("便签复制生效：节点数=5", node_count(page) == 5)

            page.click('.react-flow__node[data-id="n4"]')
            wait_bar(page, "[data-note-bar]", scope='.react-flow__node[data-id="n4"]')
            page.click('[data-id="n4"] [data-note-bar] [data-act="delete"]')
            page.wait_for_function("document.querySelectorAll('.react-flow__node').length === 4", timeout=30000)
            check("便签删除生效：节点数=4", node_count(page) == 4)

            # ---------- 拖拽不受快捷条影响：拖 n1（画布内，避免贴边节点中心落在画布外）并保存 ----------
            code, d0 = api(f"/api/flows/{flow_id}/dsl", token=token)
            pos0 = next((n["position"] for n in d0.get("nodes", []) if n["id"] == "n1"), None)
            n1 = page.locator('.react-flow__node[data-id="n1"]')
            box = n1.bounding_box()
            assert box
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2 - 80, box["y"] + box["height"] / 2 + 100, steps=8)
            page.mouse.up()
            page.wait_for_timeout(400)
            new_box = n1.bounding_box()
            moved = new_box and abs(new_box["x"] - box["x"]) > 40
            check("节点拖拽不受快捷条影响", moved,
                  f"({box['x']:.0f},{box['y']:.0f})→({new_box['x']:.0f},{new_box['y']:.0f})" if new_box else "lost")
            page.keyboard.press("Control+s")
            page.wait_for_timeout(1000)
            code, d2 = api(f"/api/flows/{flow_id}/dsl", token=token)
            pos = next((n["position"] for n in d2.get("nodes", []) if n["id"] == "n1"), None)
            check("拖拽位置已保存（与拖前不同）", bool(pos) and pos != pos0, f"before={pos0} after={pos}")

            # ---------- 流程列表行：⋮ 拆出的独立「复制」按钮（A3-2） ----------
            page.goto(f"{BASE}/#/flows")
            card = page.locator(f'.card:has-text("{name}")').first
            card.wait_for(state="visible", timeout=30000)
            card.hover()
            # 复制钮的父容器（行内操作区）由 opacity-0 → 1 淡入
            page.wait_for_function(
                """() => {
                    const el = document.querySelector('[data-copy-flow]');
                    return el && getComputedStyle(el.parentElement).opacity === '1';
                }""",
                timeout=5000,
            )
            check("列表行 hover 出现独立复制钮", True)
            card.locator("[data-copy-flow]").click()
            # 等待跳转到编辑器页（hash 从 /flows 变为 /flows/<新id>）
            page.wait_for_function(
                """() => /^#\\/flows\\/\\d+$/.test(location.hash)""",
                timeout=10000,
            )
            page.wait_for_selector(".react-flow__node", timeout=30000)
            m = re.search(r"#/flows/(\d+)$", page.url)
            copy_id = int(m.group(1)) if m else None
            check("点击复制钮 → 跳转新副本流程", copy_id and copy_id != flow_id, f"copy_id={copy_id}")

            # ---------- 汇总 ----------
            check("0 JS 错误", not js_errors, "; ".join(js_errors[:3]))
            browser.close()
    finally:
        # 专用 smoke 库：无论是否残留（含超时但后端已建出的流程），全部清扫
        if token:
            try:
                code, rows = api("/api/flows", token=token)
                for f in rows if isinstance(rows, list) else []:
                    if f.get("id"):
                        api(f"/api/flows/{f['id']}", "DELETE", token=token)
            except Exception:  # noqa: BLE001 - 清理失败不掩盖主结果
                pass

    sys.exit(summary("Run 22 H3 hover 快捷条 E2E"))


if __name__ == "__main__":
    main()
