#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H4 快捷键速查冒烟：? 键 / 标题栏「快捷键 (?)」按钮 → 快捷键速查面板 → Esc/遮罩关闭 → 画布交互不受影响

覆盖（验收标准逐条）：
1) 编辑器内按 ?（Shift+/）弹出「快捷键速查」模态框；输入框内不劫持（守卫）；
2) 标题栏「快捷键 (?)」按钮打开同一面板；点遮罩关闭；
3) 面板内容与代码实际快捷键一一对应：19 行 kbd + 说明，分组 画布/编辑/运行/节点操作；
4) Esc 关闭；关闭后画布交互不受影响（点选节点 + Delete 删除正常）；
5) 回归：Ctrl+/ 仍可开关面板；
6) 全程 0 JS error；结束清理（删除临时流程与数据源）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runH4_shortcuts.py [base_url] [api_url]
前置: 后端(8000) 已启动；本分支前端 vite dev 已启动（--host 127.0.0.1）。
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
    """6 节点链式流程（含数据源引用）。"""
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 60}},
        {"id": "n2", "type": "constant", "label": "常量", "config": {}, "position": {"x": 260, "y": 60}},
        {"id": "n3", "type": "sql_source", "label": "SQL查询", "config": {"datasource_id": ds_id, "sql": "SELECT 1", "timeout": 30, "max_rows": 50000}, "position": {"x": 480, "y": 60}},
        {"id": "n4", "type": "transform", "label": "透视", "config": {"operation": "aggregate"}, "position": {"x": 700, "y": 60}},
        {"id": "n5", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 920, "y": 60}},
        {"id": "n6", "type": "note", "label": "便签", "config": {"text": "H4 冒烟"}, "position": {"x": 1140, "y": 60}},
    ]
    edges = [{"id": f"e{i}", "source": f"n{i}", "target": f"n{i + 1}"} for i in range(1, 6)]
    return {"nodes": nodes, "edges": edges}


