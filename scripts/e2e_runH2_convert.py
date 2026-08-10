#!/usr/bin/env python3
"""H2 节点类型就地转换冒烟：/ 斜杠菜单 + 右键「转换为…」→ 类型/图标/颜色更新、id 与连线保留、config 迁移/重置

覆盖（验收标准逐条）：
1) 选中节点按 / 弹出转换菜单（跟随节点位置、当前类型打勾、输入/处理/输出分组、16 项平铺）；
2) 即输即滤（HTTP → 1 项）、↑/↓ 高亮移动、Enter 确认 → 节点类型/图标/颜色更新；
3) 转换保留节点 id 与连线（边数不变、端点不变）；
4) 未改名的节点 label 跟随新类型默认名；config 按兼容组迁移（sql→http：params/timeout 保留）、
   不兼容字段重置（datasource_id/sql 清空，不报错）；
5) 右键菜单 →「转换为…」一级平铺菜单（不嵌套）→ 选类型生效（http→sql 迁回）；
6) csv→excel has_header 迁移、csv_text 重置；
7) branch → transform：条件连线保留（是/否边仍在，DSL condition 字段保留）；
8) 过滤无结果显示「未找到匹配类型」；Esc 关闭；点击空白处关闭；
9) 保存/重载 DSL 正常（转换结果持久化）；全程 0 JS 错误；结束清理（删除临时流程与数据源）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH2_convert.py [base_url] [api_url]
前置: 后端(8000) + 前端 vite dev(默认 5173) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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


def build_dsl(ds_id: int) -> dict:
    """10 节点流程：主线链 + CSV→Excel 链 + 分支（是/否条件边）。"""
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 60}},
        {"id": "n2", "type": "sql_source", "label": "数据查询", "config": {"datasource_id": ds_id, "sql": "SELECT 1", "params": {"status": "active"}, "timeout": 30, "max_rows": 50000}, "position": {"x": 260, "y": 60}},
        {"id": "n3", "type": "http_source", "label": "HTTP 请求", "config": {"method": "GET", "url": "https://example.com", "timeout": 10}, "position": {"x": 480, "y": 60}},
        {"id": "n4", "type": "transform", "label": "数据转换", "config": {"operation": "filter", "rules": []}, "position": {"x": 700, "y": 60}},
        {"id": "n5", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 920, "y": 60}},
        {"id": "n6", "type": "csv_source", "label": "CSV 数据", "config": {"csv_text": "a,b\n1,2", "delimiter": ",", "has_header": True}, "position": {"x": 40, "y": 240}},
        {"id": "n7", "type": "excel_source", "label": "Excel 数据", "config": {"file_id": None, "has_header": True}, "position": {"x": 260, "y": 240}},
        {"id": "n8", "type": "branch", "label": "条件分支", "config": {"condition": '渠道 == "线上"'}, "position": {"x": 40, "y": 420}},
        {"id": "n9", "type": "output", "label": "线上输出", "config": {"fields": []}, "position": {"x": 260, "y": 420}},
        {"id": "n10", "type": "output", "label": "线下输出", "config": {"fields": []}, "position": {"x": 480, "y": 420}},
    ]
    edges = [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
        {"id": "e3", "source": "n3", "target": "n4"},
        {"id": "e4", "source": "n4", "target": "n5"},
        {"id": "e5", "source": "n6", "target": "n7"},
        {"id": "e6", "source": "n8", "target": "n9", "condition": True},
        {"id": "e7", "source": "n8", "target": "n10", "condition": False},
    ]
    return {"nodes": nodes, "edges": edges}


def dsl_of(flow_id: int, token: str) -> dict:
    """当前 DSL：版本化后走专属端点 GET /api/flows/{id}/dsl（/{id} 不再内嵌 dsl）。"""
    _, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
    return dsl if isinstance(dsl, dict) else {}


def node_of(dsl: dict, nid: str) -> dict:
    return next(n for n in dsl.get("nodes", []) if n["id"] == nid)


def node_type(page, nid: str) -> str | None:
    """节点类型：data-node-type 在 .ds-node-card 上（React Flow wrapper 无此属性）。"""
    return page.locator(f'.react-flow__node[data-id="{nid}"] .ds-node-card').get_attribute("data-node-type")


def main():
    stamp = str(int(time.time()))
    ds_name = f"H2转换测试源-{stamp}"
    flow_name = f"H2转换冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector("input[type=password]", timeout=30000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=30000)
        page.goto(BASE + "/#/flows", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_url("**/#/flows", timeout=30000)
        page.wait_for_selector("text=新建流程", timeout=30000)
        check("admin 登录成功", "/#/flows" in page.url)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 准备：数据源 + 10 节点流程 ============
        status, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite"}, token)
        check(f"创建数据源 {ds_name}", status == 201 and ds.get("id"), str(ds.get("id")))
        ds_id = ds.get("id")
        status, flow = api(
            "/api/flows", "POST",
            {"name": flow_name, "description": "H2 转换冒烟临时流程", "dsl": build_dsl(ds_id)},
            token,
        )
        check("创建 10 节点流程", status == 201 and flow.get("id"), f"status={status} {flow.get('detail', '')}")
        flow_id = flow.get("id")

        try:
            # ============ 2. 打开编辑器 ============
            page.goto(BASE + f"/#/flows/{flow_id}", wait_until="domcontentloaded", timeout=120000)
            page.wait_for_selector(".react-flow__node", timeout=30000)
            page.wait_for_function(
                "document.querySelectorAll('.react-flow__node').length === 10", timeout=30000
            )
            check("画布渲染 10 个节点", True)

            # ============ 3. 选中节点按 / → 转换菜单弹出 ============
            page.locator('.react-flow__node[data-id="n2"]').click()
            page.wait_for_timeout(700)
            page.keyboard.press("/")
            menu = page.locator('[data-testid="convert-menu"]')
            menu.wait_for(state="visible", timeout=20000)
            items = page.locator('[data-testid="convert-item"]')
            check("/ 弹出转换菜单", True)
            check("菜单 16 个类型平铺", items.count() == 16, f"count={items.count()}")
            check("输入/处理/输出分组标题", all(
                page.locator(f"text={g}").count() >= 1 for g in ("输入", "处理", "输出")
            ))
            # 菜单跟随节点位置：出现在节点矩形右侧附近（节点在视口内）
            nb = page.locator('.react-flow__node[data-id="n2"]').bounding_box()
            mb = menu.bounding_box()
            check("菜单跟随节点位置弹出", mb is not None and nb is not None and mb["x"] >= nb["x"], f"node.x={nb['x'] if nb else None} menu.x={mb['x'] if mb else None}")
            cur = page.locator('[data-testid="convert-item"][data-node-type="sql_source"]')
            check("当前类型打勾", cur.get_attribute("data-current") == "true")
            check("当前类型行含 ✓ 图标", cur.locator("svg[aria-label='当前类型']").count() == 1)

            # ============ 4. 即输即滤 + ↑/↓ + Enter 转换 ============
            m_input = page.locator('input[placeholder*="输入过滤节点类型"]')
            try:
                page.wait_for_function("document.activeElement?.tagName === 'INPUT'", timeout=3000)
                focused = True
            except Exception:
                focused = False
            check("菜单输入框自动聚焦", focused)
            m_input.fill("HTTP")
            page.wait_for_timeout(300)
            check("过滤 HTTP → 1 项", items.count() == 1 and items.first.get_attribute("data-node-type") == "http_source")
            page.keyboard.press("Enter")
            page.wait_for_timeout(700)
            check("Enter 确认后菜单关闭", menu.count() == 0)
            card2 = page.locator('.react-flow__node[data-id="n2"]')
            check("n2 类型变为 http_source", node_type(page, "n2") == "http_source", node_type(page, "n2") or "")
            check("n2 卡片显示新类型名「HTTP 请求」", card2.locator("text=HTTP 请求").count() >= 1)
            # 类型强调色变化：选中态卡片边框固定为蓝色高亮环，读图标强调色（sql 蓝 #3b82f6 → http 粉 #ec4899）
            icon_color = card2.evaluate("el => getComputedStyle(el.querySelector('.ds-node-icon')).color")
            check("图标强调色随类型更新（非旧类型蓝）", "59, 130, 246" not in icon_color, icon_color)
            check("节点 id 保留", page.locator('.react-flow__node[data-id="n2"]').count() == 1)
            edge_n = page.evaluate("document.querySelectorAll('.react-flow__edge').length")
            check("连线数量保留（7 条）", edge_n == 7, f"edges={edge_n}")

            # ============ 5. 保存 → API 校验：config 迁移（params/timeout 保留，datasource_id/sql 重置） ============
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            check("Ctrl+S 保存成功", True)
            dsl = dsl_of(flow_id, token)
            n2 = node_of(dsl, "n2")
            check("DSL n2 类型持久化为 http_source", n2["type"] == "http_source", n2["type"])
            c = n2["config"]
            check("config.timeout 迁移保留（30）", c.get("timeout") == 30, str(c.get("timeout")))
            check("config.params 迁移保留", c.get("params") == {"status": "active"}, json.dumps(c.get("params"), ensure_ascii=False))
            check("config.datasource_id 重置（不残留）", "datasource_id" not in c, json.dumps(c, ensure_ascii=False)[:80])
            check("config.sql 重置（http 默认无该字段）", "sql" not in c, json.dumps(c, ensure_ascii=False)[:80])

            # ============ 6. 右键 →「转换为…」→ 转回 SQL 源 ============
            # force=True：节点若被视口底部裁切，Playwright 动作前会合成滚动 react-flow 容器，
            # 触发 FlowCanvas 的 scroll 捕获关闭监听把刚弹出的菜单立刻关掉（真实用户无此路径）
            page.locator('.react-flow__node[data-id="n2"]').click(button="right", force=True)
            page.wait_for_timeout(700)
            ctx_btn = page.locator("button:has-text('转换为…')")
            check("右键菜单含「转换为…」（一级入口）", ctx_btn.count() == 1)
            ctx_btn.click()
            page.wait_for_timeout(300)
            menu2 = page.locator('[data-testid="convert-menu"]')
            check("点击「转换为…」打开平铺菜单（无二级嵌套）", menu2.is_visible())
            # 平铺判定：菜单内直接可见类型行（不是只有单个子菜单触发器）
            check("菜单内直接平铺类型行", page.locator('[data-testid="convert-item"]').count() == 16)
            page.locator('input[placeholder*="输入过滤节点类型"]').fill("SQL")
            page.wait_for_timeout(300)
            page.keyboard.press("Enter")
            page.wait_for_timeout(700)
            card2 = page.locator('.react-flow__node[data-id="n2"]')
            check("右键转换为 SQL 源", node_type(page, "n2") == "sql_source")
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            dsl = dsl_of(flow_id, token)
            c = node_of(dsl, "n2")["config"]
            check("转回 sql_source：timeout 仍 30（来回迁移）", c.get("timeout") == 30, str(c.get("timeout")))
            check("转回 sql_source：datasource_id 为 null（重置）", c.get("datasource_id") is None)

            # ============ 7. csv → excel：has_header 迁移、csv_text 重置 ============
            page.locator('.react-flow__node[data-id="n6"]').click()
            page.wait_for_timeout(700)
            page.keyboard.press("/")
            page.wait_for_selector('[data-testid="convert-menu"]', timeout=20000)
            page.locator('input[placeholder*="输入过滤节点类型"]').fill("Excel")
            page.wait_for_timeout(300)
            page.keyboard.press("Enter")
            page.wait_for_timeout(700)
            check("csv → excel 转换生效", node_type(page, "n6") == "excel_source")
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            c = node_of(dsl_of(flow_id, token), "n6")["config"]
            check("has_header 迁移保留（true）", c.get("has_header") is True, str(c.get("has_header")))
            check("csv_text 重置不残留", "csv_text" not in c, json.dumps(c, ensure_ascii=False)[:80])

            # ============ 8. branch → transform：条件连线保留 ============
            page.locator('.react-flow__node[data-id="n8"]').click(button="right", force=True)
            page.wait_for_timeout(700)
            page.locator("button:has-text('转换为…')").click()
            page.wait_for_selector('[data-testid="convert-menu"]', timeout=20000)
            page.locator('input[placeholder*="输入过滤节点类型"]').fill("转换")
            page.wait_for_timeout(300)
            page.keyboard.press("Enter")
            page.wait_for_timeout(700)
            check("branch → transform 转换生效", node_type(page, "n8") == "transform")
            edge_n = page.evaluate("document.querySelectorAll('.react-flow__edge').length")
            check("条件连线保留（7 条）", edge_n == 7, f"edges={edge_n}")
            # RF12 标签渲染为 SVG <text class="react-flow__edge-text">（不是 edge-label）
            check("是/否边标签仍在", page.locator(".react-flow__edge-text:has-text('是')").count() == 1 and page.locator(".react-flow__edge-text:has-text('否')").count() == 1)
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            dsl = dsl_of(flow_id, token)
            e6 = next(e for e in dsl["edges"] if e["id"] == "e6")
            e7 = next(e for e in dsl["edges"] if e["id"] == "e7")
            check("DSL 边 e6/e7 保留且 condition 字段保留", e6["source"] == "n8" and e6["target"] == "n9" and e6.get("condition") is True and e7.get("condition") is False,
                  f"e6={e6} e7={e7}")

            # ============ 9. 无结果提示 + ↑/↓ 高亮 + Esc 关闭 + 点击空白关闭 ============
            page.locator('.react-flow__node[data-id="n3"]').click()
            page.wait_for_timeout(700)
            page.keyboard.press("/")
            page.wait_for_selector('[data-testid="convert-menu"]', timeout=20000)
            page.locator('input[placeholder*="输入过滤节点类型"]').fill("不存在的类型xyz")
            page.wait_for_timeout(300)
            check("无结果显示「未找到匹配类型」", page.locator("text=未找到匹配类型").count() >= 1)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Esc 关闭转换菜单", page.locator('[data-testid="convert-menu"]').count() == 0)

            page.keyboard.press("/")
            page.wait_for_selector('[data-testid="convert-menu"]', timeout=20000)
            # 等待输入框完成自动聚焦（30ms 定时器），否则首个 ArrowDown 会落在菜单容器上被吞掉
            page.wait_for_function("document.activeElement?.tagName === 'INPUT'", timeout=3000)
            page.keyboard.press("ArrowDown")
            page.wait_for_timeout(300)
            active1 = page.evaluate("document.querySelector('[data-active=\"true\"]')?.dataset.nodeType || ''")
            page.keyboard.press("ArrowDown")
            page.wait_for_timeout(300)
            active2 = page.evaluate("document.querySelector('[data-active=\"true\"]')?.dataset.nodeType || ''")
            check("↓ 高亮移动（start → sql_source → http_source）", active1 == "sql_source" and active2 == "http_source", f"{active1} → {active2}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            page.keyboard.press("/")
            page.wait_for_selector('[data-testid="convert-menu"]', timeout=20000)
            # 画布空白处点击（避开左侧节点库/右侧属性面板/底部控件，避免误触新增节点）
            page.mouse.click(1100, 800)
            page.wait_for_timeout(700)
            check("点击空白处关闭转换菜单", page.locator('[data-testid="convert-menu"]').count() == 0)

            # ============ 10. 重载 → 转换结果持久化 ============
            page.reload(wait_until="domcontentloaded", timeout=120000)
            page.wait_for_selector(".react-flow__node", timeout=30000)
            page.wait_for_function(
                "document.querySelectorAll('.react-flow__node').length === 10", timeout=30000
            )
            check("重载后 n6 仍为 excel_source", node_type(page, "n6") == "excel_source")
            check("重载后 n8 仍为 transform", node_type(page, "n8") == "transform")

            # ============ 11. 未选中节点按 / 无反应（不弹菜单） ============
            page.mouse.click(1100, 800)  # 画布空白 → 取消选中
            page.wait_for_timeout(200)
            page.keyboard.press("/")
            page.wait_for_timeout(700)
            check("未选中节点按 / 不弹菜单", page.locator('[data-testid="convert-menu"]').count() == 0)

        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"冒烟过程异常: {e}", False)
        finally:
            # ============ 12. 清理 ============
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
            page.wait_for_timeout(200)
            browser.close()

    check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
          f"console={len(js_errors)} pageerror={len(page_errors)}")
    if js_errors:
        print("  JS errors:")
        for e in js_errors[:5]:
            print("   -", e)
    if page_errors:
        print("  page errors:")
        for e in page_errors[:5]:
            print("   -", e)

    print(f"\nH2 转换冒烟：{len(passed)} passed / {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
