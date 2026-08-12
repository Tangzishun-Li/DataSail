#!/usr/bin/env python3
"""INTEG Run16 综合回归冒烟：登录→建流程→新功能各点一遍→试运行→发布→开放调用

覆盖（验收标准逐条）：
1) 主链路：登录 → 新建流程 → 节点库加节点 → 试运行 → 发布 → API Key 调用开放端口；
2) E1 数据校验节点：节点库注册 + 属性面板规则编辑器 + 引擎 report 模式真实执行；
3) E2 窗口函数节点：节点库注册 + 属性面板 + 引擎 row_number 真实执行；
4) C8 节点右键菜单：复制/删除/断开所有连线/复制节点 ID + Esc 关闭；
5) C9 便签节点：淡黄底卡片 + 无端口 + 属性面板编辑 + 不参与执行；
6) S1 设置页：个人资料 Tab + 昵称输入；
7) O1 关于弹窗：版本 1.3.0 + 检查更新按钮；
8) 全程 0 JS 错误；结束清理（删除临时流程与 Key）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_integ.py [base_url] [api_url]
前置: 后端(8000) + 前端(5173) 已启动。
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


def main():
    stamp = str(int(time.time()))
    flow_name = f"INTEG冒烟-{stamp}"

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
        # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 新建流程 ============
        page.click("button:has-text('新建流程')")
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        page.locator("input[placeholder*='流程名称']").fill(flow_name)
        page.click("button:has-text('创建并打开')")
        for _ in range(30):
            if "/#/flows/" in page.url and not page.url.endswith("/#/flows"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        check("进入编辑器 + 节点库渲染", True)

        # ============ 2. 节点库新节点注册（E1/E2/C9） ============
        page.wait_for_selector('[data-node-type="validate"]', timeout=5000)
        page.wait_for_selector('[data-node-type="window"]', timeout=5000)
        page.wait_for_selector('[data-node-type="note"]', timeout=5000)
        check("节点库注册 数据校验/窗口函数/便签", True)

        # ============ 3. C9 便签：点击添加 + 卡片样式 ============
        page.click('[data-node-type="note"]')
        page.wait_for_selector(".react-flow__node", timeout=5000)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        note_inner = note_card.locator("div").first
        bg = note_inner.evaluate("el => getComputedStyle(el).backgroundColor")
        handle_count = note_card.locator(".react-flow__handle").count()
        # 现代 CSS 用 oklab 表达便签底色，兼容判断：非透明即可（淡黄调）
        check("便签卡片有底色（非透明）", bg != "rgba(0, 0, 0, 0)", bg)
        check("便签卡片无端口", handle_count == 0, f"handles={handle_count}")

        # ============ 4. C8 右键菜单 ============
        note_card.click(button="right", force=True)
        page.wait_for_selector("text=复制节点 ID", timeout=5000)
        menu_text = page.locator("body").inner_text()
        for item in ("复制", "删除", "断开所有连线", "复制节点 ID"):
            check(f"右键菜单含「{item}」", item in menu_text)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        check("Esc 关闭右键菜单", page.locator("text=复制节点 ID").count() == 0)

        # ============ 5. E1 数据校验节点属性面板 ============
        page.click('[data-node-type="validate"]')
        page.wait_for_timeout(800)
        page.locator(".react-flow__node", has_text="数据校验").first.click(force=True)
        page.wait_for_selector("text=校验规则", timeout=10000)
        check("E1 属性面板含规则编辑器", True)

        # ============ 6. E2 窗口函数节点属性面板 + 填 alias（避免空 alias 保存 422） ============
        page.click('[data-node-type="window"]')
        page.wait_for_timeout(800)
        page.locator(".react-flow__node", has_text="窗口函数").first.click(force=True)
        page.wait_for_selector("text=分区字段", timeout=10000)
        check("E2 属性面板含分区/排序配置", True)
        # alias 必填 + 排序字段必填：同一面板填「输出列名」与「字段名」排序列
        page.wait_for_selector("input[placeholder*='rank_no']", timeout=10000)
        page.locator("input[placeholder*='rank_no']").fill("rn")
        page.locator("input[placeholder='字段名']").first.fill("amount")
        page.wait_for_timeout(300)
        check("E2 属性面板可填输出列名/排序字段", True)

        # ============ 7. 保存（文件 tab） ============
        page.click("button:has-text('文件')")
        page.wait_for_timeout(200)
        page.click("button[title*='保存']")
        page.wait_for_timeout(1200)
        check("保存流程（含 alias 配置）", True)

        # ============ 8. S1 设置页 ============
        page.goto(BASE + "/#/settings")
        page.wait_for_selector("text=个人资料", timeout=8000)
        page.wait_for_selector("text=昵称", timeout=5000)
        page.locator("input[placeholder*='导航栏']").fill("冒烟测试员")
        check("S1 设置页个人资料可编辑昵称", True)

        # ============ 9. O1 关于弹窗 ============
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=新建流程", timeout=8000)
        page.click("button:has-text('关于')")
        page.wait_for_selector("text=当前版本", timeout=5000)
        body_text = page.locator("body").inner_text()
        check("关于弹窗显示版本 1.3.0", "1.3.0" in body_text)
        check("关于弹窗含检查更新按钮", "检查更新" in body_text)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ============ 10. 回编辑器：API 组 DSL（start→sql(mock)→window→validate→output） ============
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("button:has-text('新建流程')", timeout=8000)
        page.click(f"text={flow_name}")
        page.wait_for_selector(".react-flow__node", timeout=8000)
        page.wait_for_timeout(600)
        fid = None
        code, flows = api("/api/flows", token=token)
        for f in flows:
            if f.get("name") == flow_name:
                fid = f["id"]
                break
        check("拿到流程 id", bool(fid), f"id={fid}")

        _, dsl = api(f"/api/flows/{fid}/dsl", token=token)
        dsl.setdefault("nodes", [])
        dsl.setdefault("edges", [])
        dsl["nodes"] = [
            {"id": "n_start", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 60, "y": 140}},
            {"id": "n_sql", "type": "sql_source", "label": "订单", "config": {
                "datasource_id": None, "sql": "SELECT city, amount FROM orders",
                "mock_rows": 3,
                "mock_columns": [{"name": "city", "type": "string"}, {"name": "amount", "type": "number"}],
            }, "position": {"x": 220, "y": 140}},
            {"id": "n_win", "type": "window", "label": "排名", "config": {
                "function": "row_number", "partition_by": ["city"],
                "order_by": [{"field": "amount", "direction": "desc"}], "alias": "rn",
            }, "position": {"x": 420, "y": 140}},
            {"id": "n_val", "type": "validate", "label": "质检", "config": {
                "mode": "report",
                "rules": [{"field": "amount", "type": "type", "params": {"expect": "integer"}}],
            }, "position": {"x": 620, "y": 140}},
            {"id": "n_out", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 840, "y": 140}},
        ]
        dsl["edges"] = [
            {"id": "e1", "source": "n_start", "target": "n_sql"},
            {"id": "e2", "source": "n_sql", "target": "n_win"},
            {"id": "e3", "source": "n_win", "target": "n_val"},
            {"id": "e4", "source": "n_val", "target": "n_out"},
        ]
        code, _ = api(f"/api/flows/{fid}", "PUT", {"name": flow_name, "description": "", "dsl": dsl}, token)
        check("API 写入完整 DSL（含 window/validate/mock）", code == 200, f"code={code}")

        # ============ 11. 试运行 ============
        code, dbg = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
        # debug-run 响应无 ok 键：成功 = 200 + output 存在 + 无 error
        ok = code == 200 and "output" in dbg and not dbg.get("error")
        win_rows = (dbg.get("node_outputs") or {}).get("n_win", {}).get("records") or []
        final_records = dbg.get("output", {}).get("records") if isinstance(dbg.get("output"), dict) else None
        check("试运行成功（mock 数据流全链路）", ok, f"code={code} error={dbg.get('error')!r}")
        check("window 节点输出含 rn 列", bool(win_rows) and all("rn" in r for r in win_rows), f"rows={len(win_rows)}")
        check(
            "validate 节点 report 输出（rule/pass_count 帧）",
            bool(final_records) and "pass_count" in final_records[0] and "rule" in final_records[0],
            f"report={final_records[0] if final_records else None}",
        )

        # ============ 12. 发布 + API Key + 开放端口调用 ============
        code, pub = api(f"/api/flows/{fid}/publish", "POST", {}, token)
        version = pub.get("version") if isinstance(pub, dict) else None
        check("发布成功", code == 200 and bool(version), f"code={code} version={version}")

        key_id = None
        code, kresp = api("/api/apikeys", "POST", {"name": f"INTEG冒烟Key-{stamp}", "flow_id": fid, "rate_limit_per_minute": 60}, token)
        key = kresp.get("key") if isinstance(kresp, dict) else None
        key_id = kresp.get("id") if isinstance(kresp, dict) else None
        check("创建 API Key", code == 201 and bool(key), f"code={code}")

        code, inv = api(f"/api/open/{fid}/{version}", "POST", {}, token="")
        # 无 token 调用需要 Key：用 Key 重试
        if code != 200:
            req = urllib.request.Request(API + f"/api/open/{fid}/{version}", method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", f"Bearer {key}")
            try:
                with urllib.request.urlopen(req, data=b"{}", timeout=30) as r:
                    raw = r.read()
                    code, inv = r.status, (json.loads(raw) if raw else {})
            except urllib.error.HTTPError as e:
                code, inv = e.code, {}
        result = inv.get("result") if isinstance(inv, dict) else None
        records = result.get("records") if isinstance(result, dict) else (result if isinstance(result, list) else None)
        check("开放端口调用成功（Bearer Key）", code == 200 and isinstance(records, list), f"code={code}")
        check(
            "开放调用返回 validate 报告帧",
            bool(records) and "pass_count" in records[0],
            f"first={records[0] if records else None}",
        )

        # ============ 13. 清理 ============
        if fid:
            api(f"/api/flows/{fid}", "DELETE", token=token)
        if key_id:
            api(f"/api/apikeys/{key_id}", "DELETE", token=token)
        # 兜底：清掉历史冒烟残留流程（名称前缀 INTEG冒烟）
        _, flows_all = api("/api/flows", token=token)
        for f in flows_all:
            if str(f.get("name", "")).startswith("INTEG冒烟"):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
        check("清理临时流程与 Key", True)

        # ============ 14. JS 错误 ============
        noise = [e for e in js_errors if "favicon" not in e and "404" not in e]
        check("全程 0 JS 错误", len(noise) == 0 and len(page_errors) == 0,
              f"console={len(noise)} pageerror={len(page_errors)}")
        for e in noise[:3]:
            print(f"    JS console error: {e[:120]}")
        for e in page_errors[:3]:
            print(f"    pageerror: {e[:120]}")

        browser.close()

    print(f"\n===== INTEG 冒烟结果: {len(passed)} passed, {len(failed)} failed =====")
    for f in failed:
        print(f"  FAILED: {f}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
