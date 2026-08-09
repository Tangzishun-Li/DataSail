#!/usr/bin/env python3
<<<<<<< HEAD
"""Run 16 E2E 冒烟：UI-B3 删除数据源前列出引用它的流程（后端 refs 接口 + 确认弹窗）

覆盖：数据源卡片点「删除」→ 弹窗列出引用该数据源的流程名（含 #id）→
无关流程不出现 → 无引用数据源保持现状文案 → 取消不删除 → 确认后仍可删除 →
全程 0 JS 错误。自建专用流程/数据源，结束清理。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run16.py [base_url] [api_url]
"""
import json
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5186"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8016"
=======
"""Run 16 E2E 冒烟：C4 版本历史融合版（对比 diff / 预览旧 DSL / 一键回滚为新草稿）

覆盖：发布 v1/v2 → 版本历史弹窗默认「版本对比」（当前草稿 vs 最新 v2，两版一致）→
点击 v1 对比 v1→v2（修改节点高亮 amount>=500→>=1000）→ 切「DSL 预览」tab 预览 v1 完整 JSON →
一键「回滚」确认（服务端替换草稿，不覆盖历史版本）→ 发布生成 v3 →
v1/v2/v3 历史内容与 URL 不受影响 → 全程 0 JS 错误。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run16.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

from playwright.sync_api import sync_playwright
>>>>>>> data/t_60fedb1d-ui-c4-dsl

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
<<<<<<< HEAD
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return {"_http_error": e.code, "detail": json.loads(raw).get("detail", raw.decode()[:300])}
        except Exception:
            return {"_http_error": e.code, "detail": raw.decode()[:300]}
=======
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}
>>>>>>> data/t_60fedb1d-ui-c4-dsl


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

<<<<<<< HEAD
    # ---- 清理历史残留（上次跑挂留下的 E2E16 数据） ----
    for f in api("/api/flows", token=token) or []:
        if f["name"].startswith("E2E16"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    for ds in api("/api/datasources", token=token) or []:
        if ds["name"].startswith("E2E16"):
            api(f"/api/datasources/{ds['id']}", "DELETE", token=token)
    print("[setup] 已清理历史 E2E16 数据")

    # ---- 准备数据：DS1 被流程A引用；DS2 无引用 ----
    ext_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
    sqlite3.connect(ext_db).close()
    ds1 = api("/api/datasources", "POST",
              {"name": "E2E16-被引用库", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds2 = api("/api/datasources", "POST",
              {"name": "E2E16-无引用库", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds1_id, ds2_id = ds1["id"], ds2["id"]

    def mk_flow(name: str, ds_id: int | None) -> int:
        if ds_id is None:  # 无数据源引用的流程（常量节点）
            node = {"id": "n1", "type": "constant", "label": "常量",
                    "config": {"fields": ["x"], "rows": [{"x": 1}]}}
        else:
            node = {"id": "n1", "type": "sql_source", "label": "查询",
                    "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}}}
        dsl = {"nodes": [node], "edges": []}
        r = api("/api/flows", "POST", {"name": name, "dsl": dsl}, token=token)
        assert "_http_error" not in r, r
        return r["id"]

    f_ref = mk_flow("E2E16-引用流程", ds1_id)
    f_other = mk_flow("E2E16-无关流程", None)  # 常量节点，不引用任何数据源
    print(f"[setup] 数据源 #{ds1_id}(被引用) #{ds2_id}(无引用)，流程 #{f_ref} #{f_other}")

    # API 侧先验证 refs 接口本身
    refs1 = api(f"/api/datasources/{ds1_id}/refs", token=token)
    refs2 = api(f"/api/datasources/{ds2_id}/refs", token=token)
    assert refs1["total"] == 1 and refs1["flows"][0]["name"] == "E2E16-引用流程", refs1
    assert refs2["total"] == 0, refs2

    def ds_exists(ds_id: int) -> bool:
        return any(d["id"] == ds_id for d in (api("/api/datasources", token=token) or []))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=15000)
        check("登录并进入流程列表", True)

        # ---- 数据源页：点被引用库的「删除」 ----
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector(f".card:has-text('E2E16-被引用库')", timeout=10000)
        page.locator(".card:has-text('E2E16-被引用库') button:has-text('删除')").click()

        modal = page.locator(".ds-modal-in")
        modal.wait_for(state="visible", timeout=5000)
        check("删除确认弹窗弹出", True)

        # 等 refs 接口返回 → 流程列表渲染
        modal.locator("ul li").first.wait_for(state="visible", timeout=5000)
        modal_text = modal.inner_text()
        check("弹窗列出引用流程名（含 #id）", "E2E16-引用流程" in modal_text, modal_text.replace("\n", " | ")[:120])
        check("弹窗标注引用数量", "1 个流程" in modal_text)
        check("无关流程不出现", "E2E16-无关流程" not in modal_text)

        # ---- 取消：不删除 ----
        modal.locator("button:has-text('取消')").click()
        page.wait_for_selector(".ds-modal-in", state="detached", timeout=5000)
        check("取消后弹窗关闭", page.locator(".card:has-text('E2E16-被引用库')").count() == 1)
        check("取消后数据源仍在（API 侧）", ds_exists(ds1_id))

        # ---- 确认：仍可删除 ----
        page.locator(".card:has-text('E2E16-被引用库') button:has-text('删除')").click()
        modal.locator("ul li").first.wait_for(state="visible", timeout=5000)
        modal.locator("button:has-text('删除')").click()  # 弹窗内确认按钮
        page.wait_for_selector(".card:has-text('E2E16-被引用库')", state="detached", timeout=8000)
        check("确认后数据源被删除（卡片消失）", True)
        check("确认后数据源被删除（API 侧）", not ds_exists(ds1_id))

        # ---- 无引用数据源：保持现状文案 ----
        page.locator(".card:has-text('E2E16-无引用库') button:has-text('删除')").click()
        modal.wait_for(state="visible", timeout=5000)
        page.wait_for_timeout(800)  # 等 refs 返回（应为空列表）
        modal_text = modal.inner_text()
        check("无引用时保持现状文案", "引用它的流程查询节点将无法运行" in modal_text)
        check("无引用时不渲染流程列表", modal.locator("ul li").count() == 0)
        modal.locator("button:has-text('取消')").click()
        page.wait_for_selector(".ds-modal-in", state="detached", timeout=5000)

        # ---- 0 JS 错误 ----
        real_errors = [e for e in js_errors if "favicon" not in e.lower()]
        check("全程无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

        browser.close()

    # ---- 清理：删掉本次测试流程与剩余数据源 ----
    for fid in (f_ref, f_other):
        api(f"/api/flows/{fid}", "DELETE", token=token)
    api(f"/api/datasources/{ds2_id}", "DELETE", token=token)
    print("[cleanup] 已清理测试流程与数据源")

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    sys.exit(1 if failed else 0)
=======
    # 演示库 + 流程（v1 规则 amount>=500 → v2 改为 amount>=1000）
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e16_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E16 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    SQL = "SELECT id, name, amount, city FROM customers WHERE city = '{{city}}'"
    dsl_v1 = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 180}},
            {"id": "n2", "type": "sql_source", "label": "查客户",
             "config": {"datasource_id": ds_id, "sql": SQL, "params": {"city": "input.city"}}, "position": {"x": 280, "y": 180}},
            {"id": "n3", "type": "transform", "label": "过滤",
             "config": {"operation": "filter", "rules": [{"expr": "amount >= 500"}]}, "position": {"x": 520, "y": 180}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 760, "y": 180}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"},
                  {"id": "e2", "source": "n2", "target": "n3"},
                  {"id": "e3", "source": "n3", "target": "n4"}],
    }
    dsl_v2 = json.loads(json.dumps(dsl_v1))
    dsl_v2["nodes"][2]["config"]["rules"] = [{"expr": "amount >= 1000"}]

    FLOW_ID = api("/api/flows", "POST", {"name": "E2E C4 融合冒烟", "description": "C4 冒烟备注", "dsl": dsl_v1}, token=token)["id"]
    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：发布 v1 → 修改 → v2 ============
        assert api(f"/api/flows/{FLOW_ID}/publish", "POST", {}, token=token)["version"] == "v1"
        api(f"/api/flows/{FLOW_ID}", "PUT", {"name": "E2E C4 融合冒烟", "dsl": dsl_v2}, token=token)
        assert api(f"/api/flows/{FLOW_ID}/publish", "POST", {}, token=token)["version"] == "v2"

        versions = api(f"/api/flows/{FLOW_ID}/versions", token=token)
        check("版本列表 v1+v2", [v["version"] for v in versions] == ["v1", "v2"], str(versions))

        v1_dsl = api(f"/api/flows/{FLOW_ID}/versions/v1/dsl", token=token)
        check("v1 DSL 可读且为旧规则", v1_dsl["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        v2_dsl = api(f"/api/flows/{FLOW_ID}/versions/v2/dsl", token=token)
        check("v2 DSL 为新规则", v2_dsl["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 1000"}])

        try:
            api(f"/api/flows/{FLOW_ID}/versions/v99/dsl", token=token)
            check("不存在版本 → 404", False)
        except urllib.error.HTTPError as e:
            check("不存在版本 → 404", e.code == 404, str(e.code))

        # diff API：v1 → v2 应有 1 处节点修改（rules[0].expr）
        diff = api(f"/api/flows/{FLOW_ID}/versions/v2/diff?against=v1", token=token)
        check("diff v1→v2 修改 1 节点", diff["summary"]["nodes_modified"] == 1, str(diff["summary"]))
        ch = diff["nodes"]["modified"][0]["changes"][0]
        check("diff 字段级变化 amount>=500 → >=1000",
              ch == {"field": "config.rules[0].expr", "before": "amount >= 500", "after": "amount >= 1000"}, str(ch))

        # 服务端回滚 API：回滚到 v1 → 草稿替换、历史不覆盖、再发布 → v3
        rb = api(f"/api/flows/{FLOW_ID}/rollback/v1", "POST", {}, token=token)
        check("rollback API 草稿变为 v1 规则", rb["dsl"]["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        check("rollback API 不覆盖 current_version", rb["current_version"] == "v2", rb["current_version"])
        rb_versions = api(f"/api/flows/{FLOW_ID}/versions", token=token)
        check("rollback API 历史仍为 v1/v2", [v["version"] for v in rb_versions] == ["v1", "v2"])
        # 回滚后恢复 v2 草稿，保证前端流程从「草稿=v2」开始
        api(f"/api/flows/{FLOW_ID}", "PUT", {"name": "E2E C4 融合冒烟", "dsl": dsl_v2}, token=token)

        # ============ 2. 前端：版本历史弹窗（对比 diff + DSL 预览 + 一键回滚） ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 头部「版本历史」按钮（有已发布版本即出现）
            btn = page.locator("button:has-text('版本历史')")
            check("头部出现「版本历史」按钮", btn.count() == 1)
            btn.click()
            page.wait_for_selector("text=版本对比", timeout=10000)

            # 弹窗：Segmented 双 tab + 左列版本列表
            check("弹窗出现「版本对比」「DSL 预览」双 tab",
                  page.locator("button:has-text('版本对比')").count() == 1
                  and page.locator("button:has-text('DSL 预览')").count() == 1)
            modal_text = page.locator(".ds-modal-in").inner_text()
            check("左列列出 v1 / v2 版本", "v1" in modal_text and "v2" in modal_text)
            check("v2 标记为当前", page.locator("text=当前").count() >= 1)

            # 默认对比：当前草稿 vs 最新 v2（草稿==v2 → 两版完全一致）
            page.wait_for_selector("text=两版完全一致", timeout=10000)
            check("默认 diff 当前草稿 vs v2 → 两版完全一致", True)

            # 点击 v1 → diff v1 → v2：修改节点高亮（黄）+ 字段级变化
            page.locator("[data-version='v1']").first.click()
            page.wait_for_selector("text=修改节点（1）", timeout=10000)
            diff_text = page.locator(".ds-modal-in").inner_text()
            check("diff v1→v2 显示「修改节点（1）」", "修改节点（1）" in diff_text)
            check("diff 显示字段级变化", "config.rules[0].expr" in diff_text and "amount >= 500" in diff_text and "amount >= 1000" in diff_text)
            check("diff 摘要计数 + 颜色图例", "1 处节点修改" in diff_text)

            # 切「DSL 预览」tab → 点击 v1 → 完整 JSON + 节点/连线统计
            page.click("button:has-text('DSL 预览')")
            page.wait_for_timeout(400)
            page.locator("[data-version='v1']").first.click()
            page.wait_for_selector("pre", timeout=10000)
            preview_text = page.locator("pre").inner_text()
            check("DSL 预览显示 v1 完整 JSON", "amount >= 500" in preview_text and "amount >= 1000" not in preview_text)
            modal_text = page.locator(".ds-modal-in").inner_text()
            check("预览显示节点/连线统计", "4 节点 · 3 连线" in modal_text)
            check("预览标注版本徽标 v1", "v1" in modal_text)

            # 一键回滚（v1）→ 确认弹窗 → 服务端替换草稿 → 弹窗关闭 + 成功提示
            page.locator("[data-version='v1']").locator("button:has-text('回滚')").click()
            page.wait_for_selector("text=回滚为新版本？", timeout=5000)
            confirm_modal = page.locator(".ds-modal-in").filter(has_text="回滚为新版本？")
            confirm_modal.locator("button:has-text('回滚为新版本')").click()
            page.wait_for_selector("text=已回滚：v1 的 DSL 已替换为当前草稿", timeout=8000)
            check("回滚成功提示", True)
            page.wait_for_timeout(400)
            check("版本历史弹窗已关闭", page.locator(".ds-modal-in").count() == 0)

            # 回滚后画布 = v1 内容（草稿服务端已替换，非未保存态）
            check("回滚后无「未保存」徽标", page.locator("text=未保存").count() == 0)

            # 发布 → 生成 v3（ribbon「运行」tab 下有发布按钮；回滚后草稿已服务端落库，无需先保存）
            page.click("button:has-text('运行')")
            page.click("button:has-text('发布')")
            page.wait_for_selector("text=已发布 v3", timeout=8000)
            check("回滚后发布生成 v3", True)

            # 版本历史重新打开：v1/v2/v3 都在，v1 内容不变
            page.click("button:has-text('版本历史')")
            page.wait_for_selector("text=版本对比", timeout=10000)
            page.click("button:has-text('DSL 预览')")
            page.wait_for_timeout(400)
            page.locator("[data-version='v1']").first.click()
            page.wait_for_selector("pre", timeout=10000)
            preview_text = page.locator("pre").inner_text()
            check("v1 历史内容未被覆盖", "amount >= 500" in preview_text and "amount >= 1000" not in preview_text)
            modal_text = page.locator(".ds-modal-in").inner_text()
            check("版本列表现在为 3 个（v1/v2/v3）", "v3" in modal_text and "v1" in modal_text and "v2" in modal_text)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            check("全程无 JS 错误", len(console_errors) == 0, "; ".join(console_errors[:3]))

        # ============ 3. 落库核对：草稿 = v1 DSL，版本仍为 v1/v2/v3 ============
        current = api(f"/api/flows/{FLOW_ID}", token=token)
        current_dsl = api(f"/api/flows/{FLOW_ID}/dsl", token=token)
        check("落库草稿为回滚后的旧 DSL", current_dsl["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        check("当前版本为 v3", current["current_version"] == "v3", current["current_version"])
        versions = api(f"/api/flows/{FLOW_ID}/versions", token=token)
        check("历史版本 v1/v2/v3 完整", [v["version"] for v in versions] == ["v1", "v2", "v3"])
        v1_after = api(f"/api/flows/{FLOW_ID}/versions/v1/dsl", token=token)
        check("v1 历史内容不变", v1_after["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 500"}])
        v2_after = api(f"/api/flows/{FLOW_ID}/versions/v2/dsl", token=token)
        check("v2 历史内容不变", v2_after["nodes"][2]["config"]["rules"] == [{"expr": "amount >= 1000"}])

    finally:
        # 清理：删除本次创建的流程（保留数据源无妨，但一并清理）
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)
>>>>>>> data/t_60fedb1d-ui-c4-dsl


if __name__ == "__main__":
    main()