def main():
    stamp = str(int(time.time()))
    ds_name = f"H4测试数据源-{stamp}"
    flow_name = f"H4快捷键冒烟-{stamp}"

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
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 准备：数据源 + 6 节点流程（API 直建） ============
        status, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite"}, token)
        check(f"创建数据源 {ds_name}", status == 201 and ds.get("id"), str(ds.get("id")))
        ds_id = ds.get("id")
        status, flow = api(
            "/api/flows", "POST",
            {"name": flow_name, "description": "H4 快捷键速查冒烟临时流程", "dsl": build_dsl(ds_id)},
            token,
        )
        check("创建 6 节点流程", status == 201 and flow.get("id"), f"status={status} {flow.get('detail', '')}")
        flow_id = flow.get("id")

        try:
            # ============ 2. 打开编辑器，画布渲染 ============
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_function(
                "document.querySelectorAll('.react-flow__node').length === 6", timeout=10000
            )
            check("画布渲染 6 个节点", True)
            check("标题栏存在「快捷键 (?)」按钮", page.locator('button[title="快捷键 (?)"]').count() == 1)

            # ============ 3. 按 ? 键（Shift+/）→ 弹出快捷键速查 ============
            page.keyboard.press("Shift+/")
            panel_title = page.get_by_text("快捷键速查", exact=True)
            panel_title.wait_for(state="visible", timeout=5000)
            check("按 ? 键弹出「快捷键速查」面板", True)

            # ============ 4. 面板内容与代码实际快捷键一一对应（19 行 kbd） ============
            rows = page.evaluate("""
                (() => {
                    const panel = [...document.querySelectorAll('div')].find(
                        el => el.className.includes('w-[440px]')
                    );
                    if (!panel) return [];
                    return Array.from(panel.querySelectorAll('kbd')).map(k => k.textContent.trim());
                })()
            """)
            expected_kbds = [
                # 画布
                "Ctrl/⌘ + F", "↑ / ↓ / Enter", "? / Ctrl/⌘ + /",
                "Ctrl + 滚轮", "双击空白", "右键空白", "Esc",
                # 编辑
                "Ctrl/⌘ + Z", "Ctrl/⌘ + Shift + Z / Y", "Ctrl/⌘ + C / V",
                "Ctrl/⌘ + D", "Delete / Backspace", "Ctrl/⌘ + S", "Ctrl/⌘ + Shift + L",
                # 运行
                "Ctrl/⌘ + Enter", "Ctrl/⌘ + Shift + S",
                # 节点操作
                "单击节点", "左键拖拽", "右键节点",
            ]
            check("面板 kbd 行数与代码快捷键一致（19 行）", len(rows) == len(expected_kbds), f"rows={len(rows)}")
            missing = [k for k in expected_kbds if k not in rows]
            extra = [k for k in rows if k not in expected_kbds]
            check("面板内容与代码快捷键一一对应（无缺失/无编造）", not missing and not extra,
                  f"missing={missing} extra={extra}")

            descs = page.evaluate("""
                (() => {
                    const panel = [...document.querySelectorAll('div')].find(
                        el => el.className.includes('w-[440px]')
                    );
                    if (!panel) return [];
                    return Array.from(panel.querySelectorAll('span.text-right')).map(s => s.textContent.trim());
                })()
            """)
            expected_descs = [
                "搜索并定位节点", "搜索结果中移动高亮 / 定位跳转", "打开 / 关闭快捷键速查",
                "缩放画布", "适应画布", "粘贴 / 自动整理 / 适应画布 / 缩放预设", "取消选中 / 关闭浮层",
                "撤销", "重做", "复制 / 粘贴选中", "快速复制（复制并粘贴）", "删除选中", "保存流程", "自动整理布局",
                "试运行", "发布",
                "选中并打开属性面板", "框选多选", "复制 / 删除 / 断开连线 / 复制 ID",
            ]
            check("19 行说明与代码一一对应", len(descs) == len(expected_descs) and descs == expected_descs,
                  f"desc={descs}")

            group_titles = page.evaluate("""
                (() => {
                    const panel = [...document.querySelectorAll('div')].find(
                        el => el.className.includes('w-[440px]')
                    );
                    return Array.from(panel.querySelectorAll('div.uppercase'))
                        .map(d => d.textContent.trim());
                })()
            """)
            check("分组：画布/编辑/运行/节点操作", group_titles == ["画布", "编辑", "运行", "节点操作"], str(group_titles))

            # ============ 5. 点遮罩关闭（取遮罩元素自身右缘内侧，避开节点库/属性面板/小地图） ============
            pt = page.evaluate("""
                (() => {
                    const ov = [...document.querySelectorAll('div')].find(el => el.className.includes('bg-black/40'));
                    if (!ov) return { x: 200, y: 200 };
                    const r = ov.getBoundingClientRect();
                    return { x: r.right - 80, y: r.top + r.height / 2 };
                })()
            """)
            page.mouse.click(pt["x"], pt["y"])
            page.wait_for_timeout(250)
            check("点遮罩关闭面板", panel_title.count() == 0)

            # ============ 6. 标题栏「快捷键 (?)」按钮打开 → Esc 关闭 ============
            page.click('button[title="快捷键 (?)"]')
            panel_title.wait_for(state="visible", timeout=5000)
            check("标题栏按钮打开面板", True)
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("Esc 关闭面板", panel_title.count() == 0)

            # ============ 7. 输入框内按 ? 不劫持（守卫） ============
            page.click('input[placeholder="流程名称"]')
            page.keyboard.press("Shift+/")
            page.wait_for_timeout(250)
            check("输入框内按 ? 不弹面板（守卫）", panel_title.count() == 0)
            page.keyboard.press("Escape")  # 退出输入焦点

            # ============ 8. 关闭后画布交互不受影响：点选节点 + Delete 删除 ============
            page.locator('.react-flow__node[data-id="n6"]').click()
            page.wait_for_timeout(300)
            page.keyboard.press("Delete")
            page.wait_for_timeout(400)
            n_after = page.evaluate("document.querySelectorAll('.react-flow__node').length")
            check("关闭后 Delete 正常删除选中节点", n_after == 5, f"nodes={n_after}")

            # ============ 9. 回归：Ctrl+/ 仍可开关面板 ============
            page.keyboard.press("Control+/")
            panel_title.wait_for(state="visible", timeout=5000)
            check("Ctrl+/ 打开面板（回归）", True)
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("Esc 关闭面板", panel_title.count() == 0)

        except Exception as e:  # noqa: BLE001
            check(f"冒烟过程异常: {e}", False)
        finally:
            # ============ 10. 清理 ============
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

    print(f"\nH4 快捷键速查冒烟：{len(passed)} passed / {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
