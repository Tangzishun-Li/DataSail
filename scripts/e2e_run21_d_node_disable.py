#!/usr/bin/env python3
"""Run21-D 画布节点禁用/启用冒烟（引擎跳过执行 + 输出透传 + 视觉标记 + 右键菜单）。

验收覆盖：
1) API 建 查询(mock)→转换(filter)→输出 流程 → 基线试运行：过滤生效（0 < 行数 < mock_rows）；
2) 右键转换节点 → 菜单出现「禁用」→ 点击 → toast「已禁用 1 个节点」+ 节点半透明
   （[data-node-disabled=true]）+ 表头「已禁用」角标（[data-testid=node-disabled-badge]）；
3) Ctrl+S 保存 → 后端 DSL 转换节点 enabled === false（禁用不阻塞保存）；
4) 试运行 → 输出 = 查询原始数据（转换被跳过）：count == mock_rows、
   output.records == sql 节点 node_outputs.records、node_status 无转换节点
   （试运行面板转换节点不着色、无脉冲点）；
5) 刷新 → 禁用状态持久化（角标仍在）；
6) 右键已禁用节点 → 菜单变「启用」→ 点击 → toast「已启用 1 个节点」+ 角标消失；
7) 再试运行 → 输出行数回到基线（过滤重新生效）；
8) 全程 0 JS error；结束清理冒烟流程（H6：DELETE 软删除 + permanent 彻底删除）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_d_node_disable.py [base_url] [api_url]
前置: 后端(8011) + 前端(vite 5177, VITE_PROXY_TARGET=http://127.0.0.1:8011) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

MOCK_ROWS = 8
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run21v2Pass2026"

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


def toast_texts(page) -> list[str]:
    return [t.inner_text() for t in page.locator('[role="status"]').all()]


def debug_run(token: str, flow_id: int):
    """API 试运行，返回 (status, body)。"""
    return api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)


def main():
    stamp = str(int(time.time()))
    flow_name = f"Run21D禁用冒烟-{stamp}"
    base_dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "查询",
                "config": {
                    "datasource_id": None, "sql": "", "params": {},
                    "mock_rows": MOCK_ROWS,
                    "mock_columns": [{"name": "amount", "type": "number"}],
                },
                "position": {"x": 200, "y": 240},
            },
            {
                "id": "n2", "type": "transform", "label": "转换",
                "config": {"operation": "filter", "rules": [{"expr": "amount > 5000"}]},
                "position": {"x": 480, "y": 240},
            },
            {
                "id": "n3", "type": "output", "label": "输出",
                "config": {"fields": []},
                "position": {"x": 760, "y": 240},
            },
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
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

        # ============ 0. 登录（O4 首登改密适配）+ 建冒烟流程 ============
        goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=90000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        # O4 全新库首登：强制跳转改密页（settings?tab=security），改密后进入 dashboard
        page.wait_for_url("**/#/settings**", timeout=60000)
        page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
        page.fill("input[placeholder='请输入当前密码']", "admin123")
        page.fill("input[placeholder='设置新密码']", NEW_PWD)
        page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
        page.click("button:has-text('修改密码')")
        page.wait_for_selector("text=密码已修改", timeout=20000)
        page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
        check("O4 首登改密成功、横幅消失", True)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        def cleanup_flows():
            try:
                status, lst = api("/api/flows", token=token)
                if status == 200:
                    for f in lst:
                        if f.get("name", "").startswith("Run21D禁用冒烟"):
                            api(f"/api/flows/{f['id']}", "DELETE", token=token)
                            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()

        status, flow = api("/api/flows", "POST",
                           {"name": flow_name, "description": "Run21-D 节点禁用冒烟", "dsl": base_dsl}, token)
        check("API 创建冒烟流程成功", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]

        # ============ 1. 基线试运行（转换启用，过滤生效） ============
        st, baseline = debug_run(token, flow_id)
        check("基线试运行 200", st == 200, f"status={st} error={baseline.get('error')}")
        base_count = int((baseline.get("output") or {}).get("count") or 0)
        check("基线过滤生效（0 < 行数 < mock_rows）",
              bool(0 < base_count < MOCK_ROWS), f"count={base_count}")
        check("基线转换节点已执行（node_status ok）",
              baseline.get("node_status", {}).get("n2") == "ok",
              str(baseline.get("node_status"))[:100])

        # ============ 2. 编辑器加载 + 右键禁用转换节点 ============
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
        check("画布渲染 3 个节点", node_wrapper(page, "n2").count() == 1)

        node_wrapper(page, "n2").click(button="right", force=True)
        page.wait_for_timeout(700)
        disable_btn = page.locator('[data-testid="menu-toggle-enabled"]').last
        disable_btn.wait_for(state="visible", timeout=10000)
        check("右键菜单出现「禁用」项", "禁用" in disable_btn.inner_text())
        disable_btn.click()
        page.wait_for_selector('[data-id="n2"] [data-testid="node-disabled-badge"]', timeout=10000)
        check("禁用后 n2 出现「已禁用」角标", True)
        check("禁用后 n2 卡片半透明标记（data-node-disabled）",
              node_wrapper(page, "n2").locator('[data-node-disabled="true"]').count() == 1)
        check("启用节点 n1 无禁用标记",
              node_wrapper(page, "n1").locator('[data-node-disabled="true"]').count() == 0)
        texts = toast_texts(page)
        check("禁用 toast「已禁用 1 个节点」", any("已禁用 1 个节点" in t for t in texts), str(texts)[:80])

        # ============ 3. 保存 → 后端 DSL enabled=false（禁用不阻塞保存） ============
        page.keyboard.press("Control+s")
        page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
        _, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
        dsl_nodes = {n["id"]: n for n in dsl.get("nodes", [])}
        check("后端 DSL n2.enabled === false", dsl_nodes.get("n2", {}).get("enabled") is False,
              str(dsl_nodes.get("n2", {}))[:120])
        check("启用节点不写 enabled 键（无噪音字段）",
              "enabled" not in dsl_nodes.get("n1", {}) and "enabled" not in dsl_nodes.get("n3", {}),
              str({k: v.get("enabled") for k, v in dsl_nodes.items()})[:80])

        # ============ 4. 试运行：输出 = 查询原始数据（转换被跳过 + 透传） ============
        st, disabled_run = debug_run(token, flow_id)
        check("禁用后试运行 200", st == 200, f"status={st} error={disabled_run.get('error')}")
        out = disabled_run.get("output") or {}
        check("禁用后输出 = 全量 mock 行（转换被跳过）", out.get("count") == MOCK_ROWS,
              f"count={out.get('count')}")
        src_records = (disabled_run.get("node_outputs") or {}).get("n1", {}).get("records")
        check("禁用后输出透传 = 查询原始帧（records 全等）",
              out.get("records") == src_records and src_records is not None,
              f"out={len(out.get('records') or [])} src={len(src_records or [])}")
        check("禁用转换节点不进 node_status（不参与着色/失败计数）",
              "n2" not in (disabled_run.get("node_status") or {}),
              str(disabled_run.get("node_status"))[:100])

        # ============ 5. UI 试运行：转换节点无状态点（灰），输出节点绿点 + 预览 8 行 ============
        page.get_by_text("试运行", exact=True).first.click()
        page.wait_for_timeout(4000)  # 运行完成 + 结果渲染
        check("UI 试运行后禁用节点无状态脉冲点",
              node_wrapper(page, "n2").locator(".ds-pulse-dot").count() == 0)
        check("UI 试运行后查询/输出节点成功着色",
              node_wrapper(page, "n1").locator(".ds-pulse-dot").count() == 1
              and node_wrapper(page, "n3").locator(".ds-pulse-dot").count() == 1)
        out_node = page.locator(".react-flow__node", has_text="输出").first
        out_node.hover()
        page.wait_for_timeout(700)
        try:
            preview_rows = page.locator("text=行 · 前").first.inner_text()
            check("输出节点悬浮预览显示全量行数", f"{MOCK_ROWS} 行" in preview_rows, preview_rows)
        except Exception as e:  # noqa: BLE001
            check("输出节点悬浮预览显示全量行数", False, str(e)[:80])

        # ============ 6. 刷新 → 禁用持久化 ============
        page.reload()
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_timeout(800)
        check("刷新后 n2 禁用角标保持",
              node_wrapper(page, "n2").locator('[data-testid="node-disabled-badge"]').count() == 1
              and node_wrapper(page, "n2").locator('[data-node-disabled="true"]').count() == 1)

        # ============ 7. 右键重新启用 ============
        node_wrapper(page, "n2").click(button="right", force=True)
        page.wait_for_timeout(700)
        enable_btn = page.locator('[data-testid="menu-toggle-enabled"]').last
        enable_btn.wait_for(state="visible", timeout=10000)
        check("已禁用节点菜单变「启用」", "启用" in enable_btn.inner_text())
        enable_btn.click()
        page.wait_for_timeout(500)
        check("启用后角标消失",
              node_wrapper(page, "n2").locator('[data-testid="node-disabled-badge"]').count() == 0
              and node_wrapper(page, "n2").locator('[data-node-disabled="true"]').count() == 0)
        texts = toast_texts(page)
        check("启用 toast「已启用 1 个节点」", any("已启用 1 个节点" in t for t in texts), str(texts)[:80])

        # 启用是语义变更：Ctrl+S 持久化后再试运行（emit 只更新编辑器状态，不落库）
        page.keyboard.press("Control+s")
        page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
        _, dsl2 = api(f"/api/flows/{flow_id}/dsl", token=token)
        n2_saved = {n["id"]: n for n in dsl2.get("nodes", [])}.get("n2", {})
        check("重新启用保存后 n2.enabled 不再为 false",
              n2_saved.get("enabled") is not False, str(n2_saved)[:80])

        # ============ 8. 再试运行：过滤重新生效（回到基线行数） ============
        st, re_run = debug_run(token, flow_id)
        re_count = int((re_run.get("output") or {}).get("count") or 0)
        check("重新启用后试运行 200 且过滤生效",
              bool(st == 200 and re_count == base_count),
              f"count={re_count} baseline={base_count}")
        check("重新启用后转换节点恢复执行（node_status ok）",
              re_run.get("node_status", {}).get("n2") == "ok")

        # ============ 9. 收尾 ============
        api(f"/api/flows/{flow_id}", "DELETE", token=token)
        api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        check("结束清理冒烟流程", True)
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} page={page_errors[:2]}")
        browser.close()

    print(f"\n===== Run21-D 冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
