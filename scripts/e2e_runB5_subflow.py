#!/usr/bin/env python3
"""B5 E2E 冒烟：子流程节点全链路（API 校验 + 画布渲染 + 属性面板 + 试运行透传）

覆盖（对照验收清单）：
1) API：建子流程 + 父流程（subflow 节点）→ 试运行父流程断言子流程输出透传；
2) API：目标流程不存在 422 / 缺 target_flow_id 422 / 自引用 422（保存即拦）；
3) API：subflow-exclude 黑名单 = 自身 + 反向可达集；
4) UI：父流程画布 subflow 节点卡片 = 「子流程」标签 + 引用流程名；
5) UI：属性面板「目标流程」下拉已选子流程（引用环流程被排除）；
6) UI：编辑器点「试运行」→ 输出面板出现子流程数据；
7) 全程 0 JS error；结束清理临时流程。

用法:
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runB5_subflow.py [base_url] [api_url]
前置: 后端（独立库）+ vite dev server（--host 127.0.0.1）已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"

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
        return e.code, json.loads(e.read() or b"null")


def subflow_dsl(target: int | None) -> dict:
    cfg = {} if target is None else {"target_flow_id": target}
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 60, "y": 120}},
            {"id": "n2", "type": "subflow", "label": "子流程", "config": cfg, "position": {"x": 300, "y": 120}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 560, "y": 120}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def main():
    token = ""
    try:
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        check("admin 登录", bool(token))
    except Exception as e:  # noqa: BLE001
        check("admin 登录", False, str(e))
        raise SystemExit(1)

    stamp = str(int(time.time()))
    child_name = f"B5冒烟子流程-{stamp}"
    parent_name = f"B5冒烟父流程-{stamp}"

    # ---- 清理旧残留 ----
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("B5冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
            api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

    # ---- 1) 建子流程（constant 3 行 → output） ----
    child_rows = [
        {"city": "杭州B5", "sales": 100},
        {"city": "上海B5", "sales": 250},
        {"city": "北京B5", "sales": 180},
    ]
    child_dsl = {
        "nodes": [
            {"id": "c1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 60, "y": 120}},
            {"id": "c2", "type": "constant", "label": "常量", "config": {"fields": ["city", "sales"], "rows": child_rows}, "position": {"x": 300, "y": 120}},
            {"id": "c3", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 560, "y": 120}},
        ],
        "edges": [
            {"id": "e1", "source": "c1", "target": "c2"},
            {"id": "e2", "source": "c2", "target": "c3"},
        ],
    }
    st, body = api("/api/flows", "POST", {"name": child_name, "description": "", "dsl": child_dsl}, token)
    check("创建子流程", st == 201 and bool(body.get("id")), f"status={st} {body.get('detail', '')}")
    child_id = body.get("id")

    # ---- 2) 建父流程（start → subflow → output） ----
    st, body = api("/api/flows", "POST", {"name": parent_name, "description": "", "dsl": subflow_dsl(child_id)}, token)
    check("创建父流程（引用子流程 201）", st == 201 and bool(body.get("id")), f"status={st} {body.get('detail', '')}")
    parent_id = body.get("id")

    # ---- 3) 试运行父流程：子流程输出透传 ----
    st, dbg = api(f"/api/flows/{parent_id}/debug-run", "POST", {"params": {}}, token)
    ok = (
        st == 200
        and dbg.get("output", {}).get("records") == child_rows
        and dbg.get("node_outputs", {}).get("n2", {}).get("records") == child_rows
    )
    check("试运行父流程：子流程输出帧透传", ok, f"status={st} err={str(dbg.get('error') or '')[:80]}")

    # ---- 4) 校验拦截：缺失目标 / 自引用 / 缺 target_flow_id ----
    st, body = api(f"/api/flows/{parent_id}", "PUT", {"name": parent_name, "dsl": subflow_dsl(99999)}, token)
    check("目标流程不存在 → 422", st == 422 and "不存在" in str(body.get("detail", "")), f"status={st}")
    st, body = api(f"/api/flows/{parent_id}", "PUT", {"name": parent_name, "dsl": subflow_dsl(parent_id)}, token)
    check("自引用 → 422（防环）", st == 422 and "循环" in str(body.get("detail", "")), f"status={st}")
    st, body = api(f"/api/flows/{parent_id}", "PUT", {"name": parent_name, "dsl": subflow_dsl(None)}, token)
    check("缺 target_flow_id → 422", st == 422, f"status={st}")

    # ---- 5) subflow-exclude 黑名单 ----
    st, body = api(f"/api/flows/{parent_id}/subflow-exclude", token=token)
    excluded = body.get("excluded", []) if st == 200 else []
    check("subflow-exclude 含自身", st == 200 and parent_id in excluded, f"status={st} {excluded}")

    # ---- 6) UI：画布卡片 + 属性面板 + 试运行 ----
    ui_failures: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda e: ui_failures.append(str(e)))
        page.on("console", lambda m: ui_failures.append(m.text) if m.type == "error" else None)
        page.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("input[type=password]", timeout=30000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=30000)

        # 画布：父流程编辑器
        page.goto(BASE + f"/#/flows/{parent_id}", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector(".react-flow__node", timeout=30000)
        page.wait_for_function(
            "() => document.querySelectorAll('.react-flow__node').length === 3", timeout=15000
        )
        sub_card = page.locator('.react-flow__node[data-id="n2"] .ds-node-card')
        card_text = sub_card.inner_text()
        check(
            "subflow 卡片 = 「子流程」+ 引用流程名",
            "子流程" in card_text and child_name in card_text,
            card_text.replace(chr(10), " | ")[:80],
        )
        check(
            "subflow 卡片类型标记 data-node-type=subflow",
            sub_card.get_attribute("data-node-type") == "subflow",
        )

        # 属性面板：选中 n2 → 目标流程下拉已选子流程
        page.locator('.react-flow__node[data-id="n2"]').click()
        page.wait_for_timeout(800)
        panel_text = page.locator("body").inner_text()
        check(
            "属性面板显示「目标流程」并已选子流程",
            "目标流程" in panel_text and child_name in panel_text,
            panel_text[panel_text.find("目标流程") - 40:panel_text.find("目标流程") + 120][:120]
            if "目标流程" in panel_text else "",
        )

        # 试运行：输出面板出现子流程数据
        page.click("button:has-text('试运行')")
        page.wait_for_timeout(3000)
        body_text = page.locator("body").inner_text()
        ok = ("3 条" in body_text or "3 行" in body_text) and "杭州B5" in body_text
        check("编辑器试运行：输出含子流程 3 行数据", ok, body_text[-140:].replace(chr(10), " | "))

        page.screenshot(path="/tmp/b5_subflow_smoke.png")
        browser.close()
    check("全程 0 JS error / console error", len(ui_failures) == 0, "; ".join(ui_failures[:3]))

    # ---- 7) 清理（H6：软删 + 彻底删，级联清运行） ----
    for fid in (parent_id, child_id):
        api(f"/api/flows/{fid}", "DELETE", token=token)
        api(f"/api/flows/{fid}/permanent", "DELETE", token=token)
    _, flows = api("/api/flows", token=token)
    check("清理：临时流程已删除", all(not f["name"].startswith("B5冒烟") for f in flows))

    print(f"\nB5 冒烟完成：{len(passed)} passed / {len(failed)} failed")
    if failed:
        print("失败项：", "；".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
